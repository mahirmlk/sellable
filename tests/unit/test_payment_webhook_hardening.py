"""Regression tests for the Items 4-7 payment/consent/webhook hardening.

Covers: single-live-link reconcile-then-reuse (H1), atomic consent consume
(H2), payment_link.cancelled parsing (H3), failure-path enum fix (H4),
duplicate-capture flagging (B4), unexpected-state 409s (B3), missing-amount
rejection (B5), persisted delivery claims + retry budgets across restarts
(A3/D4), scoped consent hydration (H5), expiry handling (H6/E2), and
idempotency-key enforcement (A10/A17).
"""

import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
import requests
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from sellable.config import Settings
from sellable.contracts import (
    CartItem,
    CartMandate,
    Consent,
    ConsentStatus,
    IntentMandate,
    OrderStatus,
    PaymentStatus,
    utc_now,
)
from sellable.core import CommerceCore, IdempotencyReuseError
from sellable.ledger.database import Base
from sellable.ledger.service import LedgerRepository
from sellable.orders import InvalidOrderTransitionError
from sellable.payments.razorpay import (
    RazorpayAdapter,
    RazorpayRequestError,
    _ProviderTimeoutSession,
)
from sellable.payments.service import PaymentService, UnexpectedOrderStateError
from sellable.refunds import RefundService
from sellable.repositories import RefundRepository

ORDER_TOTAL = 69_900


def test_refund_idempotency_conflict_remains_retryable(monkeypatch) -> None:
    response = requests.Response()
    response.status_code = 409

    def conflict_response(_session, _method, _url, **_kwargs):
        return response

    monkeypatch.setattr(requests.Session, "request", conflict_response)
    session = _ProviderTimeoutSession()

    with pytest.raises(requests.exceptions.HTTPError, match="still processing"):
        session.request(
            "POST",
            "https://api.razorpay.com/v1/payments/pay_test/refund",
            headers={"X-Refund-Idempotency": "rfnd_test_key"},
        )


def razorpay_settings() -> Settings:
    return Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        razorpay_key_id="rzp_test_sellable",
        razorpay_key_secret="test_key_secret",
        razorpay_webhook_secret="test_webhook_secret",
    )


class FakeRazorpayPaymentLinks:
    def __init__(self) -> None:
        self.items: list[dict[str, object]] = []
        self.cancelled: list[str] = []

    def create(self, data: dict[str, object]) -> dict[str, object]:
        assert data["currency"] == "INR"
        response = {
            "id": f"plink_test_{len(self.items) + 1:04d}",
            "short_url": "https://rzp.io/i/testlink",
            "amount": data["amount"],
            "currency": "INR",
            "status": "created",
            "reference_id": data["reference_id"],
            "order_id": "order_razorpay_test_01",
        }
        self.items.append(response)
        return response

    def all(self, params: dict[str, object]) -> dict[str, object]:
        return {
            "items": [
                item for item in self.items
                if item.get("reference_id") == params.get("reference_id")
            ]
        }


class FakeRazorpayUtility:
    def verify_webhook_signature(self, body: str, signature: str, secret: str) -> bool:
        expected = hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            from razorpay.errors import SignatureVerificationError

            raise SignatureVerificationError("signature mismatch")
        return True


class FakeRazorpayRefunds:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.fail_next = False
        self.fail_retryably = False
        self.status = "processed"
        self.statuses: list[str] = []
        self.amount_override: int | None = None
        self.currency_override = "INR"
        self.refund_ids_by_key: dict[str, str] = {}

    def refund(
        self,
        payment_id: str,
        data: dict[str, object],
        *,
        headers: dict[str, str] | None = None,
    ) -> dict[str, object]:
        from razorpay.errors import BadRequestError

        # Match razorpay==1.4.2's effective method signature: the later
        # refund(payment_id, data={}, **kwargs) definition shadows its earlier
        # amount overload.
        payload = dict(data)
        amount = payload["amount"]
        if headers:
            payload["_headers"] = headers
        self.calls.append((payment_id, payload))
        if self.fail_retryably:
            self.fail_retryably = False
            raise RazorpayRequestError("simulated ambiguous timeout", retryable=True)
        if self.fail_next:
            self.fail_next = False
            raise BadRequestError("refund failed in test mode")
        idempotency_key = (headers or {}).get("X-Refund-Idempotency")
        refund_id = self.refund_ids_by_key.get(idempotency_key or "")
        if refund_id is None:
            refund_id = f"rfnd_test_{len(self.refund_ids_by_key) + 1:04d}"
            if idempotency_key:
                self.refund_ids_by_key[idempotency_key] = refund_id
        return {
            "id": refund_id,
            "payment_id": payment_id,
            "amount": self.amount_override if self.amount_override is not None else amount,
            "currency": self.currency_override,
            "status": self.statuses.pop(0) if self.statuses else self.status,
        }


class FakeRazorpayLinkNamespace(FakeRazorpayPaymentLinks):
    def __init__(self) -> None:
        super().__init__()
        self.fail_cancel_once = False

    def cancel(self, link_id: str) -> dict[str, object]:
        if self.fail_cancel_once:
            self.fail_cancel_once = False
            raise RazorpayRequestError("simulated cancellation timeout", retryable=True)
        self.cancelled.append(link_id)
        for item in self.items:
            if item.get("id") == link_id:
                item["status"] = "cancelled"
        return {"id": link_id, "status": "cancelled"}


class FakeRazorpayClient:
    def __init__(self) -> None:
        self.payment_link = FakeRazorpayLinkNamespace()
        self.payment = FakeRazorpayRefunds()
        self.utility = FakeRazorpayUtility()


@pytest.fixture
def core_and_engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    core = CommerceCore.from_seed(LedgerRepository(engine), engine=engine)
    return core, engine


@pytest.fixture
def commerce_core(core_and_engine):
    core, _ = core_and_engine
    return core


def make_adapter() -> RazorpayAdapter:
    return RazorpayAdapter(razorpay_settings(), client=FakeRazorpayClient())


def make_intent(budget: int = 100_000) -> IntentMandate:
    return IntentMandate(
        buyer_agent_id="buyer_hardening",
        budget_ceiling_paise=budget,
        allowed_categories=["accessories", "gifting", "snacks"],
        purpose="Hardening regression run",
        expires_at=utc_now() + timedelta(minutes=10),
    )


def make_cart(*, quantity: int = 1, total: int = ORDER_TOTAL) -> CartMandate:
    unit = total // quantity
    intent_ref = "im_hardening"
    return CartMandate(
        intent_ref=intent_ref,
        items=[
            CartItem(
                sku="AUDIO-CASE-01",
                quantity=quantity,
                unit_price_paise=unit,
                offered_price_paise=unit,
            )
        ],
        subtotal_paise=total,
        discount_paise=0,
        total_paise=total,
        negotiation_round=0,
    )


def start_paid_flow(core: CommerceCore, trace: str, key: str):
    intent = make_intent()
    order = core.create_order(
        cart=make_cart(), intent=intent, trace_id=trace, idempotency_key=key
    )
    consent = core.issue_consent(order.order_id)
    payments = PaymentService(core, make_adapter())
    payments.start_payment(order_id=order.order_id, consent_id=consent.consent_id)
    return order, payments


def signed(payload: dict[str, object]) -> tuple[bytes, str]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(b"test_webhook_secret", body, hashlib.sha256).hexdigest()
    return body, signature


def link_paid(reference_id: str, *, payment_id: str, amount: int) -> dict[str, object]:
    return {
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_test_0001",
                    "reference_id": reference_id,
                    "status": "paid",
                    "currency": "INR",
                }
            },
            "payment": {"entity": {"id": payment_id, "amount": amount, "currency": "INR", "status": "captured"}},
        },
    }


def failed_payment(order_id: str, *, payment_id: str, amount: int) -> dict[str, object]:
    return {
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "order_id": "order_razorpay_test_01",
                    "amount": amount,
                    "status": "failed",
                    "error_description": "Payment declined in test mode",
                }
            }
        },
    }


def ledger_actions(core: CommerceCore, trace_id: str) -> list[str]:
    return [r.action for r in core.ledger.for_trace(trace_id)]


# ---------------------------------------------------------------------------
# H3: payment_link.cancelled carries no payment entity
# ---------------------------------------------------------------------------


def test_link_cancelled_without_payment_entity_fails_order(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_cancel", "idem_hardening_cancel_01")
    body, signature = signed(
        {
            "event": "payment_link.cancelled",
            "payload": {
                "payment_link": {
                    "entity": {
                        "id": "plink_test_0001",
                        "reference_id": order.order_id,
                        "status": "cancelled",
                    }
                }
            },
        }
    )

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.FAILED
    assert "cancelled" in (result.failure_reason or "")
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_FAILED
    actions = ledger_actions(commerce_core, order.trace_id)
    assert "webhook.reconciled" in actions


# ---------------------------------------------------------------------------
# Delivery claims: duplicates collapse, restarts included
# ---------------------------------------------------------------------------


def test_duplicate_delivery_writes_one_reconciled_row(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_dupe", "idem_hardening_dupe_01")
    body, signature = signed(
        link_paid(order.order_id, payment_id="pay_dupe_01", amount=ORDER_TOTAL)
    )

    first = payments.handle_webhook(body, signature)
    second = payments.handle_webhook(body, signature)

    assert first.status is PaymentStatus.CAPTURED
    assert second.status is PaymentStatus.CAPTURED
    actions = ledger_actions(commerce_core, order.trace_id)
    assert actions.count("webhook.reconciled") == 1
    assert actions.count("order.paid") == 1


def test_redelivery_after_restart_writes_no_new_rows(
    core_and_engine,
) -> None:
    core, _ = core_and_engine
    order, payments = start_paid_flow(core, "trc_h_restart", "idem_hardening_restart_01")
    body, signature = signed(
        link_paid(order.order_id, payment_id="pay_restart_01", amount=ORDER_TOTAL)
    )
    payments.handle_webhook(body, signature)
    before = ledger_actions(core, order.trace_id)

    # Fresh service = restarted process: no in-memory attempt, delivery set,
    # or retry budget — only the database remains.
    fresh = PaymentService(core, make_adapter())
    replayed = fresh.handle_webhook(body, signature)

    assert replayed.status is PaymentStatus.CAPTURED
    assert ledger_actions(core, order.trace_id) == before
    assert core.get_order(order.order_id).status is OrderStatus.PAID


# ---------------------------------------------------------------------------
# B4: a second DISTINCT capture is flagged, never silently dropped
# ---------------------------------------------------------------------------


def test_second_distinct_capture_is_flagged(commerce_core: CommerceCore) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_dupcap", "idem_hardening_dupcap_01")
    first_body, first_sig = signed(
        link_paid(order.order_id, payment_id="pay_first_01", amount=ORDER_TOTAL)
    )
    payments.handle_webhook(first_body, first_sig)

    second_body, second_sig = signed(
        link_paid(order.order_id, payment_id="pay_second_01", amount=ORDER_TOTAL)
    )
    result = payments.handle_webhook(second_body, second_sig)

    assert result.status is PaymentStatus.CAPTURED
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAID
    actions = ledger_actions(commerce_core, order.trace_id)
    assert "webhook.duplicate_capture" in actions
    # One settlement only — the money trail names both provider payments.
    assert actions.count("webhook.reconciled") == 1
    dup = [
        r
        for r in commerce_core.ledger.for_trace(order.trace_id)
        if r.action == "webhook.duplicate_capture"
    ][0]
    assert dup.provider_ref == "pay_second_01"


# ---------------------------------------------------------------------------
# B3/B5: unexpected states and missing amounts never 500 or settle
# ---------------------------------------------------------------------------


def test_captured_for_failed_order_raises_instead_of_500(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_unexp", "idem_hardening_unexp_01")
    fail_body, fail_sig = signed(
        failed_payment(order.order_id, payment_id="pay_unexp_01", amount=ORDER_TOTAL)
    )
    payments.handle_webhook(fail_body, fail_sig)
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_FAILED

    late_body, late_sig = signed(
        link_paid(order.order_id, payment_id="pay_unexp_01", amount=ORDER_TOTAL)
    )
    with pytest.raises(UnexpectedOrderStateError):
        payments.handle_webhook(late_body, late_sig)

    actions = ledger_actions(commerce_core, order.trace_id)
    assert "webhook.unexpected_state" in actions
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_FAILED


def test_captured_without_amount_does_not_settle(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_noamt", "idem_hardening_noamt_01")
    payload = link_paid(order.order_id, payment_id="pay_noamt_01", amount=ORDER_TOTAL)
    del payload["payload"]["payment"]["entity"]["amount"]
    body, signature = signed(payload)

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.amount_mismatch" in ledger_actions(commerce_core, order.trace_id)


@pytest.mark.parametrize("amount", [ORDER_TOTAL + 0.75, str(ORDER_TOTAL), True])
def test_captured_non_integer_amount_does_not_settle(
    commerce_core: CommerceCore, amount
) -> None:
    order, payments = start_paid_flow(
        commerce_core, "trc_h_nonint_amount", "idem_hardening_nonint_amount"
    )
    payload = link_paid(
        order.order_id, payment_id="pay_nonint_amount_01", amount=ORDER_TOTAL
    )
    payload["payload"]["payment"]["entity"]["amount"] = amount
    body, signature = signed(payload)

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.amount_mismatch" in ledger_actions(commerce_core, order.trace_id)


def test_capture_without_currency_does_not_settle(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(
        commerce_core, "trc_h_currency_missing", "idem_hardening_cur_missing"
    )
    payload = link_paid(
        order.order_id, payment_id="pay_cur_missing_01", amount=ORDER_TOTAL
    )
    # Neither the payment entity nor payment-link entity has a currency.
    del payload["payload"]["payment"]["entity"]["currency"]
    del payload["payload"]["payment_link"]["entity"]["currency"]
    body, signature = signed(payload)

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.currency_mismatch" in ledger_actions(commerce_core, order.trace_id)



@pytest.mark.parametrize("currency", [None, "", 0, False, {}, []])
def test_malformed_payment_currency_does_not_fall_back_to_link_currency(
    commerce_core: CommerceCore, currency
) -> None:
    order, payments = start_paid_flow(
        commerce_core,
        "trc_h_currency_malformed",
        f"idem_hardening_cur_malformed_{type(currency).__name__}",
    )
    payload = link_paid(
        order.order_id,
        payment_id=f"pay_cur_malformed_{type(currency).__name__}",
        amount=ORDER_TOTAL,
    )
    # The payment-link entity has INR, but a present malformed payment
    # currency must fail closed instead of falling through to that value.
    payload["payload"]["payment"]["entity"]["currency"] = currency
    body, signature = signed(payload)

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.currency_mismatch" in ledger_actions(commerce_core, order.trace_id)


def test_corrected_currency_event_is_not_deduplicated_after_mismatch(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(
        commerce_core, "trc_h_currency_correction", "idem_hardening_cur_correction"
    )
    payload = link_paid(
        order.order_id, payment_id="pay_cur_correction_01", amount=ORDER_TOTAL
    )
    payload["payload"]["payment"]["entity"]["currency"] = "USD"
    invalid_body, invalid_signature = signed(payload)

    first = payments.handle_webhook(invalid_body, invalid_signature)
    assert first.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING

    corrected = {
        **payload,
        "payload": {
            **payload["payload"],
            "payment": {
                "entity": {
                    **payload["payload"]["payment"]["entity"],
                    "currency": "INR",
                }
            },
        },
    }
    corrected_body, corrected_signature = signed(corrected)
    settled = payments.handle_webhook(corrected_body, corrected_signature)

    assert settled.status is PaymentStatus.CAPTURED
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAID
    replay = payments.handle_webhook(corrected_body, corrected_signature)
    assert replay.status is PaymentStatus.CAPTURED
    actions = ledger_actions(commerce_core, order.trace_id)
    assert actions.count("webhook.reconciled") == 1



def test_fractional_wrong_currency_does_not_block_corrected_capture(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(
        commerce_core,
        "trc_h_currency_amount_correction",
        "idem_hardening_cur_amount_correction",
    )
    invalid = link_paid(
        order.order_id,
        payment_id="pay_cur_amount_correction_01",
        amount=ORDER_TOTAL,
    )
    invalid_entity = invalid["payload"]["payment"]["entity"]
    invalid_entity["amount"] = ORDER_TOTAL + 0.75
    invalid_entity["currency"] = "USD"
    invalid_body, invalid_signature = signed(invalid)

    rejected = payments.handle_webhook(invalid_body, invalid_signature)
    assert rejected.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.amount_mismatch" in ledger_actions(commerce_core, order.trace_id)

    corrected = {
        **invalid,
        "payload": {
            **invalid["payload"],
            "payment": {
                "entity": {
                    **invalid_entity,
                    "amount": ORDER_TOTAL,
                    "currency": "INR",
                }
            },
        },
    }
    corrected_body, corrected_signature = signed(corrected)
    settled = payments.handle_webhook(corrected_body, corrected_signature)

    assert settled.status is PaymentStatus.CAPTURED
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAID
    replay = payments.handle_webhook(corrected_body, corrected_signature)
    assert replay.status is PaymentStatus.CAPTURED
    assert ledger_actions(commerce_core, order.trace_id).count("webhook.reconciled") == 1


# ---------------------------------------------------------------------------
# H1: pre-existing live link is reused, never re-minted
# ---------------------------------------------------------------------------


def test_captured_with_wrong_currency_does_not_settle(
    commerce_core: CommerceCore,
) -> None:
    """§45 payment invariants: currency must match — a foreign-currency
    capture never settles, with ledger evidence."""
    order, payments = start_paid_flow(commerce_core, "trc_h_currency", "idem_hardening_cur_01")
    payload = link_paid(order.order_id, payment_id="pay_cur_01", amount=ORDER_TOTAL)
    payload["payload"]["payment"]["entity"]["currency"] = "USD"
    body, signature = signed(payload)

    result = payments.handle_webhook(body, signature)

    assert result.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert "webhook.currency_mismatch" in ledger_actions(commerce_core, order.trace_id)


# ---------------------------------------------------------------------------
# H1: pre-existing live link is reused, never re-minted
# ---------------------------------------------------------------------------


def test_start_with_live_link_reuses_instead_of_minting(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent()
    order = commerce_core.create_order(
        cart=make_cart(), intent=intent, trace_id="trc_h_reuse", idempotency_key="idem_hardening_reuse_01"
    )
    first_consent = commerce_core.issue_consent(order.order_id)
    commerce_core.consume_consent(first_consent.consent_id, order_id=order.order_id)
    commerce_core.mark_payment_pending(order.order_id)
    commerce_core.attach_provider_refs(
        order.order_id,
        link_id="plink_preseed_01",
        provider_order_id="order_preseed_01",
        payment_url="https://rzp.io/i/preseed",
    )
    # A second consent is issued out-of-band (as a concurrent checkout would
    # hold one) — it must NOT be consumed when a live link already exists.
    spare = Consent(
        order_id=order.order_id,
        amount_paise=order.amount_paise,
        payee_id=order.merchant_id,
        purpose="single_transaction",
        expires_at=utc_now() + timedelta(minutes=10),
    )
    commerce_core.consent_service.issue(spare)

    fresh = PaymentService(commerce_core, make_adapter())
    attempt = fresh.start_payment(order_id=order.order_id, consent_id=spare.consent_id)

    assert attempt.provider_order_id == "plink_preseed_01"
    assert attempt.payment_url == "https://rzp.io/i/preseed"
    assert attempt.status is PaymentStatus.PAYMENT_PENDING
    assert commerce_core.consent_service.get(spare.consent_id).status is ConsentStatus.ISSUED
    assert "payment.attempted" not in ledger_actions(commerce_core, order.trace_id)


# ---------------------------------------------------------------------------
# H2: transition validated before the consent burns
# ---------------------------------------------------------------------------


def test_consume_validates_transition_before_burning_consent(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent()
    order = commerce_core.create_order(
        cart=make_cart(), intent=intent, trace_id="trc_h_burn", idempotency_key="idem_hardening_burn_01"
    )
    first = commerce_core.issue_consent(order.order_id)
    commerce_core.consume_consent(first.consent_id, order_id=order.order_id)
    commerce_core.mark_payment_pending(order.order_id)
    spare = Consent(
        order_id=order.order_id,
        amount_paise=order.amount_paise,
        payee_id=order.merchant_id,
        purpose="single_transaction",
        expires_at=utc_now() + timedelta(minutes=10),
    )
    commerce_core.consent_service.issue(spare)

    with pytest.raises(InvalidOrderTransitionError):
        commerce_core.consume_consent(spare.consent_id, order_id=order.order_id)

    # The spare consent is untouched — the order stays recoverable.
    assert commerce_core.consent_service.get(spare.consent_id).status is ConsentStatus.ISSUED


# ---------------------------------------------------------------------------
# H6/E2: expiry handling
# ---------------------------------------------------------------------------


def test_expired_consent_does_not_block_reissue(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent()
    order = commerce_core.create_order(
        cart=make_cart(), intent=intent, trace_id="trc_h_exp", idempotency_key="idem_hardening_exp_01"
    )
    stale = commerce_core.issue_consent(order.order_id, lifetime_minutes=0)

    fresh = commerce_core.issue_consent(order.order_id)

    assert fresh.consent_id != stale.consent_id
    assert fresh.status is ConsentStatus.ISSUED


def test_expired_consent_flip_is_persisted(commerce_core: CommerceCore) -> None:
    intent = make_intent()
    order = commerce_core.create_order(
        cart=make_cart(), intent=intent, trace_id="trc_h_exp2", idempotency_key="idem_hardening_exp_02"
    )
    stale = commerce_core.issue_consent(order.order_id, lifetime_minutes=0)

    with pytest.raises(Exception, match="expired"):
        commerce_core.consume_consent(stale.consent_id, order_id=order.order_id)

    assert commerce_core.consent_repo.get(stale.consent_id).status is ConsentStatus.EXPIRED


# ---------------------------------------------------------------------------
# H5: consent hydration is merchant-scoped
# ---------------------------------------------------------------------------


def test_consent_hydration_is_merchant_scoped(core_and_engine) -> None:
    core, engine = core_and_engine
    intent = make_intent()
    order = core.create_order(
        cart=make_cart(), intent=intent, trace_id="trc_h_scope", idempotency_key="idem_hardening_scope_01"
    )
    consent = core.issue_consent(order.order_id)

    other_policy = core.policy.model_copy(update={"merchant_id": "mrc_other"})
    other = CommerceCore(
        catalog=core.catalog,
        policy=other_policy,
        ledger=core.ledger,
        engine=engine,
        merchant_scope="mrc_other",
    )

    assert other.consent_service.active_for_order(order.order_id) is None
    with pytest.raises(ValueError, match="Order does not exist"):
        other.get_order(order.order_id)

    # Same-merchant rehydration still sees the consent.
    same = CommerceCore(
        catalog=core.catalog,
        policy=core.policy,
        ledger=core.ledger,
        engine=engine,
        merchant_scope=core.policy.merchant_id,
    )
    assert same.consent_service.active_for_order(order.order_id).consent_id == consent.consent_id


# ---------------------------------------------------------------------------
# A10/A17: idempotency-key enforcement
# ---------------------------------------------------------------------------


def test_idempotency_key_reuse_with_different_amount_raises(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent(budget=200_000)
    commerce_core.create_order(
        cart=make_cart(),
        intent=intent,
        trace_id="trc_h_idem_a",
        idempotency_key="idem_hardening_clash_01",
    )

    with pytest.raises(IdempotencyReuseError, match="different transaction"):
        commerce_core.create_order(
            cart=make_cart(quantity=2, total=2 * ORDER_TOTAL),
            intent=intent,
            trace_id="trc_h_idem_b",
            idempotency_key="idem_hardening_clash_01",
        )


def test_idempotency_replay_with_same_amount_returns_existing(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent()
    first = commerce_core.create_order(
        cart=make_cart(),
        intent=intent,
        trace_id="trc_h_replay_a",
        idempotency_key="idem_hardening_replay_01",
    )
    second = commerce_core.create_order(
        cart=make_cart(),
        intent=intent,
        trace_id="trc_h_replay_b",
        idempotency_key="idem_hardening_replay_01",
    )

    assert second.order_id == first.order_id


# ---------------------------------------------------------------------------
# A3: retry budget comes from the ledger, not process memory
# ---------------------------------------------------------------------------


def test_retry_budget_survives_service_restart(
    commerce_core: CommerceCore,
) -> None:
    order, payments = start_paid_flow(commerce_core, "trc_h_retry", "idem_hardening_retry_01")

    def fail_current(service: PaymentService, payment_id: str) -> None:
        body, signature = signed(
            failed_payment(order.order_id, payment_id=payment_id, amount=ORDER_TOTAL)
        )
        service.handle_webhook(body, signature)
        assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_FAILED

    fail_current(payments, "pay_retry_01")
    payments.retry_payment(order_id=order.order_id)
    assert commerce_core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING

    # Fresh service = restarted process with zero in-memory budget.
    fresh = PaymentService(commerce_core, make_adapter())
    fail_current(fresh, "pay_retry_02")
    with pytest.raises(ValueError, match="Retry limit reached"):
        fresh.retry_payment(order_id=order.order_id)

    assert commerce_core.get_order(order.order_id).status is OrderStatus.ABORTED
    assert "retry.aborted" in ledger_actions(commerce_core, order.trace_id)


# ---------------------------------------------------------------------------
# Item 3: refunds move real (test-mode) money through the provider rail
# ---------------------------------------------------------------------------


def settle_paid(core: CommerceCore, trace: str, key: str):
    order, payments = start_paid_flow(core, trace, key)
    body, signature = signed(
        link_paid(order.order_id, payment_id=f"pay_{key}", amount=ORDER_TOTAL)
    )
    payments.handle_webhook(body, signature)
    assert core.get_order(order.order_id).status is OrderStatus.PAID
    return core.get_order(order.order_id)


def refund_service_for(core: CommerceCore, engine, client=None):
    client = client or FakeRazorpayClient()
    rail = RazorpayAdapter(razorpay_settings(), client=client)
    return RefundService(core, rail, RefundRepository(engine)), client


def test_full_refund_calls_provider_and_settles(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf1", "idem_hardening_rf_01")
    refunds, client = refund_service_for(core, engine)

    result = refunds.initiate_refund(order_id=order.order_id, reason="test full refund")

    assert len(client.payment.calls) == 1
    payment_id, data = client.payment.calls[0]
    assert payment_id == f"pay_idem_hardening_rf_01"
    assert data["amount"] == ORDER_TOTAL
    assert data["_headers"]["X-Refund-Idempotency"].startswith("rfnd_")
    assert result["provider_refund_id"] == "rfnd_test_0001"
    assert result["refund_status"] == "processed"
    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED
    actions = ledger_actions(core, order.trace_id)
    assert "refund.settled" in actions
    stored = RefundRepository(engine).for_idempotency_key(
        order.merchant_id, f"rfnd:{order.order_id}:{ORDER_TOTAL}"
    )
    assert stored is not None and stored.provider_refund_id == "rfnd_test_0001"


def test_refund_is_idempotent_per_key(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf2", "idem_hardening_rf_02")
    refunds, client = refund_service_for(core, engine)

    first = refunds.initiate_refund(
        order_id=order.order_id, reason="x", idempotency_key="idem_hardening_rfk_0001"
    )
    second = refunds.initiate_refund(
        order_id=order.order_id, reason="x", idempotency_key="idem_hardening_rfk_0001"
    )

    assert first["refund_id"] == second["refund_id"]
    assert len(client.payment.calls) == 1


def test_refund_retry_after_ambiguous_failure_reuses_provider_key(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf2_retry", "idem_hardening_rf_02_retry")
    refunds, client = refund_service_for(core, engine)
    client.payment.fail_retryably = True
    key = "idem_hardening_rfk_retry_01"

    with pytest.raises(RazorpayRequestError):
        refunds.initiate_refund(order_id=order.order_id, reason="retry", idempotency_key=key)
    assert core.get_order(order.order_id).status is OrderStatus.PAID

    result = refunds.initiate_refund(order_id=order.order_id, reason="retry", idempotency_key=key)

    assert result["refund_status"] == "processed"
    assert len(client.payment.calls) == 2
    assert client.payment.calls[0][1]["_headers"] == client.payment.calls[1][1]["_headers"]
    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED


def test_refund_key_cannot_be_reused_for_different_request(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf2_key", "idem_hardening_rf_02_key")
    refunds, client = refund_service_for(core, engine)
    key = "idem_hardening_rfk_reuse_01"
    refunds.initiate_refund(order_id=order.order_id, reason="original", idempotency_key=key)

    with pytest.raises(ValueError, match="different refund request"):
        refunds.initiate_refund(order_id=order.order_id, reason="changed", idempotency_key=key)
    assert len(client.payment.calls) == 1


def test_pending_provider_refund_does_not_settle_order(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf2_pending", "idem_hardening_rf_02_pending")
    refunds, client = refund_service_for(core, engine)
    client.payment.status = "pending"

    result = refunds.initiate_refund(order_id=order.order_id, reason="pending provider result")

    assert result["refund_status"] == "initiated"
    assert core.get_order(order.order_id).status is OrderStatus.PAID


@pytest.mark.parametrize(
    ("bad_amount", "bad_currency"),
    [(49_999, "INR"), (50_000, "USD")],
)
def test_inconsistent_refund_response_reserves_balance_until_idempotent_retry(
    core_and_engine, bad_amount: int, bad_currency: str
) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf2_ambiguous", "idem_hardening_rf_02_ambiguous")
    refunds, client = refund_service_for(core, engine)
    key = "idem_hardening_rf_ambiguous_500"
    client.payment.amount_override = bad_amount
    client.payment.currency_override = bad_currency

    with pytest.raises(RazorpayRequestError) as error:
        refunds.initiate_refund(
            order_id=order.order_id,
            reason="provider response mismatch",
            amount_paise=50_000,
            idempotency_key=key,
        )
    assert error.value.retryable is True
    assert core.get_order(order.order_id).status is OrderStatus.PAID
    pending = RefundRepository(engine).for_idempotency_key(order.merchant_id, key)
    assert pending is not None and pending.status.value == "PENDING"
    with pytest.raises(ValueError, match="remaining refundable balance"):
        refunds.initiate_refund(
            order_id=order.order_id,
            reason="additional refund",
            amount_paise=20_000,
            idempotency_key="idem_hardening_rf_ambiguous_200",
        )

    # Reconcile by retrying with the same key after the provider response is
    # consistent. The fake provider returns the same provider refund ID.
    client.payment.amount_override = None
    client.payment.currency_override = "INR"
    retried = refunds.initiate_refund(
        order_id=order.order_id,
        reason="provider response mismatch",
        amount_paise=50_000,
        idempotency_key=key,
    )
    assert retried["refund_status"] == "processed"
    assert core.get_order(order.order_id).status is OrderStatus.PAID
    assert len(client.payment.calls) == 2


def test_partial_refund_keeps_order_paid(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf3", "idem_hardening_rf_03")
    refunds, client = refund_service_for(core, engine)

    result = refunds.initiate_refund(
        order_id=order.order_id, reason="partial", amount_paise=9_900
    )

    assert result["amount_paise"] == 9_900
    assert core.get_order(order.order_id).status is OrderStatus.PAID
    assert "refund.partial_settled" in ledger_actions(core, order.trace_id)


def test_refunds_cannot_exceed_order_total_and_final_partial_closes_order(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf3_balance", "idem_hardening_rf_03_balance")
    refunds, _ = refund_service_for(core, engine)

    refunds.initiate_refund(order_id=order.order_id, reason="first", amount_paise=50_000)
    with pytest.raises(ValueError, match="remaining refundable balance"):
        refunds.initiate_refund(order_id=order.order_id, reason="too much", amount_paise=20_000)

    refunds.initiate_refund(order_id=order.order_id, reason="final balance", amount_paise=19_900)
    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED


def test_pending_partial_reserves_balance_but_only_processed_refunds_close_order(
    core_and_engine,
) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf_pending_balance", "idem_hardening_rf_pending_balance")
    refunds, client = refund_service_for(core, engine)
    client.payment.statuses = ["pending", "processed", "processed"]
    first_key = "idem_hardening_pending_500_01"
    second_key = "idem_hardening_processed_199_01"

    first = refunds.initiate_refund(
        order_id=order.order_id,
        reason="first partial",
        amount_paise=50_000,
        idempotency_key=first_key,
    )
    assert first["refund_status"] == "initiated"
    assert core.get_order(order.order_id).status is OrderStatus.PAID

    second = refunds.initiate_refund(
        order_id=order.order_id,
        reason="second partial",
        amount_paise=19_900,
        idempotency_key=second_key,
    )
    assert second["refund_status"] == "processed"
    assert core.get_order(order.order_id).status is OrderStatus.PAID

    retried_first = refunds.initiate_refund(
        order_id=order.order_id,
        reason="first partial",
        amount_paise=50_000,
        idempotency_key=first_key,
    )
    assert retried_first["refund_status"] == "processed"
    assert retried_first["provider_refund_id"] == first["provider_refund_id"]
    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED


def test_refund_webhook_reconciles_and_deduplicates_status_events(
    core_and_engine, monkeypatch
) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_ref_webhook", "idem_hardening_rf_webhook")
    refunds, client = refund_service_for(core, engine)
    client.payment.statuses = ["pending", "processed"]
    first = refunds.initiate_refund(
        order_id=order.order_id,
        reason="first partial",
        amount_paise=50_000,
        idempotency_key="idem_hardening_webhook_500",
    )
    stale_provider_result = RefundRepository(engine).for_idempotency_key(
        order.merchant_id, "idem_hardening_webhook_500"
    )
    assert stale_provider_result is not None
    assert stale_provider_result.status.name == "PENDING"
    refunds.initiate_refund(
        order_id=order.order_id,
        reason="second partial",
        amount_paise=19_900,
        idempotency_key="idem_hardening_webhook_199",
    )
    assert core.get_order(order.order_id).status is OrderStatus.PAID

    from sellable import main as main_module
    from sellable.main import app, get_payment_service, get_refund_service

    monkeypatch.setattr(main_module.registry, "get", lambda _merchant_id: core)
    app.dependency_overrides[get_payment_service] = lambda: None
    app.dependency_overrides[get_refund_service] = lambda: refunds
    payload = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": first["provider_refund_id"],
                    "payment_id": first["provider_payment_id"],
                    "amount": 50_000,
                    "currency": "INR",
                    "status": "processed",
                    "notes": {"local_order_id": order.order_id},
                }
            }
        },
    }
    body, signature = signed(payload)
    headers = {
        "X-Razorpay-Signature": signature,
        "X-Razorpay-Event-Id": "evt_refund_processed_001",
    }
    try:
        with TestClient(app) as http:
            rejected = http.post(
                "/webhooks/razorpay",
                content=body,
                headers={**headers, "X-Razorpay-Signature": "invalid"},
            )
            assert rejected.status_code == 401

            # A valid signature cannot make fractional paise amounts safe
            # to acknowledge; int coercion would incorrectly truncate 50000.75.
            fractional_payload = {
                **payload,
                "payload": {
                    "refund": {
                        "entity": {
                            **payload["payload"]["refund"]["entity"],
                            "amount": 50_000.75,
                        }
                    }
                },
            }
            fractional_body, fractional_signature = signed(fractional_payload)
            fractional = http.post(
                "/webhooks/razorpay",
                content=fractional_body,
                headers={
                    "X-Razorpay-Signature": fractional_signature,
                    "X-Razorpay-Event-Id": "evt_refund_fractional_001",
                },
            )
            assert fractional.status_code == 400, fractional.text
            assert core.get_order(order.order_id).status is OrderStatus.PAID

            # A valid signature cannot make inconsistent refund details safe
            # to acknowledge: keep the provider retrying for reconciliation.
            mismatched_payload = {
                **payload,
                "payload": {
                    "refund": {
                        "entity": {
                            **payload["payload"]["refund"]["entity"],
                            "amount": 50_001,
                        }
                    }
                },
            }
            mismatched_body, mismatched_signature = signed(mismatched_payload)
            mismatch = http.post(
                "/webhooks/razorpay",
                content=mismatched_body,
                headers={
                    "X-Razorpay-Signature": mismatched_signature,
                    "X-Razorpay-Event-Id": "evt_refund_mismatch_001",
                },
            )
            assert mismatch.status_code == 409, mismatch.text
            assert core.get_order(order.order_id).status is OrderStatus.PAID

            settled = http.post("/webhooks/razorpay", content=body, headers=headers)
            assert settled.status_code == 200, settled.text
            assert settled.json()["status"] == "processed"
            assert core.get_order(order.order_id).status is OrderStatus.REFUNDED

            # A late pending response from the create call cannot overwrite
            # the processed webhook state.
            RefundRepository(engine).save(stale_provider_result)
            reconciled = RefundRepository(engine).for_idempotency_key(
                order.merchant_id, "idem_hardening_webhook_500"
            )
            assert reconciled is not None
            assert reconciled.status.name == "PROCESSED"
            actions_before_replay = ledger_actions(core, order.trace_id)

            with engine.connect() as connection:
                delivery_count_before = connection.execute(
                    text("SELECT COUNT(*) FROM webhook_deliveries WHERE delivery_key LIKE 'refund:%'")
                ).scalar_one()
            replay = http.post(
                "/webhooks/razorpay",
                content=body,
                headers={**headers, "X-Razorpay-Event-Id": "attacker-chosen-replay-id"},
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "processed"
            with engine.connect() as connection:
                delivery_count_after = connection.execute(
                    text("SELECT COUNT(*) FROM webhook_deliveries WHERE delivery_key LIKE 'refund:%'")
                ).scalar_one()
            assert delivery_count_after == delivery_count_before

            older = {
                **payload,
                "event": "refund.created",
                "payload": {
                    "refund": {
                        "entity": {
                            **payload["payload"]["refund"]["entity"],
                            "status": "pending",
                        }
                    }
                },
            }
            older_body, older_signature = signed(older)
            out_of_order = http.post(
                "/webhooks/razorpay",
                content=older_body,
                headers={
                    "X-Razorpay-Signature": older_signature,
                    "X-Razorpay-Event-Id": "evt_refund_created_older_001",
                },
            )
            assert out_of_order.status_code == 200, out_of_order.text
    finally:
        app.dependency_overrides.clear()

    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED
    actions_after_replay = ledger_actions(core, order.trace_id)
    assert actions_after_replay.count("refund.settled") == 1
    assert actions_after_replay.count("refund.partial_settled") == 1
    assert len(actions_after_replay) == len(actions_before_replay)


def test_refund_webhook_correlates_ambiguous_create_response(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_ref_webhook_lost", "idem_hardening_rf_webhook_lost")
    refunds, client = refund_service_for(core, engine)
    client.payment.fail_retryably = True
    key = "idem_hardening_webhook_lost_01"

    with pytest.raises(RazorpayRequestError):
        refunds.initiate_refund(
            order_id=order.order_id,
            reason="ambiguous response",
            idempotency_key=key,
        )
    pending = RefundRepository(engine).for_idempotency_key(order.merchant_id, key)
    assert pending is not None
    assert pending.provider_refund_id is None
    assert core.get_order(order.order_id).status is OrderStatus.PAID

    payload = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": "rfnd_webhook_after_timeout",
                    "payment_id": pending.provider_payment_id,
                    "amount": ORDER_TOTAL,
                    "currency": "INR",
                    "status": "processed",
                    "notes": {"local_order_id": order.order_id},
                }
            }
        },
    }
    body, signature = signed(payload)
    result = refunds.handle_webhook(
        body,
        signature,
        event_id="evt_refund_after_timeout_001",
        core_for_merchant=lambda _merchant_id: core,
    )

    recovered = RefundRepository(engine).for_idempotency_key(order.merchant_id, key)
    assert result["status"] == "processed"
    assert recovered is not None
    assert recovered.provider_refund_id == "rfnd_webhook_after_timeout"
    assert core.get_order(order.order_id).status is OrderStatus.REFUNDED



def test_refund_rejects_unpaid_over_amount_and_missing_payment(
    core_and_engine,
) -> None:
    core, engine = core_and_engine
    intent = make_intent()
    order = core.create_order(
        cart=make_cart(),
        intent=intent,
        trace_id="trc_h_rf4",
        idempotency_key="idem_hardening_rf_04",
    )
    refunds, _ = refund_service_for(core, engine)
    with pytest.raises(ValueError, match="PAID or FULFILLED"):
        refunds.initiate_refund(order_id=order.order_id, reason="x")

    paid = settle_paid(core, "trc_h_rf5", "idem_hardening_rf_05")
    with pytest.raises(ValueError, match="between 1 and"):
        refunds.initiate_refund(
            order_id=paid.order_id, reason="x", amount_paise=ORDER_TOTAL + 1
        )

    # PAID with no recorded provider payment: nothing to refund against.
    ghost_consent = core.issue_consent(order.order_id)
    core.consume_consent(ghost_consent.consent_id, order_id=order.order_id)
    core.mark_payment_pending(order.order_id)
    core.mark_paid(order.order_id, provider_ref="")
    with pytest.raises(ValueError, match="No captured provider payment"):
        refunds.initiate_refund(order_id=order.order_id, reason="x")


def test_refund_provider_failure_records_failed(core_and_engine) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_rf6", "idem_hardening_rf_06")
    refunds, client = refund_service_for(core, engine)
    client.payment.fail_next = True

    with pytest.raises(RazorpayRequestError):
        refunds.initiate_refund(order_id=order.order_id, reason="x")

    assert core.get_order(order.order_id).status is OrderStatus.PAID
    actions = ledger_actions(core, order.trace_id)
    assert "refund.failed" in actions
    assert "refund.settled" not in actions


# ---------------------------------------------------------------------------
# Item 10: fulfillment + abort-from-pending with link cancellation
# ---------------------------------------------------------------------------


def test_fulfill_transitions_paid_and_rejects_others(
    commerce_core: CommerceCore,
) -> None:
    intent = make_intent()
    awaiting = commerce_core.create_order(
        cart=make_cart(),
        intent=intent,
        trace_id="trc_h_ful1",
        idempotency_key="idem_hardening_ful_01",
    )
    with pytest.raises(InvalidOrderTransitionError):
        commerce_core.mark_fulfilled(awaiting.order_id)

    paid = settle_paid(commerce_core, "trc_h_ful2", "idem_hardening_ful_02")
    fulfilled = commerce_core.mark_fulfilled(paid.order_id)
    assert fulfilled.status is OrderStatus.FULFILLED
    assert "order.fulfilled" in ledger_actions(commerce_core, paid.trace_id)


def test_stale_payment_order_cancels_link_before_releasing_stock(core_and_engine) -> None:
    core, _ = core_and_engine
    order = core.create_order(
        cart=make_cart(),
        intent=make_intent(),
        trace_id="trc_h_expire_payment",
        idempotency_key="idem_hardening_expire_payment",
    )
    consent = core.issue_consent(order.order_id)
    client = FakeRazorpayClient()
    payments = PaymentService(
        core, RazorpayAdapter(razorpay_settings(), client=client)
    )
    payments.start_payment(order_id=order.order_id, consent_id=consent.consent_id)

    stale = core.get_order(order.order_id).model_copy(
        update={"created_at": utc_now() - timedelta(minutes=16)}
    )
    core.order_repo.save(stale)
    client.payment_link.fail_cancel_once = True

    expire_payment = lambda order_id, scoped_core: payments.cancel_provider_link_for_expiry(
        order_id, commerce=scoped_core
    )
    assert core.expire_stale_unpaid_orders(expire_payment_order=expire_payment) == 0
    assert core.get_order(order.order_id).status is OrderStatus.PAYMENT_PENDING
    assert core.inventory_repo.status_for_order(
        core.merchant_scope, order.order_id
    ) == {"AUDIO-CASE-01": "RESERVED"}

    # The next sweep reconciles and cancels the live link, then aborts and
    # releases the hold exactly once.
    assert core.expire_stale_unpaid_orders(expire_payment_order=expire_payment) == 1
    assert client.payment_link.cancelled == ["plink_test_0001"]
    assert core.get_order(order.order_id).status is OrderStatus.ABORTED
    assert core.inventory_repo.status_for_order(
        core.merchant_scope, order.order_id
    ) == {"AUDIO-CASE-01": "RELEASED"}
    actions = ledger_actions(core, order.trace_id)
    assert actions.index("payment.link_cancelled") < actions.index("order.aborted")
    assert core.expire_stale_unpaid_orders(expire_payment_order=expire_payment) == 0
    assert client.payment_link.cancelled == ["plink_test_0001"]



def test_stale_expiry_cancels_recorded_link_when_provider_lookup_misses(
    core_and_engine, monkeypatch
) -> None:
    core, _ = core_and_engine
    order = core.create_order(
        cart=make_cart(),
        intent=make_intent(),
        trace_id="trc_h_expire_lookup_miss",
        idempotency_key="idem_hardening_expire_lookup_miss",
    )
    consent = core.issue_consent(order.order_id)
    client = FakeRazorpayClient()
    payments = PaymentService(
        core, RazorpayAdapter(razorpay_settings(), client=client)
    )
    payments.start_payment(order_id=order.order_id, consent_id=consent.consent_id)
    link_id = core.get_order(order.order_id).provider_link_id
    assert link_id == "plink_test_0001"

    stale = core.get_order(order.order_id).model_copy(
        update={"created_at": utc_now() - timedelta(minutes=16)}
    )
    core.order_repo.save(stale)
    # Simulate a provider reference search miss while the persisted link ID
    # still identifies the link that must be cancelled before releasing stock.
    monkeypatch.setattr(client.payment_link, "all", lambda _params: {"items": []})
    expire_payment = lambda order_id, scoped_core: payments.cancel_provider_link_for_expiry(
        order_id, commerce=scoped_core
    )

    assert core.expire_stale_unpaid_orders(expire_payment_order=expire_payment) == 1
    assert client.payment_link.cancelled == [link_id]
    assert core.get_order(order.order_id).status is OrderStatus.ABORTED
    assert core.inventory_repo.status_for_order(
        core.merchant_scope, order.order_id
    ) == {"AUDIO-CASE-01": "RELEASED"}
    actions = ledger_actions(core, order.trace_id)
    assert actions.index("payment.link_cancelled") < actions.index("order.aborted")


@pytest.mark.parametrize(
    "response",
    [
        None,
        {},
        {"id": "plink_other", "status": "cancelled"},
        {"id": "plink_test_0001", "status": "created"},
    ],
)
def test_cancel_payment_link_requires_matching_terminal_provider_response(
    monkeypatch, response
) -> None:
    client = FakeRazorpayClient()
    monkeypatch.setattr(client.payment_link, "cancel", lambda _link_id: response)
    adapter = RazorpayAdapter(razorpay_settings(), client=client)

    with pytest.raises(RazorpayRequestError) as error:
        adapter.cancel_payment_link("plink_test_0001")

    assert error.value.retryable is True


def test_cancel_payment_link_accepts_confirmed_expired_response(monkeypatch) -> None:
    client = FakeRazorpayClient()
    monkeypatch.setattr(
        client.payment_link,
        "cancel",
        lambda link_id: {"id": link_id, "status": "expired"},
    )
    adapter = RazorpayAdapter(razorpay_settings(), client=client)

    adapter.cancel_payment_link("plink_test_0001")


def test_cancel_provider_link_before_abort(core_and_engine) -> None:
    core, engine = core_and_engine
    order, _ = start_paid_flow(core, "trc_h_cxl", "idem_hardening_cxl_01")
    client = FakeRazorpayClient()
    rail = RazorpayAdapter(razorpay_settings(), client=client)
    payments = PaymentService(core, rail)

    assert payments.cancel_provider_link(order.order_id, commerce=core) is True
    assert client.payment_link.cancelled == ["plink_test_0001"]
    assert "payment.link_cancelled" in ledger_actions(core, order.trace_id)

    core.mark_aborted(
        order.order_id, reason="rejected", provider_link_cancelled=True
    )
    assert core.get_order(order.order_id).status is OrderStatus.ABORTED

    # No recorded link: nothing to cancel.
    unlinkable = core.create_order(
        cart=make_cart(),
        intent=make_intent(),
        trace_id="trc_h_cxl2",
        idempotency_key="idem_hardening_cxl_02",
    )
    assert payments.cancel_provider_link(unlinkable.order_id, commerce=core) is False

# Razorpay also sends refund events for automatic reversals of uncaptured payments.
def _uncaptured_auto_refund_payload(
    *, payment_id: str, provider_order_id: str | None
) -> dict[str, object]:
    payment_entity: dict[str, object] = {
        "id": payment_id,
        "entity": "payment",
        "captured": False,
        "status": "authorized",
    }
    if provider_order_id is not None:
        payment_entity["order_id"] = provider_order_id
    return {
        "event": "refund.created",
        "payload": {
            "refund": {
                "entity": {
                    "id": "rfnd_auto_uncaptured_01",
                    "entity": "refund",
                    "amount": 50_000,
                    "currency": "INR",
                    "payment_id": payment_id,
                    "status": "processed",
                }
            },
            "payment": {"entity": payment_entity},
        },
    }


def test_uncaptured_auto_refund_is_acknowledged_without_local_refund(
    core_and_engine,
) -> None:
    core, engine = core_and_engine
    refunds, _client = refund_service_for(core, engine)
    body, signature = signed(
        _uncaptured_auto_refund_payload(
            payment_id="pay_auto_uncaptured_01",
            provider_order_id="order_unknown_to_sellable",
        )
    )

    result = refunds.handle_webhook(
        body,
        signature,
        event_id="evt_auto_uncaptured_01",
        core_for_merchant=lambda _merchant_id: pytest.fail(
            "an uncaptured auto-refund must not resolve or mutate a merchant order"
        ),
    )

    assert result["status"] == "ignored"
    assert result["reason"] == "auto_refund_for_uncaptured_payment"
    assert (
        RefundRepository(engine).for_provider_refund_id("rfnd_auto_uncaptured_01")
        is None
    )


def test_uncaptured_auto_refund_conflicting_with_paid_order_stays_retryable_409(
    core_and_engine,
) -> None:
    core, engine = core_and_engine
    order = settle_paid(core, "trc_h_auto_refund_conflict", "idem_hardening_auto_refund_conflict")
    refunds, _client = refund_service_for(core, engine)
    payment_id = core.ledger.last_provider_ref(order.trace_id, action="order.paid")
    assert payment_id is not None and order.provider_order_id is not None
    body, signature = signed(
        _uncaptured_auto_refund_payload(
            payment_id=payment_id,
            provider_order_id=order.provider_order_id,
        )
    )

    with pytest.raises(UnexpectedOrderStateError, match="contradicts a locally captured order"):
        refunds.handle_webhook(
            body,
            signature,
            event_id="evt_auto_uncaptured_conflict",
            core_for_merchant=lambda _merchant_id: core,
        )

    assert core.get_order(order.order_id).status is OrderStatus.PAID
    assert (
        RefundRepository(engine).for_provider_refund_id("rfnd_auto_uncaptured_01")
        is None
    )
