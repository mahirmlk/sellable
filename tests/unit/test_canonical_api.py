"""Phase 5: canonical /commerce/* API, MCP/A2A/UCP surfaces, and
session-gated enforcement — end to end over HTTP."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from sellable.contracts import IntentMandate, utc_now
from sellable.core import CommerceCore
from sellable.ledger.database import Base
from sellable.ledger.service import LedgerRepository


AGENT_KEY = "sellable_demo_key_001"
H = {"X-Agent-Key": AGENT_KEY}


@pytest.fixture
def commerce_core() -> CommerceCore:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return CommerceCore.from_seed(LedgerRepository(engine), engine=engine)


def _client(commerce_core: CommerceCore) -> TestClient:
    from sellable.agents.seller import SellerAgent
    from sellable.gateway import AgentGateway
    from sellable.main import (
        app,
        get_agent_gateway,
        get_commerce,
        get_scoped_commerce,
        get_scoped_commerce_signed,
    )

    gateway = AgentGateway(commerce_core, SellerAgent(commerce_core))
    app.dependency_overrides[get_agent_gateway] = lambda: gateway
    app.dependency_overrides[get_commerce] = lambda: commerce_core
    app.dependency_overrides[get_scoped_commerce] = lambda: commerce_core
    app.dependency_overrides[get_scoped_commerce_signed] = lambda: commerce_core
    return TestClient(app)


def _intent() -> dict:
    return IntentMandate(
        buyer_agent_id="buyer_proto",
        budget_ceiling_paise=600_000,
        allowed_categories=["accessories", "gifting", "snacks"],
        purpose="protocol test",
        expires_at=utc_now() + timedelta(minutes=10),
    ).model_dump(mode="json")


# --- Discovery -------------------------------------------------------------------------------


def test_discovery_surfaces(commerce_core: CommerceCore) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        ucp = client.get("/.well-known/ucp")
        assert ucp.status_code == 200, ucp.text
        doc = ucp.json()
        assert doc["merchant"]["id"] == commerce_core.merchant_scope
        assert "rest" in doc["protocols"]
        assert doc["identity_linking"]["supported"] is True

        profile = client.get("/agent/profile")
        assert profile.status_code == 200
        assert len(profile.json()["agents"]) == 2

        caps = client.get("/agent/capabilities")
        assert caps.status_code == 200
        ids = {c["capability_id"] for c in caps.json()["capabilities"]}
        assert "checkout.authorize" in ids
    finally:
        app.dependency_overrides.clear()


# --- Full canonical flow ---------------------------------------------------------------------------


def test_canonical_commerce_flow(commerce_core: CommerceCore) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        search = client.post(
            "/commerce/search", json={"query": "coffee"}, headers=H
        )
        assert search.status_code == 200, search.text
        assert search.json()

        lookup = client.post(
            "/commerce/catalog/lookup", json={"sku": "AUDIO-CASE-01"}, headers=H
        )
        assert lookup.status_code == 200
        assert lookup.json()["sku"] == "AUDIO-CASE-01"

        reco = client.post(
            "/commerce/recommendations", json={"sku": "AUDIO-CASE-01"}, headers=H
        )
        assert reco.status_code == 200

        cart = client.post("/commerce/cart", json={}, headers=H)
        assert cart.status_code == 200, cart.text
        cart_id = cart.json()["cart_id"]

        add = client.post(
            "/commerce/cart/items",
            json={
                "cart_id": cart_id,
                "op": "add",
                "sku": "AUDIO-CASE-01",
                "quantity": 1,
                "expected_version": 1,
            },
            headers=H,
        )
        assert add.status_code == 200, add.text
        assert add.json()["version"] == 2

        quote = client.post("/commerce/quotes", json={"cart_id": cart_id}, headers=H)
        assert quote.status_code == 200, quote.text
        quote_id = quote.json()["quote_id"]

        neg = client.post(
            "/commerce/quotes/negotiate",
            json={"quote_id": quote_id, "proposed_total_paise": 65_000},
            headers=H,
        )
        assert neg.status_code == 200, neg.text
        assert neg.json()["outcome"] == "ACCEPTED"

        promo = client.post(
            "/commerce/promotions/evaluate", json={"cart_id": cart_id}, headers=H
        )
        assert promo.status_code == 200, promo.text

        checkout = client.post(
            "/commerce/checkout",
            json={"cart_id": cart_id, "quote_id": quote_id},
            headers=H,
        )
        assert checkout.status_code == 200, checkout.text
        checkout_id = checkout.json()["checkout_id"]

        authorized = client.post(
            "/commerce/checkout/authorize",
            json={
                "checkout_id": checkout_id,
                "merchant_state": "KA",
                "customer_state": "KA",
                "shipping_method": "standard",
                "pincode": "560001",
            },
            headers=H,
        )
        assert authorized.status_code == 200, authorized.text
        assert authorized.json()["status"] == "AUTHORIZED"
        assert authorized.json()["grand_total_paise"] == 65_000 + 11_700 + 4_900

        order = client.post(
            "/commerce/orders",
            json={
                "checkout_id": checkout_id,
                "intent": _intent(),
                "idempotency_key": f"idem_canon_{uuid4().hex}",
            },
            headers=H,
        )
        assert order.status_code == 200, order.text
        assert order.json()["amount_paise"] == 65_000 + 11_700 + 4_900
        order_id = order.json()["order_id"]

        fetched = client.get(f"/commerce/orders/{order_id}", headers=H)
        assert fetched.status_code == 200
        assert fetched.json()["status"] == "AWAITING_CONSENT"

        requested_consent = client.post(
            "/agent/consents.request",
            json={"order_id": order_id},
            headers=H,
        )
        assert requested_consent.status_code == 202, requested_consent.text
        assert requested_consent.json()["status"] == "awaiting_human_authorization"
        assert "consent_id" not in requested_consent.json()
        assert commerce_core.get_order(order_id).status.value == "AWAITING_CONSENT"
        assert commerce_core.consent_service.active_for_order(order_id) is None
        # Identical request retries are idempotent in the audit trail.
        client.post("/agent/consents.request", json={"order_id": order_id}, headers=H)
        events = commerce_core.ledger.for_trace(
            commerce_core.get_order(order_id).trace_id
        )
        assert sum(event.action == "consent.requested" for event in events) == 1
    finally:
        app.dependency_overrides.clear()


# --- Session gating -------------------------------------------------------------------------------


def test_session_gates_unnegotiated_capability(
    commerce_core: CommerceCore,
) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        neg = client.post(
            "/commerce/sessions/negotiate",
            json={
                "agent_id": "agent_ext_9",
                "protocol": "ucp",
                "capabilities": ["catalog.search"],
            },
            headers=H,
        )
        assert neg.status_code == 200, neg.text
        session_id = neg.json()["session_id"]
        assert neg.json()["active_capabilities"] == ["catalog.search"]

        ok = client.post(
            "/commerce/search",
            json={"query": "coffee"},
            headers={**H, "X-Session-Id": session_id},
        )
        assert ok.status_code == 200

        denied = client.post(
            "/commerce/cart", json={},
            headers={**H, "X-Session-Id": session_id},
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["detail"]["reason_code"] == "CAPABILITY_NOT_NEGOTIATED"

        fetched = client.get(f"/commerce/sessions/{session_id}", headers=H)
        assert fetched.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_delegation_deny_at_canonical_layer(
    commerce_core: CommerceCore,
) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        denied = client.post(
            "/commerce/cart", json={},
            headers={**H, "X-Delegation-Id": "dlg_unknown"},
        )
        assert denied.status_code == 403, denied.text
    finally:
        app.dependency_overrides.clear()


# --- Post-purchase + identity over HTTP ---------------------------------------------------------------


def test_identity_link_requires_signed_agent_key_in_production(
    commerce_core: CommerceCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    from fastapi.testclient import TestClient

    from sellable.config import Settings
    from sellable.main import app, get_scoped_commerce_signed
    import sellable.auth as auth_module

    app.dependency_overrides[get_scoped_commerce_signed] = lambda: commerce_core
    monkeypatch.setattr(
        auth_module,
        "settings",
        Settings(
            environment="production",
            agent_api_key_hashes=(hashlib.sha256(AGENT_KEY.encode()).hexdigest(),),
        ),
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/commerce/identity/link",
                json={"customer_id": "cust_signed_test"},
                headers=H,
            )
        assert response.status_code == 401, response.text
        assert "HMAC-signed" in response.text
    finally:
        app.dependency_overrides.clear()


def test_returns_refunds_cases_identity_http(
    commerce_core: CommerceCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sellable.main import app
    from sellable.merchant_auth import AuthenticatedUser, get_authenticated_user
    import sellable.main as main_module

    core = commerce_core
    client = _client(core)
    monkeypatch.setattr(main_module.registry, "get", lambda _merchant_id: core)
    app.dependency_overrides[get_authenticated_user] = lambda: AuthenticatedUser(
        auth_user_id="cust_http"
    )
    try:
        link = client.post(
            "/commerce/identity/link",
            json={"customer_id": "cust_http"},
            headers=H,
        )
        assert link.status_code == 200, link.text
        link_id = link.json()["link_id"]
        assert "link_code" not in link.json()
        assert link.json()["status"] == "PENDING"
        spoofed_agent_link = client.post(
            "/commerce/identity/link",
            json={
                "customer_id": "other_customer",
                "agent_id": f"{link.json()['agent_id']}-spoof",
            },
            headers=H,
        )
        assert spoofed_agent_link.status_code == 403, spoofed_agent_link.text

        me_before = client.get(
            "/commerce/identity/me", params={"link_id": link_id}, headers=H
        )
        assert me_before.status_code == 404

        # Agent credentials cannot approve links, even when claiming merchant approval.
        agent_approval = client.post(
            "/commerce/identity/link/approve",
            json={"link_id": link_id, "merchant_approved": True},
            headers=H,
        )
        assert agent_approval.status_code == 403, agent_approval.text

        app.dependency_overrides[get_authenticated_user] = lambda: AuthenticatedUser(
            auth_user_id="different_customer"
        )
        wrong_customer = client.post(
            f"/buyer/identity/links/{link_id}/approve",
            params={"merchant_id": core.merchant_scope},
        )
        assert wrong_customer.status_code == 404, wrong_customer.text

        app.dependency_overrides[get_authenticated_user] = lambda: AuthenticatedUser(
            auth_user_id="cust_http"
        )
        approved = client.post(
            f"/buyer/identity/links/{link_id}/approve",
            params={"merchant_id": core.merchant_scope},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "LINKED"
        retry = client.post(
            f"/buyer/identity/links/{link_id}/approve",
            params={"merchant_id": core.merchant_scope},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["status"] == "LINKED"

        me = client.get(
            "/commerce/identity/me", params={"link_id": link_id}, headers=H
        )
        assert me.status_code == 200
        assert me.json()["customer_id"] == "cust_http"

        case = client.post(
            "/commerce/support/cases",
            json={"summary": "Where is my order?"},
            headers=H,
        )
        assert case.status_code == 200, case.text
        assert case.json()["case_id"].startswith("case_")
    finally:
        app.dependency_overrides.clear()


# --- MCP / A2A / UCP -------------------------------------------------------------------------------------


def test_mcp_bridge(commerce_core: CommerceCore) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        tools = client.get("/mcp/tools", headers=H)
        assert tools.status_code == 200, tools.text
        names = {t["name"] for t in tools.json()}
        assert "catalog_search" in names
        assert "checkout_authorize" in names

        result = client.post(
            "/mcp/call",
            json={"tool": "catalog_lookup", "arguments": {"sku": "AUDIO-CASE-01"}},
            headers=H,
        )
        assert result.status_code == 200, result.text
        assert result.json()["result"]["sku"] == "AUDIO-CASE-01"

        unknown = client.post(
            "/mcp/call", json={"tool": "nope", "arguments": {}}, headers=H
        )
        assert unknown.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("bad_amount", [True, 1.5, "65000"])
@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        ("/commerce/quotes/negotiate", {"quote_id": "quo_unknown", "proposed_total_paise": None}, "proposed_total_paise"),
        ("/commerce/refunds/requests", {"order_id": "ord_unknown", "amount_paise": None, "reason": "test"}, "amount_paise"),
        ("/commerce/checkout/authorize", {"checkout_id": "chk_unknown", "tax_total_paise": None}, "tax_total_paise"),
        ("/commerce/checkout/authorize", {"checkout_id": "chk_unknown", "shipping_total_paise": None}, "shipping_total_paise"),
    ],
)
def test_rest_money_fields_reject_coerced_integers(
    commerce_core: CommerceCore, path: str, body: dict, field: str, bad_amount
) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        body = dict(body)
        body[field] = bad_amount
        response = client.post(path, json=body, headers=H)
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["reason_code"] == "INVALID_INTEGER"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("refund_request", {"order_id": "ord_unknown", "amount_paise": True, "reason": "test"}),
        ("quote_negotiate", {"quote_id": "quo_unknown", "proposed_total_paise": 1.5}),
        ("cart_mutate", {"cart_id": "crt_unknown", "op": "add", "sku": "sku_unknown", "quantity": 1, "expected_version": 2.5}),
    ],
)
def test_mcp_money_and_inventory_fields_reject_coerced_integers(
    commerce_core: CommerceCore, tool: str, arguments: dict
) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        response = client.post(
            "/mcp/call", json={"tool": tool, "arguments": arguments}, headers=H
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["reason_code"] == "INVALID_INTEGER"
    finally:
        app.dependency_overrides.clear()


def test_a2a_bridge(commerce_core: CommerceCore) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        card = client.get("/a2a/card")
        assert card.status_code == 200
        assert {a["actor"] for a in card.json()["actors"]} == {"seller", "service"}

        task = client.post(
            "/a2a/tasks",
            json={
                "actor": "seller",
                "input": {
                    "message": "I need coffee for my desk",
                    "intent": _intent(),
                },
            },
            headers=H,
        )
        assert task.status_code == 200, task.text
        assert task.json()["decision"]["action"] == "QUOTE_READY"

        service_task = client.post(
            "/a2a/tasks",
            json={
                "actor": "service",
                "input": {"message": "what is your discount policy?"},
            },
            headers=H,
        )
        assert service_task.status_code == 200, service_task.text
        assert service_task.json()["decision"]["action"] == "ANSWERED"

        unknown = client.post(
            "/a2a/tasks", json={"actor": "ghost", "input": {}}, headers=H
        )
        assert unknown.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_public_agent_discovery_can_select_merchant(commerce_core, monkeypatch):
    from sellable import main as main_module
    from sellable.main import app

    class TenantCore:
        merchant_scope = "mrc_tenant_scope"

    seen = []

    class PublicGateway:
        def __init__(self, merchant_id):
            self.merchant_id = merchant_id

        def discovery_manifest(self):
            return {"merchant_id": self.merchant_id}

    def gateway_for_core(core):
        seen.append(core.merchant_scope)
        return PublicGateway(core.merchant_scope)

    monkeypatch.setattr(main_module, "_discovery_core", lambda merchant: TenantCore())
    monkeypatch.setattr(main_module, "_agent_gateway_for_core", gateway_for_core)
    client = _client(commerce_core)
    try:
        response = client.get("/.well-known/agents.json?merchant=mrc_tenant_scope")
        assert response.status_code == 200, response.text
        assert response.json()["merchant_id"] == "mrc_tenant_scope"
        assert seen == ["mrc_tenant_scope"]
    finally:
        app.dependency_overrides.clear()


def test_legacy_agent_catalog_uses_authenticated_merchant_key(commerce_core, monkeypatch):
    from sellable import main as main_module
    from sellable.auth import AgentApiKey, get_agent_api_key
    from sellable.main import app

    class TenantCore:
        merchant_scope = "mrc_tenant_scope"

        def __getattr__(self, name):
            return getattr(commerce_core, name)

    tenant_core = TenantCore()
    seen = []

    def core_for_merchant(merchant_id):
        seen.append(merchant_id)
        return tenant_core

    monkeypatch.setattr(main_module.registry, "get", core_for_merchant)
    app.dependency_overrides[get_agent_api_key] = lambda: AgentApiKey(
        key_id="key_tenant",
        merchant_id="mrc_tenant_scope",
        buyer_agent_id="buyer_tenant",
        auth_method="api_key",
    )
    client = _client(commerce_core)
    try:
        response = client.post(
            "/agent/catalog.get",
            json={"sku": "AUDIO-CASE-01"},
            headers=H,
        )
        assert response.status_code == 200, response.text
        assert seen and set(seen) == {"mrc_tenant_scope"}
    finally:
        app.dependency_overrides.clear()


def test_payment_start_and_retry_use_authenticated_merchant_core(commerce_core):
    from sellable.auth import AgentApiKey, get_agent_api_key_signed
    from sellable.contracts import PaymentAttempt
    from sellable.main import (
        app,
        get_payment_service,
        get_scoped_commerce_signed,
    )

    class TenantCore:
        merchant_scope = "mrc_payment_tenant"

    tenant_core = TenantCore()
    seen = []

    class PaymentServiceSpy:
        def start_payment(self, *, order_id, consent_id, commerce=None):
            seen.append(("start", commerce.merchant_scope))
            return PaymentAttempt(
                order_id=order_id,
                provider_order_id="plink_tenant_start",
                idempotency_key="idem_tenant_payment_start",
            )

        def retry_payment(self, *, order_id, commerce=None):
            seen.append(("retry", commerce.merchant_scope))
            return PaymentAttempt(
                order_id=order_id,
                provider_order_id="plink_tenant_retry",
                idempotency_key="idem_tenant_payment_retry",
            )

    client = _client(commerce_core)
    app.dependency_overrides[get_agent_api_key_signed] = lambda: AgentApiKey(
        key_id="tenant_key",
        merchant_id=tenant_core.merchant_scope,
        buyer_agent_id="buyer_tenant",
        auth_method="signed",
    )
    app.dependency_overrides[get_scoped_commerce_signed] = lambda: tenant_core
    app.dependency_overrides[get_payment_service] = lambda: PaymentServiceSpy()
    try:
        started = client.post(
            "/orders/ord_tenant_01/payment",
            json={"consent_id": "consent_tenant_01"},
            headers=H,
        )
        assert started.status_code == 200, started.text

        retried = client.post(
            "/orders/ord_tenant_01/payment/retry",
            headers=H,
        )
        assert retried.status_code == 200, retried.text
        assert seen == [
            ("start", "mrc_payment_tenant"),
            ("retry", "mrc_payment_tenant"),
        ]
    finally:
        app.dependency_overrides.clear()


def test_a2a_task_uses_authenticated_merchant_core(commerce_core, monkeypatch):
    from sellable.main import app, get_scoped_commerce_signed
    from sellable.protocols import a2a

    class TenantCore:
        merchant_scope = "mrc_tenant_scope"

        def __getattr__(self, name):
            return getattr(commerce_core, name)

    captured = {}

    def handle_task(seller_agent, _service_agent, _ctx, *, actor, input):
        captured["merchant_id"] = seller_agent.commerce.merchant_scope
        return {"actor": actor, "merchant_id": captured["merchant_id"]}

    monkeypatch.setattr(a2a, "handle_task", handle_task)
    client = _client(commerce_core)
    app.dependency_overrides[get_scoped_commerce_signed] = lambda: TenantCore()
    try:
        response = client.post(
            "/a2a/tasks",
            json={"actor": "seller", "input": {}},
            headers=H,
        )
        assert response.status_code == 200, response.text
        assert captured["merchant_id"] == "mrc_tenant_scope"
        assert response.json()["merchant_id"] == "mrc_tenant_scope"
    finally:
        app.dependency_overrides.clear()


def test_ucp_negotiate(commerce_core: CommerceCore) -> None:
    from sellable.main import app

    client = _client(commerce_core)
    try:
        neg = client.post(
            "/ucp/negotiate",
            json={
                "agent_id": "agent_ucp_1",
                "protocol": "ucp",
                "capabilities": ["catalog.search", "orders.read"],
            },
            headers={**H, "X-Protocol": "ucp"},
        )
        assert neg.status_code == 200, neg.text
        assert neg.json()["protocol"] == "ucp"
        assert neg.json()["active_capabilities"] == ["catalog.search", "orders.read"]
    finally:
        app.dependency_overrides.clear()
