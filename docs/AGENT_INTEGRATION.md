# External Agent Integration Guide

SELLABLE treats customer-side agents as **first-class external principals**:
they discover merchants, negotiate capabilities, link customer identity,
delegate bounded permissions, and transact through one canonical commerce
core — over REST, MCP, A2A, or UCP.

## 1. Discover a merchant

```http
GET /.well-known/ucp          # full merchant declaration (identity, capabilities,
                              # protocols, auth, identity linking, payments, shipping)
GET /.well-known/agents.json  # lightweight manifest + delegation notice
GET /agent/profile            # platform agents and versions
GET /agent/capabilities       # negotiable capability profile
GET /llms.txt                 # human/agent-readable instructions
GET /catalog.ai.json          # machine-readable catalog
GET /a2a/card                # A2A actor card (seller + service)
GET /mcp/tools               # MCP-compatible tool list (agent key required)
GET /acp/status              # ACP scaffold status (disabled by default; no placement claims)
```

The UCP declaration pins `ucp_version: "ucp-1"` (SELLABLE's adapter
version) plus `ucp_spec_reference` and advertises only live capabilities —
no certification is claimed.

## 2. Authenticate

Two mechanisms, usable together:

- **API key**: `X-Agent-Key` header (merchant-issued; plaintext shown once
  in the console under Storefront → Agent API Keys), or the demo key
  outside production.
- **Signed requests**: deployed environments require HMAC v2 with
  `Authorization: Bearer <key>`, `X-Agent-Id`, `X-Timestamp`, `X-Nonce`,
  `X-Signature-Version: v2`, and `X-Signature`. The signature binds the
  bearer-key hash, request method/path/query/body, and the authorization
  context headers `X-Delegation-Id`, `X-Session-Id`, `X-Protocol`,
  `X-Customer-Id`, and `X-Trace-Id`. Legacy dotted v1 signatures are accepted
  only in development/test.

V2 signs a domain-separated, length-prefixed byte string. Start with
`SELLABLE-AGENT-REQUEST\0v2\0`; append each field as a four-byte unsigned
big-endian UTF-8 byte length followed by the UTF-8 bytes. Fields, in order:
timestamp, nonce, agent ID, uppercase HTTP method, URL path, raw query string,
body SHA-256 hex (empty when there is no body), SHA-256 hex of the bearer key,
then the five context-header values in the order listed above (empty when a
header is absent). HMAC-SHA256 that byte string using the configured shared
agent signing secret and send the lowercase hex digest in `X-Signature`.
Do not send duplicate `Authorization` or context headers.

Mutating canonical routes require the signed variant; reads accept either.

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

Public browsing needs no identity. Anything customer-scoped does. The agent may request a link, but only the authenticated customer whose Supabase subject matches the requested customer ID can approve it. Agent credentials cannot approve links, assert merchant approval, or read an approval code:

```http
POST /commerce/identity/link                         # {customer_id, agent_id?} → PENDING link metadata (no approval secret)
POST /buyer/identity/links/{link_id}/approve?merchant_id=… # verified Supabase user must match the link customer_id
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
suffices. See `SELLABLE_ARCHITECTURE.md` §14.

## 6. Transact (canonical flow)

```http
POST /commerce/cart                    # open a versioned cart
POST /commerce/cart/items              # {op: add|set|remove, sku, quantity, expected_version}
POST /commerce/quotes                  # snapshot a bounded offer
POST /commerce/quotes/negotiate        # propose within floor/round bounds
POST /commerce/promotions/evaluate     # deterministic eligibility + stacking
POST /commerce/checkout                # lock cart → checkout session
POST /commerce/checkout/authorize      # validate → price → risk → authorize
POST /commerce/orders                  # {checkout_id, intent, idempotency_key}
GET  /commerce/orders/{id}             # authoritative state + payment ref
POST /commerce/returns                 # settled orders only
POST /commerce/refunds/requests        # merchant-gated ask (never executes)
POST /commerce/support/cases           # case-managed support
```

Every canonical path is mirrored under `/v1/*` (e.g.
`POST /v1/commerce/cart`) — same implementation, versioned address.

Money moves only on verified webhooks (signed agent auth on all three):

```http
POST /agent/consents.request   # {order_id} → 202 request; never returns/creates consent
POST /buyer/orders/{id}/consent # verified Supabase user must match the persisted checkout/quote customer_id
# Merchant owners have no consent authority unless they are the recorded buyer.
POST /orders/{id}/payment      # {consent_id} from buyer confirmation → provider attempt (PAYMENT_PENDING)
# provider webhook, HMAC-verified → reconciled → PAID (Razorpay + Stripe
# share the orchestrated boundary: idempotent delivery claims, exact amount
# match, strict transitions; duplicates collapse to one settlement)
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

New agents prove themselves without real money or production data: a
synthetic merchant, catalog, and simulated payments, then the gated
workflow register → handshake → credential → connect → conformance →
security → scenarios → trust → approval → production marker. Ask the
merchant operator to run onboarding; bring your `agent_id` and capability
list.

