# External Agent Integration Guide

SELLABLE treats customer-side agents as **first-class external principals**:
they discover merchants, negotiate capabilities, link customer identity,
delegate bounded permissions, and transact through one canonical commerce
core — over REST, MCP, A2A, or UCP.

## 1. Discover a merchant

```http
GET /.well-known/ucp?merchant=<merchant_id> # full merchant declaration (identity, capabilities,
                              # protocols, auth, identity linking, payments, shipping)
GET /.well-known/agents.json?merchant=<merchant_id> # lightweight manifest + delegation notice
GET /agent/profile?merchant=<merchant_id> # platform agents and versions
GET /agent/capabilities?merchant=<merchant_id> # negotiable capability profile
GET /llms.txt?merchant=<merchant_id> # human/agent-readable instructions
GET /catalog.ai.json?merchant=<merchant_id> # machine-readable catalog
GET /a2a/card                # A2A actor card (seller + service)
GET /mcp/tools               # MCP-compatible tool list (agent key required)
GET /acp/status              # ACP scaffold status (disabled by default; no placement claims)
```

The UCP declaration pins `ucp_version: "ucp-1"` (SELLABLE's adapter
version) plus `ucp_spec_reference` and advertises only live capabilities —
no certification is claimed.

## 2. Authenticate

Read requests accept a merchant-issued key in `X-Agent-Key`; its hash resolves
the owning merchant and buyer identity. The demo key works only against local
development data.

Mutating agent requests outside development/test must use HMAC v2.
Send the merchant-issued key as `Authorization: Bearer <key>`; do not send
`X-Agent-Key` on a signed request. Deployed environments require
`X-Signature-Version: v2` and bind the bearer-key hash, request method/path/
query/body, and the authorization context headers `X-Delegation-Id`,
`X-Session-Id`, `X-Protocol`, `X-Customer-Id`, and `X-Trace-Id`. Legacy
dotted v1 signatures are accepted only in development/test.

V2 signs a domain-separated, length-prefixed byte string. Start with
`SELLABLE-AGENT-REQUEST\0v2\0`; append each field as a four-byte unsigned
big-endian UTF-8 byte length followed by the UTF-8 bytes. Fields, in order:
timestamp, nonce, agent ID, uppercase HTTP method, URL path, raw query string,
body SHA-256 hex (empty for no body), SHA-256 hex of the bearer key, then the
five context-header values in the order listed above (empty when absent).
HMAC-SHA256 these bytes with the staging `BUYER_AGENT_HMAC_SECRET` and send
the lowercase hex digest as `X-Signature`. Timestamps are valid for five
minutes and nonces are single-use. Do not send duplicate authentication or
context headers.

Use the exact request body bytes and include every context header you
send. This helper shows the v2 encoding:

```python
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit

CONTEXT = (
    ("X-Delegation-Id", ""),
    ("X-Session-Id", ""),
    ("X-Protocol", ""),
    ("X-Customer-Id", ""),
    ("X-Trace-Id", ""),
)

def signed_headers(url, method, body, agent_key, hmac_secret, agent_id, context=None):
    target = urlsplit(url)
    timestamp = str(int(time.time()))
    nonce = secrets.token_hex(16)
    body_hash = hashlib.sha256(body).hexdigest() if body else ""
    supplied = context or {}
    context_values = tuple(supplied.get(name, default) for name, default in CONTEXT)
    fields = (
        timestamp, nonce, agent_id, method.upper(), target.path, target.query,
        body_hash, hashlib.sha256(agent_key.encode("utf-8")).hexdigest(),
        *context_values,
    )
    canonical = bytearray(b"SELLABLE-AGENT-REQUEST\0v2\0")
    for field in fields:
        value = field.encode("utf-8")
        canonical.extend(len(value).to_bytes(4, "big"))
        canonical.extend(value)
    signature = hmac.new(
        hmac_secret.encode("utf-8"), bytes(canonical), hashlib.sha256
    ).hexdigest()
    headers = {
        "Authorization": f"Bearer {agent_key}",
        "X-Agent-Id": agent_id,
        "X-Timestamp": timestamp,
        "X-Nonce": nonce,
        "X-Signature-Version": "v2",
        "X-Signature": signature,
        "Content-Type": "application/json",
    }
    headers.update({name: value for name, value in zip(
        (item[0] for item in CONTEXT), context_values
    ) if value})
    return headers
```

Production and staging require this form for mutating agent routes; read-only
requests may use the merchant API key. Deployed payments accept Razorpay Test
Mode only.

## 3. Negotiate capabilities

```http
POST /commerce/sessions/negotiate   # AgentProfile {agent_id, protocol,
                                    # capabilities[]} → session with the
                                    # intersected (server-selected) set
POST /ucp/negotiate                 # same handshake, protocol "ucp"
```

Pass `X-Session-Id` on later calls. Calls outside the negotiated set get
`403 CAPABILITY_NOT_NEGOTIATED`. Nothing is assumed from the registry.

## 4. Link customer identity (when needed)

Public browsing needs no identity. Anything customer-scoped does. An agent
may request a link, but only the authenticated customer whose Supabase subject
matches the requested customer ID can approve it. Agent credentials cannot
approve links, assert merchant approval, or read an approval code:

```http
POST /commerce/identity/link                         # {customer_id, agent_id?} → PENDING link metadata (no approval secret)
POST /buyer/identity/links/{link_id}/approve?merchant_id=… # verified Supabase user must match link customer_id
GET  /commerce/identity/me?link_id=…                 # resolved linked context
```

## 5. Delegate bounded permissions

The customer grants a `DelegationGrant` (scopes, amount/frequency limits,
expiry, approval mode). Send it as `X-Delegation-Id`:

- valid delegation → `ALLOW`, call proceeds;
- revoked/expired/scope mismatch → `403`, nothing executes;
- `REQUIRE_CUSTOMER` / `REQUIRE_HUMAN` → `409` hold, resolve approval first.

High-risk scopes (`payment:authorize`, `refund:request`) always need
transaction-bound authorization — a standing delegation alone never
suffices. See `architecture.md` §14.

## 6. Transact (canonical flow)

```http
POST /commerce/cart                    # open a versioned cart
POST /commerce/cart/items              # {op: add|set|remove, sku, quantity, expected_version}
POST /commerce/quotes                  # snapshot a bounded offer
POST /commerce/quotes/negotiate        # propose within floor/round bounds
POST /commerce/promotions/evaluate     # deterministic eligibility + stacking
POST /commerce/checkout                # lock cart → checkout session
POST /commerce/checkout/authorize      # destination required; server computes tax + shipping
POST /commerce/orders                  # {checkout_id, intent, idempotency_key}
GET  /commerce/orders/{id}             # authoritative state + payment ref
POST /commerce/returns                 # settled orders only
POST /commerce/refunds/requests        # merchant-gated ask (never executes)
POST /commerce/support/cases           # case-managed support
```

Accepted quotes expire 30 minutes after creation. Start checkout before that
deadline; after checkout creation, the checkout's own 30-minute window governs
validation and authorization even if the originating quote later expires.

Every canonical path is mirrored under `/v1/*` (e.g.
`POST /v1/commerce/cart`) — same implementation, versioned address.

Before accepting checkout, a merchant owner must configure the store's GST
origin with `PUT /console/store/tax-origin` and `{"state":"KA"}` (two-letter
state code). The buyer agent supplies only `customer_state`, six-digit
`pincode`, and an optional shipping method to checkout authorization. Merchant
origin, tax totals, and shipping totals are never accepted from the agent.

Money moves only after a signed provider webhook; the webhook uses Razorpay's
provider signature, not agent HMAC:

```http
POST /agent/consents.request       # {order_id} → 202 request; never creates or returns consent
POST /buyer/orders/{id}/consent  # verified Supabase subject must match persisted checkout/quote customer_id
POST /orders/{id}/payment        # {consent_id} from buyer confirmation → provider attempt
# provider webhook, Razorpay-signature-verified → reconciled → PAID
# (staging accepts Razorpay Test Mode only; delivery claims and strict
# transitions make duplicate events settle once)
```

Or drive one tool at a time:

```http
POST /mcp/call   # {tool: catalog_search|…|checkout_authorize|…, arguments: {...}}
```

Or talk to an agent actor:

```http
POST /a2a/tasks  # {actor: seller|service, input: {...}}
```

## 7. Track everything

Every call accepts `X-Trace-Id` (server mints `trc_*` otherwise and echoes
it back). Subscribe to outcomes:

```http
POST /console/webhooks/subscriptions   # merchant-owned; secret shown once
```

Deliveries are HMAC-signed (`X-Sellable-Signature`). Replays are
idempotent — consumers must tolerate redelivery.

## 8. Onboard through the sandbox

Local development may use a synthetic merchant and simulated payments.
Staging uses a disposable merchant and Razorpay Test Mode, following
`docs/STAGING_SANDBOX_RUNBOOK.md`; do not use production data or live payment
credentials. Live transactions and a production marker are outside this
sandbox workflow. Ask the staging operator to run onboarding; bring your
`agent_id` and capability list.
