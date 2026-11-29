"""Phase 1b: delegation persistence, authorization decisions (§14.4), and
CommerceCore wiring (deny-path only) plus outbox publishing (§27).

Orders created WITHOUT a delegation behave exactly as before — the
authorization check only runs when ``delegation_id`` is supplied.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from sellable.agent_identity import AgentIdentity, AgentReputation, AgentType
from sellable.authorization import AuthorizationService, decide
from sellable.contracts import (
    CartItem,
    CartMandate,
    IntentMandate,
    OrderStatus,
    utc_now,
)
from sellable.core import CommerceCore
from sellable.delegations import (
    ApprovalMode,
    AuthorizationOutcome,
    DelegationGrant,
    DelegationStatus,
    OperationScope,
)
from sellable.ledger.database import Base
from sellable.ledger.service import LedgerRepository
from sellable.onboarding import MerchantOnboarding
from sellable.repositories import (
    AgentIdentityRepository,
    DelegationRepository,
    MerchantOnboardingRepository,
    OutboxRepository,
)


@pytest.fixture
def commerce_core() -> CommerceCore:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return CommerceCore.from_seed(LedgerRepository(engine), engine=engine)


def _trace() -> str:
    return f"trc_{uuid4().hex}"


def _intent() -> IntentMandate:
    return IntentMandate(
        buyer_agent_id="buyer_phase1b",
        budget_ceiling_paise=200_000,
        allowed_categories=["accessories", "gifting", "snacks"],
        purpose="Phase 1b authorization test",
        expires_at=utc_now() + timedelta(minutes=10),
    )


def _cart() -> CartMandate:
    return CartMandate(
        intent_ref="im_phase1b",
        items=[
            CartItem(
                sku="AUDIO-CASE-01",
                quantity=1,
                unit_price_paise=69_900,
                offered_price_paise=69_900,
            )
        ],
        subtotal_paise=69_900,
        discount_paise=0,
        total_paise=69_900,
        negotiation_round=0,
    )


def _grant(merchant_scope: str, **overrides) -> DelegationGrant:
    base = {
        "principal_customer_id": "cust_1",
        "subject_agent_id": "agent_1",
        "merchant_scope": merchant_scope,
        "operation_scopes": [OperationScope.CHECKOUT_WRITE, OperationScope.CART_WRITE],
        "amount_limit_paise": 200_000,
        "expires_at": utc_now() + timedelta(hours=1),
    }
    base.update(overrides)
    return DelegationGrant(**base)


# --- Pure decision rules (§14.4) ---------------------------------------------


def test_decide_allow_for_valid_low_risk_delegation(commerce_core: CommerceCore) -> None:
    decision = decide(
        _grant(commerce_core.merchant_scope),
        scope=OperationScope.CART_WRITE,
        merchant_id=commerce_core.merchant_scope,
        amount_paise=69_900,
    )
    assert decision.outcome == AuthorizationOutcome.ALLOW
    assert decision.reason_code == "DELEGATION_VALID"


def test_decide_high_risk_scope_requires_customer(commerce_core: CommerceCore) -> None:
    decision = decide(
        _grant(
            commerce_core.merchant_scope,
            operation_scopes=[OperationScope.PAYMENT_AUTHORIZE],
        ),
        scope=OperationScope.PAYMENT_AUTHORIZE,
        merchant_id=commerce_core.merchant_scope,
        amount_paise=69_900,
    )
    assert decision.outcome == AuthorizationOutcome.REQUIRE_CUSTOMER
    assert decision.reason_code == "HIGH_RISK_SCOPE_REQUIRES_CUSTOMER"


def test_decide_deny_paths(commerce_core: CommerceCore) -> None:
    merchant = commerce_core.merchant_scope
    assert (
        decide(None, scope=OperationScope.CART_WRITE, merchant_id=merchant).reason_code
        == "DELEGATION_UNKNOWN"
    )
    assert (
        decide(
            _grant(merchant, status=DelegationStatus.REVOKED, revoked_at=utc_now()),
            scope=OperationScope.CART_WRITE,
            merchant_id=merchant,
        ).reason_code
        == "DELEGATION_REVOKED"
    )
    expired = DelegationGrant(
        principal_customer_id="cust_1",
        subject_agent_id="agent_1",
        merchant_scope=merchant,
        operation_scopes=[OperationScope.CART_WRITE],
        valid_from=utc_now() - timedelta(hours=2),
        expires_at=utc_now() - timedelta(hours=1),
    )
    assert (
        decide(expired, scope=OperationScope.CART_WRITE, merchant_id=merchant).reason_code
        == "DELEGATION_EXPIRED"
    )
    assert (
        decide(
            _grant(merchant),
            scope=OperationScope.PAYMENT_AUTHORIZE,
            merchant_id=merchant,
        ).reason_code
        == "SCOPE_NOT_GRANTED"
    )
    assert (
        decide(
            _grant(merchant), scope=OperationScope.CART_WRITE, merchant_id="mrc_other"
        ).reason_code
        == "MERCHANT_SCOPE_MISMATCH"
    )
    assert (
        decide(
            _grant(merchant),
            scope=OperationScope.CART_WRITE,
            merchant_id=merchant,
            amount_paise=500_000,
        ).reason_code
        == "AMOUNT_EXCEEDS_LIMIT"
    )


def test_decide_approval_mode_require_human(commerce_core: CommerceCore) -> None:
    merchant = commerce_core.merchant_scope
    decision = decide(
        _grant(merchant, approval_mode=ApprovalMode.REQUIRE_HUMAN),
        scope=OperationScope.CART_WRITE,
        merchant_id=merchant,
    )
    assert decision.outcome == AuthorizationOutcome.REQUIRE_HUMAN


# --- Repository round-trips --------------------------------------------------


def test_delegation_repository_save_get_revoke(commerce_core: CommerceCore) -> None:
    repo: DelegationRepository = commerce_core.delegation_repo
    grant = _grant(commerce_core.merchant_scope)
    repo.save(grant)

    loaded = repo.get(grant.delegation_id)
    assert loaded is not None
    assert loaded.delegation_id == grant.delegation_id
    assert OperationScope.CHECKOUT_WRITE in loaded.operation_scopes

    service = AuthorizationService(delegation_lookup=repo)
    assert (
        service.authorize(
            delegation_id=grant.delegation_id,
            scope=OperationScope.CHECKOUT_WRITE,
            merchant_id=commerce_core.merchant_scope,
            amount_paise=69_900,
        ).outcome
        == AuthorizationOutcome.ALLOW
    )
    assert (
        service.authorize(
            delegation_id="dlg_unknown",
            scope=OperationScope.CHECKOUT_WRITE,
            merchant_id=commerce_core.merchant_scope,
        ).outcome
        == AuthorizationOutcome.DENY
    )

    active = repo.active_for_agent(commerce_core.merchant_scope, "agent_1")
    assert [g.delegation_id for g in active] == [grant.delegation_id]

    repo.revoke(grant.delegation_id, commerce_core.merchant_scope)
    assert (
        service.authorize(
            delegation_id=grant.delegation_id,
            scope=OperationScope.CHECKOUT_WRITE,
            merchant_id=commerce_core.merchant_scope,
        ).reason_code
        == "DELEGATION_REVOKED"
    )
    assert repo.active_for_agent(commerce_core.merchant_scope, "agent_1") == []

    with pytest.raises(LookupError):
        repo.revoke(grant.delegation_id, "mrc_other")


def test_frequency_limit_denies_when_usage_lookup_is_unavailable(
    commerce_core: CommerceCore,
) -> None:
    grant = _grant(commerce_core.merchant_scope, frequency_limit=1)
    commerce_core.delegation_repo.save(grant)

    def unavailable(_delegation_id: str) -> int:
        raise RuntimeError("ledger unavailable")

    service = AuthorizationService(
        delegation_lookup=commerce_core.delegation_repo,
        usage_lookup=unavailable,
    )
    decision = service.authorize(
        delegation_id=grant.delegation_id,
        scope=OperationScope.CHECKOUT_WRITE,
        merchant_id=commerce_core.merchant_scope,
        amount_paise=69_900,
    )

    assert decision.outcome == AuthorizationOutcome.DENY
    assert decision.reason_code == "DELEGATION_USAGE_UNAVAILABLE"


def test_delegation_usage_scans_past_first_ledger_page(
    commerce_core: CommerceCore, monkeypatch
) -> None:
    records = [
        SimpleNamespace(sequence=index, action="audit.note", inputs_json={})
        for index in range(1, 501)
    ]
    records.append(
        SimpleNamespace(
            sequence=501,
            action="order.created",
            inputs_json={"delegation_id": "dlg_after_first_page"},
        )
    )

    def events_after(sequence: int, *, limit: int, merchant_id: str):
        assert merchant_id == commerce_core.merchant_scope
        return [record for record in records if record.sequence > sequence][:limit]

    monkeypatch.setattr(commerce_core.ledger, "events_after", events_after)
    assert commerce_core._delegation_usage("dlg_after_first_page") == 1


def test_agent_identity_and_reputation_roundtrip(commerce_core: CommerceCore) -> None:
    engine = commerce_core.delegation_repo._engine
    repo = AgentIdentityRepository(engine=engine)
    identity = AgentIdentity(
        agent_type=AgentType.CUSTOMER_AGENT,
        owner_id="owner_1",
        issuer="https://agents.example.com",
    )
    repo.register(identity)
    loaded = repo.get(identity.agent_id)
    assert loaded is not None
    assert loaded.is_credential_usable() is True
    repo.touch_last_seen(identity.agent_id)
    assert repo.get(identity.agent_id).last_seen_at is not None

    repo.save_reputation(
        AgentReputation(agent_id=identity.agent_id, successful_transactions=3)
    )
    reputation = repo.reputation(identity.agent_id)
    assert reputation is not None
    assert reputation.successful_transactions == 3
    assert repo.reputation("agent_unknown") is None


def test_onboarding_repository_roundtrip(commerce_core: CommerceCore) -> None:
    engine = commerce_core.delegation_repo._engine
    repo = MerchantOnboardingRepository(engine=engine)
    assert repo.get("mrc_new") is None
    onboarding = MerchantOnboarding(merchant_id="mrc_new").advance().record_check(
        "catalog_completeness"
    )
    repo.save(onboarding)
    loaded = repo.get("mrc_new")
    assert loaded is not None
    assert loaded.stage.value == "BUSINESS_PROFILED"
    assert loaded.completed_checks == ["catalog_completeness"]


# --- CommerceCore wiring (deny-path only) -------------------------------------


def test_core_order_without_delegation_is_unchanged(commerce_core: CommerceCore) -> None:
    trace_id = _trace()
    order = commerce_core.create_order(
        cart=_cart(),
        intent=_intent(),
        trace_id=trace_id,
        idempotency_key=f"idem_no_dlg_{uuid4().hex}",
    )
    assert order.status == OrderStatus.AWAITING_CONSENT
    actions = [e.action for e in commerce_core.ledger.for_trace(trace_id)]
    assert not [a for a in actions if a.startswith("authorization.")]
    # Outbox still publishes lifecycle events (no delegation involved).
    outbox = OutboxRepository(engine=commerce_core.delegation_repo._engine)
    assert outbox.pending_count(commerce_core.merchant_scope) == 1


def test_core_order_with_valid_delegation(commerce_core: CommerceCore) -> None:
    grant = _grant(commerce_core.merchant_scope)
    commerce_core.delegation_repo.save(grant)
    trace_id = _trace()
    order = commerce_core.create_order(
        cart=_cart(),
        intent=_intent(),
        trace_id=trace_id,
        idempotency_key=f"idem_allow_{uuid4().hex}",
        delegation_id=grant.delegation_id,
    )
    assert order.status == OrderStatus.AWAITING_CONSENT
    assert not order.requires_approval
    actions = [e.action for e in commerce_core.ledger.for_trace(trace_id)]
    assert "authorization.checked" in actions


def test_core_order_blocked_by_unknown_delegation(commerce_core: CommerceCore) -> None:
    trace_id = _trace()
    key = f"idem_deny_{uuid4().hex}"
    with pytest.raises(ValueError, match="blocked by authorization"):
        commerce_core.create_order(
            cart=_cart(),
            intent=_intent(),
            trace_id=trace_id,
            idempotency_key=key,
            delegation_id="dlg_nope",
        )
    assert commerce_core.order_repo.for_idempotency_key(
        commerce_core.merchant_scope, key
    ) is None
    actions = [e.action for e in commerce_core.ledger.for_trace(trace_id)]
    assert "authorization.denied" in actions


def test_core_order_held_by_require_human_delegation(
    commerce_core: CommerceCore,
) -> None:
    grant = _grant(
        commerce_core.merchant_scope, approval_mode=ApprovalMode.REQUIRE_HUMAN
    )
    commerce_core.delegation_repo.save(grant)
    order = commerce_core.create_order(
        cart=_cart(),
        intent=_intent(),
        trace_id=_trace(),
        idempotency_key=f"idem_hold_{uuid4().hex}",
        delegation_id=grant.delegation_id,
    )
    assert order.requires_approval is True


def test_checkout_order_rejects_delegation_for_another_agent(
    commerce_core: CommerceCore,
) -> None:
    grant = _grant(commerce_core.merchant_scope, subject_agent_id="agent_1")
    commerce_core.delegation_repo.save(grant)

    trace_id = _trace()
    cart = commerce_core.create_cart(trace_id=trace_id)
    cart = commerce_core.cart_add_item(
        cart.cart_id,
        "AUDIO-CASE-01",
        1,
        expected_version=1,
        trace_id=trace_id,
    )
    cart = commerce_core.cart_start_checkout(
        cart.cart_id, expected_version=2, trace_id=trace_id
    )
    checkout = commerce_core.create_checkout(cart.cart_id, trace_id=trace_id)
    commerce_core.checkout_validate(checkout.checkout_id, trace_id=trace_id)
    commerce_core.checkout_price(checkout.checkout_id, trace_id=trace_id)
    authorized = commerce_core.checkout_authorize(
        checkout.checkout_id, trace_id=trace_id
    )

    key = f"idem_agent_mismatch_{uuid4().hex}"
    with pytest.raises(ValueError, match="AGENT_MISMATCH"):
        commerce_core.create_order_from_checkout(
            authorized.checkout_id,
            intent=_intent().model_copy(
                update={"buyer_agent_id": "agent_1"}
            ),
            idempotency_key=key,
            delegation_id=grant.delegation_id,
            trace_id=trace_id,
            authenticated_agent_id="presenting_agent",
        )
    assert commerce_core.order_repo.for_idempotency_key(
        commerce_core.merchant_scope, key
    ) is None



def test_protocol_dispatch_binds_mcp_order_to_context_agent(
    commerce_core: CommerceCore,
) -> None:
    from sellable.protocols.dispatch import ProtocolContext, ProtocolError, create_order

    trace_id = _trace()
    cart = commerce_core.create_cart(trace_id=trace_id)
    cart = commerce_core.cart_add_item(
        cart.cart_id,
        "AUDIO-CASE-01",
        1,
        expected_version=1,
        trace_id=trace_id,
    )
    cart = commerce_core.cart_start_checkout(
        cart.cart_id, expected_version=2, trace_id=trace_id
    )
    checkout = commerce_core.create_checkout(cart.cart_id, trace_id=trace_id)
    commerce_core.checkout_validate(checkout.checkout_id, trace_id=trace_id)
    commerce_core.checkout_price(checkout.checkout_id, trace_id=trace_id)
    authorized = commerce_core.checkout_authorize(
        checkout.checkout_id, trace_id=trace_id
    )
    key = f"idem_mcp_agent_binding_{uuid4().hex}"

    with pytest.raises(ProtocolError, match="AGENT_MISMATCH"):
        create_order(
            commerce_core,
            None,
            ProtocolContext(
                protocol="mcp",
                trace_id=trace_id,
                agent_id="presenting_agent",
                authenticated_agent_id="presenting_agent",
            ),
            checkout_id=authorized.checkout_id,
            intent=_intent().model_copy(update={"buyer_agent_id": "spoofed_agent"}),
            idempotency_key=key,
        )

    assert commerce_core.order_repo.for_idempotency_key(
        commerce_core.merchant_scope, key
    ) is None



def test_commerce_context_trusts_only_hmac_agent_identity() -> None:
    from sellable.auth import AgentApiKey
    from sellable.main import _commerce_ctx

    common = {
        "merchant_id": "mrc_context_test",
        "buyer_agent_id": "agent_context_test",
    }
    hmac_ctx = _commerce_ctx(
        api_key=AgentApiKey(key_id="hmac:test", auth_method="hmac", **common),
        trace_id="trc_context_hmac",
        protocol="mcp",
        session_id=None,
        delegation_id=None,
        customer_id=None,
    )
    legacy_ctx = _commerce_ctx(
        api_key=AgentApiKey(key_id="agent:test", auth_method="agent-key", **common),
        trace_id="trc_context_legacy",
        protocol="mcp",
        session_id=None,
        delegation_id=None,
        customer_id=None,
    )

    assert hmac_ctx.agent_id == legacy_ctx.agent_id == "agent_context_test"
    assert hmac_ctx.authenticated_agent_id == "agent_context_test"
    assert legacy_ctx.authenticated_agent_id is None


# --- Outbox (§27) --------------------------------------------------------------


def test_outbox_lifecycle_events_and_claim(commerce_core: CommerceCore) -> None:
    outbox = OutboxRepository(engine=commerce_core.delegation_repo._engine)
    trace_id = _trace()
    order = commerce_core.create_order(
        cart=_cart(),
        intent=_intent(),
        trace_id=trace_id,
        idempotency_key=f"idem_outbox_{uuid4().hex}",
    )
    consent = commerce_core.issue_consent(order.order_id)
    commerce_core.consume_consent(consent.consent_id, order_id=order.order_id)
    commerce_core.mark_payment_pending(order.order_id)
    commerce_core.mark_paid(order.order_id, provider_ref="pay_test_1")
    commerce_core.mark_paid(order.order_id, provider_ref="pay_test_1")  # idempotent

    claimed = outbox.claim_unpublished(limit=10)
    types = [e.event_type for e in claimed]
    assert types.count("order.created") == 1
    assert types.count("order.paid") == 1  # duplicate transition publishes once
    paid = next(e for e in claimed if e.event_type == "order.paid")
    assert paid.trace_id == trace_id
    assert paid.aggregate_id == order.order_id
    assert paid.tenant_id == commerce_core.merchant_scope

    assert outbox.pending_count(commerce_core.merchant_scope) == 2
    for event in claimed:
        outbox.mark_published(event.event_id)
    assert outbox.pending_count(commerce_core.merchant_scope) == 0


# --- Impersonation protection (§45) -------------------------------------------


def test_decide_denies_delegation_presented_by_another_agent(
    commerce_core: CommerceCore,
) -> None:
    decision = decide(
        _grant(commerce_core.merchant_scope),
        scope=OperationScope.CART_WRITE,
        merchant_id=commerce_core.merchant_scope,
        amount_paise=69_900,
        agent_id="agent_someone_else",
    )
    assert decision.outcome == AuthorizationOutcome.DENY
    assert decision.reason_code == "AGENT_MISMATCH"


def test_decide_allows_delegation_for_its_own_subject(
    commerce_core: CommerceCore,
) -> None:
    decision = decide(
        _grant(commerce_core.merchant_scope),
        scope=OperationScope.CART_WRITE,
        merchant_id=commerce_core.merchant_scope,
        amount_paise=69_900,
        agent_id="agent_1",
    )
    assert decision.outcome == AuthorizationOutcome.ALLOW


def test_service_authorize_forwards_agent_identity(commerce_core: CommerceCore) -> None:
    grant = _grant(commerce_core.merchant_scope)
    commerce_core.delegation_repo.save(grant)
    decision = commerce_core.authorization_service.authorize(
        delegation_id=grant.delegation_id,
        scope=OperationScope.CART_WRITE,
        merchant_id=commerce_core.merchant_scope,
        agent_id="agent_impersonator",
    )
    assert decision.outcome == AuthorizationOutcome.DENY
    assert decision.reason_code == "AGENT_MISMATCH"


# --- Checkout-path approval holds (§14.4) --------------------------------------


def _cart_in_core(commerce_core: CommerceCore) -> tuple[str, int]:
    cart = commerce_core.create_cart(trace_id=_trace(), customer_id="cust_1")
    updated = commerce_core.cart_add_item(
        cart.cart_id,
        "AUDIO-CASE-01",
        1,
        expected_version=cart.version,
        trace_id=_trace(),
    )
    return updated.cart_id, updated.version


def test_checkout_validate_allows_pricing_but_authorize_holds(
    commerce_core: CommerceCore,
) -> None:
    from sellable.checkout import CheckoutHoldError

    grant = _grant(
        commerce_core.merchant_scope, approval_mode=ApprovalMode.REQUIRE_HUMAN
    )
    commerce_core.delegation_repo.save(grant)
    cart_id, version = _cart_in_core(commerce_core)
    commerce_core.cart_start_checkout(cart_id, expected_version=version, trace_id=_trace())
    checkout = commerce_core.create_checkout(
        cart_id, trace_id=_trace(), delegation_id=grant.delegation_id
    )
    # Pricing completes (approval needs the authoritative total)...
    validated = commerce_core.checkout_validate(checkout.checkout_id, trace_id=_trace())
    assert validated.status.value == "VALIDATED"
    priced = commerce_core.checkout_price(checkout.checkout_id, trace_id=_trace())
    assert priced.grand_total_paise > 0
    # ...but the delegation gate holds at authorization (§14.4).
    with pytest.raises(CheckoutHoldError):
        commerce_core.checkout_authorize(checkout.checkout_id, trace_id=_trace())
    held = commerce_core.checkout_service.get_checkout(
        checkout.checkout_id, commerce_core.merchant_scope
    )
    assert held.status.value == "RISK_REVIEW"
