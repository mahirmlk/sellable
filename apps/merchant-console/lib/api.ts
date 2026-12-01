// Production backend is https://api.sellable.shop; localhost is only the
// development fallback. NEXT_PUBLIC_API_URL overrides both when set.
const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ||
  (process.env.NODE_ENV === "production" ? "https://api.sellable.shop" : "http://localhost:8000");

// The backend origin the console talks to — OPEN links and copied URLs must
// point here, never at the console's own domain or a hardcoded host.
export function apiBaseUrl(): string {
  return API_BASE;
}
// In demo mode (no Supabase configured) the console authenticates with the
// public demo key. With Supabase configured, merchant auth uses the JWT.
import * as demoAdapter from "./demo/adapter";
import { DEMO_COOKIE } from "./demo/cookie";

export { DEMO_COOKIE };

/** Demo routing cookie (set by /demo, cleared on sign-in/sign-out and by
 * middleware whenever a real Supabase session exists). Client-only read. */
export function hasDemoCookie(): boolean {
  if (typeof document === "undefined") return false;
  return document.cookie
    .split(";")
    .some((part) => part.trim().startsWith(`${DEMO_COOKIE}=`));
}

export function clearDemoCookie(): void {
  if (typeof document === "undefined") return;
  // Same Path/SameSite as the server-set cookie so the clear actually
  // applies. Secure only in production (localhost has no TLS).
  const secure =
    typeof window !== "undefined" && window.location.protocol === "https:"
      ? "; Secure"
      : "";
  document.cookie = `${DEMO_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax${secure}`;
}

// Demo data applies when Supabase is unconfigured, or when the visitor
// entered through /demo. A signed-in merchant never keeps the cookie
// (cleared on sign-in and by middleware), so a real session always wins
// over demo state — demo functions here never call production APIs.
export const isDemoMode = () =>
  !process.env.NEXT_PUBLIC_SUPABASE_URL || hasDemoCookie();
const AGENT_KEY = process.env.NEXT_PUBLIC_AGENT_KEY || "";

export interface Product {
  id: string;
  merchant_id: string;
  sku: string;
  title: string;
  description: string;
  price_paise: number;
  floor_paise: number;
  stock: number;
  category: string;
  attributes: Record<string, unknown>;
}

export interface HealthResponse {
  status: string;
  // Dev-only fields: production /health returns a minimal liveness shape
  // ({status, database}) to avoid leaking config to unauthenticated
  // callers. Always branch on `status`, never on these flags alone.
  environment?: string;
  database?: string;
  razorpay_configured?: boolean;
}

export interface LedgerEvent {
  event_id: string;
  trace_id: string;
  timestamp: string;
  actor: string;
  action: string;
  inputs: Record<string, unknown>;
  output: Record<string, unknown>;
  reasoning_summary: string | null;
  policy_refs: string[];
  outcome_effect: Record<string, unknown> | null;
  provider_ref: string | null;
  flags: string[];
}

export interface ConsoleTransaction {
  order_id: string;
  trace_id: string;
  status: string;
  amount_paise: number;
  buyer_agent_id: string;
  merchant_id: string;
  quote_id: string;
  idempotency_key: string;
  created_at: string;
  // Enrichment derived from the authoritative ledger (backend)
  channel?: "agent_to_agent" | "human_chat";
  items?: Array<{
    sku: string;
    quantity: number;
    unit_price_paise: number;
    offered_price_paise: number;
    line_total_paise: number;
  }>;
  policy_verdict?: string | null;
  policy_reason?: string | null;
  policy_refs?: string[];
  policy_explanation?: string | null;
  buyer_budget_paise?: number | null;
  consent_id?: string | null;
  consent_status?: string | null;
  consent_expires_at?: string | null;
  payment_status?: string | null;
  payment_order_id?: string | null;
  payment_id?: string | null;
  payment_url?: string | null;
  failure_reason?: string | null;
}

// --- Checkout sessions (durable chat state; the order stays authoritative) ---

export type CheckoutSessionStatus = "ACTIVE" | "ORDER_PLACED" | "COMPLETED" | "ABANDONED";

export interface CheckoutSessionMessage {
  role: string;
  text: string;
  status?: string | null;
  toolCalls?: string[] | null;
}

export interface CheckoutSession {
  session_id: string;
  merchant_id: string;
  buyer_ref: string;
  trace_id: string | null;
  status: CheckoutSessionStatus;
  budget_paise: number | null;
  message: string | null;
  cart: Record<string, unknown> | null;
  decision: Record<string, unknown> | null;
  order_id: string | null;
  messages: CheckoutSessionMessage[];
  title?: string | null;
  archived?: boolean | null;
  created_at: string;
  updated_at: string;
}

export interface CheckoutSessionUpsert {
  session_id?: string;
  buyer_ref?: string;
  budget_paise?: number | null;
  message?: string | null;
  trace_id?: string | null;
  cart?: Record<string, unknown> | null;
  decision?: Record<string, unknown> | null;
  order_id?: string | null;
  messages?: CheckoutSessionMessage[];
  status?: CheckoutSessionStatus;
}

export async function getCheckoutSession(
  buyerRef = "human_chat"
): Promise<CheckoutSession | null> {
  if (isDemoMode()) return demoAdapter.getCheckoutSession(buyerRef);
  try {
    return await apiFetch<CheckoutSession>(
      `/console/checkout/session?buyer_ref=${encodeURIComponent(buyerRef)}`
    );
  } catch (err) {
    // No active session is a normal fresh start, not an error.
    if (err instanceof ApiError && err.isNotFound) return null;
    throw err;
  }
}

export async function saveCheckoutSession(
  body: CheckoutSessionUpsert
): Promise<CheckoutSession> {
  if (isDemoMode()) return demoAdapter.saveCheckoutSession(body);
  return apiFetch<CheckoutSession>("/console/checkout/session", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function closeCheckoutSession(
  sessionId: string
): Promise<CheckoutSession> {
  if (isDemoMode()) return demoAdapter.closeCheckoutSession(sessionId);
  return apiFetch<CheckoutSession>(
    `/console/checkout/session/${encodeURIComponent(sessionId)}/close`,
    { method: "POST" }
  );
}

// --- Checkout session history (multi-session sidebar) ---
//
// History routes are deployed (main.py: checkout/sessions + session/{id}
// GET/PATCH/DELETE). The graceful fallback below stays as a safety net for
// version skew: listCheckoutSessions returns null when the endpoint is
// missing (the history panel hides and single-session behavior is intact).
// Item-route 404s mean unknown/foreign ids, never "not deployed" — only
// 405/501 flip the probe. Do NOT add backend routes here.

export interface CheckoutSessionListItem {
  session_id: string;
  title?: string | null;
  status: CheckoutSessionStatus;
  archived?: boolean | null;
  order_id?: string | null;
  trace_id?: string | null;
  order_status?: string | null;
  amount_paise?: number | null;
  budget_paise?: number | null;
  message?: string | null;
  message_count?: number | null;
  approval_pending?: boolean | null;
  created_at: string;
  updated_at: string;
}

/** 404/405/501 from the LIST route means "not deployed yet", not an error. */
function isHistoryListMissing(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    (err.status === 404 || err.status === 405 || err.status === 501)
  );
}

/**
 * For ITEM routes, only 405/501 mean "not deployed". A 404 is the backend
 * truthfully reporting an unknown/foreign id (main.py validates ownership)
 * — it must not flip the deployment probe, or one bad id would hide the
 * history panel for every later call.
 */
function isHistoryItemMissing(err: unknown): boolean {
  return (
    err instanceof ApiError && (err.status === 405 || err.status === 501)
  );
}

// Tri-state deployment probe: null = unknown, true = confirmed, false =
// confirmed missing. Set once from real responses instead of inferring
// per-call, so a genuine 404 never masquerades as a missing feature.
let historySupport: boolean | null = null;

/** Read the history-route deployment probe (null = not yet probed). */
export function isHistorySupported(): boolean | null {
  return historySupport;
}

/**
 * Lightweight session list for the history sidebar.
 * Returns null when the endpoint is not deployed yet (panel hides) — an
 * empty array means "deployed, but no sessions".
 */
export async function listCheckoutSessions(
  opts: { buyer_ref?: string; include_archived?: boolean; limit?: number; offset?: number } = {}
): Promise<CheckoutSessionListItem[] | null> {
  const params = new URLSearchParams();
  if (opts.buyer_ref) params.set("buyer_ref", opts.buyer_ref);
  if (opts.include_archived) params.set("include_archived", "true");
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const query = params.toString();
  try {
    if (isDemoMode()) return demoAdapter.listCheckoutSessions(opts);
    const rows = await apiFetch<CheckoutSessionListItem[]>(
      `/console/checkout/sessions${query ? `?${query}` : ""}`
    );
    historySupport = true;
    return rows;
  } catch (err) {
    if (isHistoryListMissing(err)) {
      historySupport = false;
      return null;
    }
    throw err;
  }
}

/** Full session by id. Null on unknown/foreign id or missing endpoint. */
export async function getCheckoutSessionById(
  sessionId: string
): Promise<CheckoutSession | null> {
  if (isDemoMode()) return demoAdapter.getCheckoutSessionById(sessionId);
  try {
    const session = await apiFetch<CheckoutSession>(
      `/console/checkout/session/${encodeURIComponent(sessionId)}`
    );
    historySupport = true;
    return session;
  } catch (err) {
    if (isHistoryItemMissing(err)) {
      historySupport = false;
      return null;
    }
    if (err instanceof ApiError && err.isNotFound) return null;
    throw err;
  }
}

export interface CheckoutSessionPatch {
  title?: string;
  archived?: boolean;
}

/** Null when the endpoint is missing or the id is unknown/foreign. */
export async function patchCheckoutSession(
  sessionId: string,
  patch: CheckoutSessionPatch
): Promise<CheckoutSession | null> {
  if (isDemoMode()) return demoAdapter.patchCheckoutSession(sessionId, patch);
  try {
    const session = await apiFetch<CheckoutSession>(
      `/console/checkout/session/${encodeURIComponent(sessionId)}`,
      { method: "PATCH", body: JSON.stringify(patch) }
    );
    historySupport = true;
    return session;
  } catch (err) {
    if (isHistoryItemMissing(err)) {
      historySupport = false;
      return null;
    }
    if (err instanceof ApiError && err.isNotFound) return null;
    throw err;
  }
}

/**
 * Archive a session (hide from history). Prefers PATCH archived:true; falls
 * back to the existing close endpoint when the history routes are missing.
 */
export async function archiveCheckoutSession(sessionId: string): Promise<void> {
  const patched = await patchCheckoutSession(sessionId, { archived: true }).catch(
    () => null
  );
  if (patched) return;
  // Fallback: ABANDONED rows drop out of the active set. Closing a COMPLETED
  // row is a no-op server-side, so this never harms commerce state.
  try {
    await closeCheckoutSession(sessionId);
  } catch (err) {
    // Close also 404s on foreign ids — surface that honestly.
    if (err instanceof ApiError && err.isNotFound) {
      throw new ApiError(404, "Not Found", "Checkout session not found");
    }
    throw err;
  }
}

/**
 * Delete a session from history. The DELETE route archives (never destroys
 * commerce rows); falls back to close when the route is missing.
 */
export async function deleteCheckoutSession(sessionId: string): Promise<void> {
  // Demo isolation: demo sessions live in the localStorage overlay only and
  // must never reach the production API. Every other data function branches
  // on isDemoMode() first; this one was missing the guard.
  if (isDemoMode()) return demoAdapter.deleteCheckoutSession(sessionId);
  try {
    await apiFetch<unknown>(
      `/console/checkout/session/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" }
    );
    historySupport = true;
    return;
  } catch (err) {
    if (!isHistoryItemMissing(err)) throw err;
    historySupport = false;
  }
  await archiveCheckoutSession(sessionId);
}

export interface ConsoleTransactionDetail extends ConsoleTransaction {
  events: LedgerEvent[];
}

export interface ConsoleApproval {
  order_id: string;
  buyer_agent_id: string;
  amount_paise: number;
  reason: string;
  requested_at: string;
  // List rows are always PENDING: approve/reject outcomes arrive as the
  // top-level `{status: "approved"|"rejected"}` of the action response, not
  // as mutated list rows. Derive post-action state from the authoritative
  // order (consent/payment) instead of expecting list rows to change.
  status: "PENDING" | "APPROVED" | "REJECTED";
}

export interface ConsoleGrowthMetrics {
  revenue: number;
  agent_assisted_revenue: number;
  upsell_revenue: number;
  avg_order_value: number;
  total_orders: number;
  upsell_offers: number;
  upsell_accepted: number;
  negotiations: number;
  negotiated_accepted: number;
  countered: number;
  walked_away: number;
}

export interface ConsolePolicySettings {
  merchant_id: string;
  currency: string;
  max_order_value_paise: number;
  max_single_item_value_paise: number;
  max_discount_percent: number;
  allowed_categories: string[];
  max_negotiation_rounds: number;
  max_upsells_per_session: number;
  human_approval_threshold_paise: number;
  // True when no policy row exists yet and these are first-run defaults.
  is_default?: boolean;
}

// --- Agents / system status ---

export type ComponentState = "CONNECTED" | "UNCONFIGURED" | "DEGRADED" | "ERROR" | "OFFLINE";

export interface SystemComponent {
  status: string;
  state: ComponentState;
  mode?: string;
  detail?: string;
  reason?: string | null;
}

export interface PaymentRailStatus {
  provider: string;
  mode: string;
  configured: boolean;
  state: ComponentState;
  webhook_configured: boolean;
  webhook_last_verified_at: string | null;
  reason?: string | null;
  detail?: string;
}

export interface LlmStatus {
  provider: string;
  model: string;
  enabled: boolean;
  status: "scripted" | "connected" | "unconfigured" | "error";
  state: ComponentState;
  mode?: string;
  reason?: string | null;
  detail?: string;
}

export interface AgentsStatusResponse {
  buyer_agent: SystemComponent;
  seller_agent: SystemComponent;
  agent_gateway: SystemComponent;
  policy_engine: SystemComponent;
  ledger: SystemComponent;
  payment_rail: PaymentRailStatus;
  llm: LlmStatus;
  summary: { total_orders: number; paid_orders: number };
}

// --- API error with a structured classification for the UI ---

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly errorCode: string | null;
  readonly body: unknown;
  /** Backend correlation id (X-Trace-Id response header) for support. */
  readonly traceId: string | null;

  constructor(
    status: number,
    statusText: string,
    detail: string,
    body?: unknown,
    errorCode?: string | null,
    traceId?: string | null
  ) {
    super(`API error: ${status} ${statusText}${detail ? ` — ${detail}` : ""}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.errorCode = errorCode ?? null;
    this.body = body;
    this.traceId = traceId ?? null;
  }

  get isAuthFailure(): boolean {
    return this.status === 401 || this.status === 403;
  }
  get isNotFound(): boolean {
    return this.status === 404;
  }
  get isServerError(): boolean {
    return this.status >= 500;
  }
  /** Backend-reported onboarding-required state (403 + machine-readable code). */
  get isOnboardingRequired(): boolean {
    return this.status === 403 && this.errorCode === "onboarding_required";
  }
  /**
   * Neither side of auth is configured (demo console against a production
   * backend without Supabase, or vice versa). The call can never succeed
   * until the deploy matrix matches — surface deployment guidance, not a
   * generic "unauthorized".
   */
  get isAuthNotConfigured(): boolean {
    return this.status === 401 && this.errorCode === "auth_not_configured";
  }
  /** Human-readable deployment guidance for the auth-config mismatch. */
  get authConfigGuidance(): string | null {
    if (!this.isAuthNotConfigured) return null;
    return (
      "Console and backend auth modes disagree: use the demo console only with " +
      "a development backend, or configure the same Supabase project on both sides."
    );
  }
}

// --- Seller agent / chat contracts (mirror backend) ---

export interface IntentMandate {
  mandate_id: string;
  buyer_agent_id: string;
  budget_ceiling_paise: number;
  allowed_categories: string[];
  purpose: string;
  created_at: string;
  expires_at: string;
}

export interface SellerRequestPayload {
  message: string;
  intent: IntentMandate;
  requested_sku?: string | null;
  quantity?: number;
  buyer_offer_paise?: number | null;
  request_upsell?: boolean;
  price_query?: boolean;
  accept_upsell?: boolean;
}

export interface CartItemPayload {
  sku: string;
  quantity: number;
  unit_price_paise: number;
  offered_price_paise: number;
  line_total_paise?: number;
}

export interface CartPayload {
  mandate_id: string;
  intent_ref: string;
  items: CartItemPayload[];
  subtotal_paise: number;
  discount_paise: number;
  total_paise: number;
  upsell_offered: boolean;
  upsell_rationale: string | null;
  negotiation_round: number;
}

export interface PolicyDecisionPayload {
  verdict: "ALLOW" | "DENY" | "NEEDS_HUMAN_APPROVAL";
  reason_code: string | null;
  reasoning_summary: string;
  policy_refs: string[];
}

export interface SellerDecisionPayload {
  trace_id: string;
  action: "QUOTE_READY" | "COUNTERED" | "NEEDS_HUMAN_APPROVAL" | "DENIED" | "NO_MATCH";
  response_message: string;
  cart: CartPayload | null;
  policy_decision: PolicyDecisionPayload | null;
  selected_product: Product | null;
  upsell_product: Product | null;
  tool_calls: string[];
}

export interface OrderCreateResult {
  order_id: string;
  trace_id: string;
  status: string;
  amount_paise: number;
  quote_id: string;
  idempotency_key: string;
  requires_approval?: boolean;
  replayed?: boolean;
}

export interface ConsentInfo {
  consent_id: string;
  order_id: string;
  amount_paise: number;
  payee_id: string;
  purpose: string;
  expires_at: string;
  single_use: boolean;
  status: string;
}

export interface PaymentAttemptPayload {
  attempt_id: string;
  order_id: string;
  provider: string;
  provider_order_id: string;
  provider_payment_id: string | null;
  // Hosted Razorpay Payment Link — the browser only ever receives this
  // public URL; settlement is confirmed exclusively by the signed webhook.
  payment_url: string | null;
  status: "PAYMENT_PENDING" | "CAPTURED" | "FAILED";
  idempotency_key: string;
  failure_reason: string | null;
  created_at: string;
}

export interface BuyerResultPayload {
  trace_id: string;
  action: "READY_FOR_CONSENT" | "NEEDS_HUMAN_APPROVAL" | "DENIED" | "NO_MATCH";
  buyer_summary: string;
  merchant_manifest: Record<string, unknown>;
  seller_decision: SellerDecisionPayload | null;
  order_id: string | null;
  consent_id: string | null;
  mission_id: string | null;
  steps: string[];
}

export interface BuyerMissionPayload {
  mission_id: string;
  merchant_id: string;
  trace_id: string;
  buyer_agent_id: string;
  // Null for DENIED missions — policy refused before any order existed.
  order_id: string | null;
  // Re-derived from the authoritative order on every read — never trusted
  // from any client-side state.
  state:
    | "NEEDS_HUMAN_APPROVAL"
    | "APPROVED"
    | "CONSENT_READY"
    | "PAYMENT_PENDING"
    | "PAID"
    | "VERIFIED"
    | "PAYMENT_FAILED"
    | "ABORTED"
    | "REFUNDED"
    | "DENIED";
  required_action: string;
  order_status: string | null;
  consent_id: string | null;
  mission_message: string;
  budget_paise: number | null;
  requested_sku: string | null;
  quantity: number;
  buyer_offer_paise: number | null;
  negotiated_amount_paise: number | null;
  payment_url: string | null;
  created_at: string;
  updated_at: string;
}

let refreshInflight: Promise<string | null> | null = null;

async function getMerchantToken(): Promise<string | null> {
  try {
    const { isSupabaseConfigured } = await import("@/lib/supabase/client");
    if (!isSupabaseConfigured()) return null;
    const { createClient } = await import("@/lib/supabase/client");
    const supabase = createClient();
    const {
      data: { session },
    } = await supabase.auth.getSession();

    if (session?.expires_at && session.expires_at * 1000 < Date.now() + 60000) {
      // Single-flight refresh: concurrent apiFetch calls share one refresh
      // instead of stampeding the auth server.
      if (!refreshInflight) {
        refreshInflight = supabase
          .auth.refreshSession()
          .then(({ data, error }) =>
            !error && data?.session?.access_token
              ? (data.session.access_token as string)
              : null
          )
          .catch(() => null)
          .finally(() => {
            refreshInflight = null;
          });
      }
      const refreshed = await refreshInflight;
      // Refresh failed: fall through to the stale token (or null) so the
      // caller surfaces one classified 401, not a silent anonymous call.
      return refreshed ?? session?.access_token ?? null;
    }

    return session?.access_token ?? null;
  } catch {
    return null;
  }
}

async function buildApiHeaders(
  extra?: Record<string, string>
): Promise<Record<string, string>> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(extra || {}),
  };
  // A demo key header is ONLY for demo mode. It must never be sent in
  // production — agent-gateway auth is separate from merchant auth.
  if (isDemoMode() && AGENT_KEY) {
    headers["X-Agent-Key"] = AGENT_KEY;
  }
  const token = await getMerchantToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = await buildApiHeaders(
    options?.headers as Record<string, string> | undefined
  );
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });
  if (!res.ok) {
    const { detail, code } = await extractErrorDetail(res);
    throw new ApiError(res.status, res.statusText, detail, null, code, res.headers.get("x-trace-id"));
  }
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(200, "OK", `Malformed JSON from ${path}`, null, null, res.headers.get("x-trace-id"));
  }
}

async function extractErrorDetail(
  res: Response
): Promise<{ detail: string; code: string | null }> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body?.detail === "string") return { detail: body.detail, code: null };
    // FastAPI RequestValidationError shape: [{loc, msg, type}, ...].
    // Summarize instead of dumping a JSON blob into the UI banner.
    if (Array.isArray(body?.detail)) {
      const first = body.detail[0] as { loc?: unknown; msg?: unknown } | undefined;
      const where = Array.isArray(first?.loc) ? first.loc.slice(1).join(".") : "";
      const what = typeof first?.msg === "string" ? first.msg : "Invalid request";
      const extra = body.detail.length > 1 ? ` (+${body.detail.length - 1} more)` : "";
      return { detail: where ? `${what} (${where})${extra}` : `${what}${extra}`, code: null };
    }
    if (body?.detail !== undefined && body.detail !== null) {
      const obj = body.detail as { code?: unknown; message?: unknown };
      if (typeof obj === "object" && typeof obj.message === "string") {
        return {
          detail: obj.message,
          code: typeof obj.code === "string" ? obj.code : null,
        };
      }
      return { detail: JSON.stringify(body.detail), code: null };
    }
  } catch {
    // Non-JSON error body; fall back to the status text.
  }
  return { detail: res.statusText, code: null };
}

// --- Health ---

export async function getHealth(): Promise<HealthResponse> {
  if (isDemoMode()) return demoAdapter.getHealth();
  return apiFetch<HealthResponse>("/health");
}

// --- Agent gateway (agent-key surface; not used by merchant console flows) ---

export async function searchCatalog(
  query = "",
  categories: string[] = []
): Promise<Product[]> {
  if (isDemoMode()) return demoAdapter.searchCatalog(query, categories);
  return apiFetch<Product[]>("/agent/catalog.search", {
    method: "POST",
    body: JSON.stringify({ query, categories }),
  });
}

export async function getAgentManifest(): Promise<Record<string, unknown>> {
  if (isDemoMode()) return demoAdapter.getAgentManifest();
  return apiFetch<Record<string, unknown>>("/.well-known/agents.json");
}

// --- Console: Transactions ---

export async function getConsoleTransactions(
  opts: { limit?: number; offset?: number } = {}
): Promise<ConsoleTransaction[]> {
  if (isDemoMode()) return demoAdapter.getConsoleTransactions(opts);
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const query = params.toString();
  return apiFetch<ConsoleTransaction[]>(`/console/transactions${query ? `?${query}` : ""}`);
}

export async function getConsoleTransactionDetail(
  orderId: string
): Promise<ConsoleTransactionDetail> {
  if (isDemoMode()) return demoAdapter.getConsoleTransactionDetail(orderId);
  return apiFetch<ConsoleTransactionDetail>(`/console/transactions/${orderId}`);
}

// --- Console: Events ---

export async function getConsoleEvents(
  limit = 200,
  offset = 0
): Promise<{ events: LedgerEvent[]; total: number; limit: number; offset: number }> {
  if (isDemoMode()) return demoAdapter.getConsoleEvents(limit, offset);
  return apiFetch(`/console/events?limit=${limit}&offset=${offset}`);
}

// --- Console: Approvals ---

export async function getConsoleApprovals(
  opts: { limit?: number; offset?: number } = {}
): Promise<ConsoleApproval[]> {
  if (isDemoMode()) return demoAdapter.getConsoleApprovals(opts);
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const query = params.toString();
  return apiFetch<ConsoleApproval[]>(`/console/approvals${query ? `?${query}` : ""}`);
}

export async function approveConsoleOrder(
  orderId: string
): Promise<{ status: string; order_id: string; consent_id: string; mission_id: string | null }> {
  if (isDemoMode()) return demoAdapter.approveConsoleOrder(orderId);
  return apiFetch(`/console/approvals/${orderId}/approve`, { method: "POST" });
}

export async function rejectConsoleOrder(
  orderId: string
): Promise<{ status: string; order_id: string }> {
  if (isDemoMode()) return demoAdapter.rejectConsoleOrder(orderId);
  return apiFetch(`/console/approvals/${orderId}/reject`, { method: "POST" });
}

// --- Console: Insights ---

export async function getConsoleInsights(): Promise<ConsoleGrowthMetrics> {
  if (isDemoMode()) return demoAdapter.getConsoleInsights();
  return apiFetch<ConsoleGrowthMetrics>("/console/insights");
}

// --- Console: Policy ---

export async function getConsolePolicy(): Promise<ConsolePolicySettings> {
  if (isDemoMode()) return demoAdapter.getConsolePolicy();
  return apiFetch<ConsolePolicySettings>("/console/policy");
}

export async function updateConsolePolicy(
  updates: Partial<Omit<ConsolePolicySettings, "merchant_id" | "currency">>
): Promise<ConsolePolicySettings> {
  if (isDemoMode()) return demoAdapter.updateConsolePolicy(updates);
  return apiFetch<ConsolePolicySettings>("/console/policy", {
    method: "PUT",
    body: JSON.stringify(updates),
  });
}

// --- Health (public, no key) ---

export async function getHealthPublic(): Promise<HealthResponse> {
  if (isDemoMode()) return demoAdapter.getHealthPublic();
  // Same classified-error contract as apiFetch: never let a 502 HTML page
  // surface as a raw SyntaxError.
  return apiFetch<HealthResponse>("/health");
}

// --- Agents / system status ---

// Shared status cache: overview, sidebar, and topbar each mount the status
// hook, which tripled /agents/status traffic per dashboard render. One
// in-flight request is shared and fresh responses are reused for 15s;
// manual refresh passes force=true to bypass.
// Scoped by auth identity (token hash prefix) so a demo→real or user→user
// switch never serves the previous tenant. Exported clearer for sign-out.
let statusCache: { data: AgentsStatusResponse; at: number; scope: string } | null = null;
let statusInflight: Promise<AgentsStatusResponse> | null = null;
let statusScope: string | null = null;
const STATUS_TTL_MS = 15_000;

async function statusScopeKey(): Promise<string> {
  if (isDemoMode()) return "demo";
  const token = await getMerchantToken();
  return token ? token.slice(-12) : "anon";
}

/** Drop cached status (call on sign-in, sign-out, demo enter/reset). */
export function clearStatusCache(): void {
  statusCache = null;
  statusInflight = null;
  statusScope = null;
}

export async function getAgentsStatus(force = false): Promise<AgentsStatusResponse> {
  if (isDemoMode()) return demoAdapter.getAgentsStatus();
  const scope = await statusScopeKey();
  if (scope !== statusScope) {
    clearStatusCache();
    statusScope = scope;
  }
  if (!force && statusCache && statusCache.scope === scope && Date.now() - statusCache.at < STATUS_TTL_MS) {
    return statusCache.data;
  }
  if (!force && statusInflight) return statusInflight;
  const pending = apiFetch<AgentsStatusResponse>("/agents/status").then((data) => {
    statusCache = { data, at: Date.now(), scope };
    return data;
  });
  if (!force) statusInflight = pending;
  try {
    return await pending;
  } finally {
    if (statusInflight === pending) statusInflight = null;
  }
}

// --- Console commerce flow (merchant JWT, never agent keys) ---

export interface StreamHandlers {
  onEvent: (event: LedgerEvent) => void;
  onError: (error: unknown) => void;
}

export interface StreamOptions {
  // Bounded reconnects before giving up to the caller's polling fallback.
  // Delays back off as baseDelayMs * 2^attempt (2s, 4s, 8s … capped at 10s).
  maxReconnects?: number;
  baseDelayMs?: number;
}

export function streamConsoleEvents(
  handlers: StreamHandlers,
  opts: StreamOptions = {}
): () => void {
  if (isDemoMode()) return demoAdapter.streamConsoleEvents(handlers, opts);
  const maxReconnects = opts.maxReconnects ?? 3;
  const baseDelayMs = opts.baseDelayMs ?? 2000;
  let stopped = false;
  let attempt = 0;
  let timer: number | null = null;
  let controller: AbortController | null = null;

  const clearTimer = () => {
    if (timer !== null) {
      window.clearTimeout(timer);
      timer = null;
    }
  };

  const scheduleReconnect = (err?: unknown) => {
    if (stopped) return;
    // Non-retryable: auth failures will never heal by reconnecting — hand
    // over to the caller's polling fallback / redirect immediately instead
    // of burning the backoff budget.
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      handlers.onError(err);
      return;
    }
    if (attempt >= maxReconnects) {
      // Bounded: hand over to the caller's polling fallback exactly once
      // instead of storming the backend with reconnects.
      handlers.onError(err instanceof Error ? err : new Error("Event stream unavailable after retries"));
      return;
    }
    const delay = Math.min(baseDelayMs * 2 ** attempt, 10_000);
    attempt += 1;
    timer = window.setTimeout(() => {
      timer = null;
      void connect();
    }, delay);
  };

  async function connect() {
    if (stopped) return;
    controller = new AbortController();
    const signal = controller.signal;
    let buffer = "";
    try {
      const res = await fetch(`${API_BASE}/activity/stream`, {
        signal,
        headers: await buildApiHeaders(),
      });
      if (!res.ok || !res.body) {
        // Map to ApiError so callers get status classification
        // (auth short-circuit, onboarding redirect) instead of a bare Error.
        const { detail, code } = await extractErrorDetail(res);
        throw new ApiError(res.status, res.statusText, detail, null, code, res.headers.get("x-trace-id"));
      }
      attempt = 0; // successful handshake resets the backoff
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      for (;;) {
        const { done, value } = await reader.read();
        if (done || stopped) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith("data:")) continue;
          const payload = trimmed.slice(5).trim();
          if (!payload) continue;
          try {
            handlers.onEvent(JSON.parse(payload));
          } catch {
            // Ignore malformed frames
          }
        }
      }
      try {
        reader.cancel();
      } catch {
        // Already closed — nothing to release.
      }
      // Server closed the stream (idle timeout or deploy): reconnect within
      // the same bounded budget, do not treat as a fatal error yet.
      if (!stopped) scheduleReconnect();
    } catch (error) {
      // Intentional close (unmount/navigation): stay silent so React
      // StrictMode remounts and failed handshakes surface honestly.
      if (stopped || signal.aborted) return;
      scheduleReconnect(error);
      // NOTE: onError fires only from scheduleReconnect after the budget is
      // spent (or immediately for 401/403) — exactly once per stream lifetime.
    }
  }

  void connect();
  return () => {
    stopped = true;
    clearTimer();
    controller?.abort();
  };
}

// Backend trace ids match `^trc_[0-9a-f]{32}$` (resolve_trace_id 422s
// anything else). A persisted id from an older format must never be sent
// raw — drop it so the backend mints a fresh trace instead of 422ing.
const TRACE_ID_PATTERN = /^trc_[0-9a-f]{32}$/;

function sanitizeTraceId(traceId: string | null | undefined): string | undefined {
  if (!traceId) return undefined;
  return TRACE_ID_PATTERN.test(traceId) ? traceId : undefined;
}

// --- Merchant store / onboarding (real per-user merchants) ---

export interface StoreInfo {
  merchant_id: string;
  name: string;
  role: string;
  created_at: string;
  tax_origin_state?: string | null;
}

export async function getStore(): Promise<StoreInfo> {
  if (isDemoMode()) return demoAdapter.getStore();
  return apiFetch<StoreInfo>("/console/store");
}

export async function updateMerchantTaxOrigin(state: string): Promise<Pick<StoreInfo, "merchant_id" | "tax_origin_state">> {
  if (isDemoMode()) {
    return { merchant_id: "mrc_demo_store", tax_origin_state: state.toUpperCase() };
  }
  return apiFetch<Pick<StoreInfo, "merchant_id" | "tax_origin_state">>(
    "/console/store/tax-origin",
    { method: "PUT", body: JSON.stringify({ state }) },
  );
}

export async function onboardMerchant(storeName: string): Promise<StoreInfo> {
  if (isDemoMode()) return demoAdapter.onboardMerchant();
  return apiFetch<StoreInfo>("/console/onboarding", {
    method: "POST",
    body: JSON.stringify({ store_name: storeName }),
  });
}

// --- Console catalog (the merchant's own DB-persisted products) ---

export async function getConsoleCatalog(query = ""): Promise<Product[]> {
  if (isDemoMode()) return demoAdapter.getConsoleCatalog(query);
  return apiFetch<Product[]>(
    `/console/catalog${query ? `?query=${encodeURIComponent(query)}` : ""}`
  );
}

export async function getConsoleCatalogItem(sku: string): Promise<Product> {
  if (isDemoMode()) return demoAdapter.getConsoleCatalogItem(sku);
  return apiFetch<Product>(`/console/catalog/${encodeURIComponent(sku)}`);
}

export async function createConsoleProduct(body: {
  sku: string;
  title: string;
  description: string;
  price_paise: number;
  floor_paise: number;
  stock: number;
  category: string;
  attributes: Record<string, unknown>;
}): Promise<Product> {
  if (isDemoMode()) return demoAdapter.createConsoleProduct(body);
  return apiFetch<Product>("/catalog/products", {
    method: "POST",
    body: JSON.stringify({ ...body, merchant_id: "IGNORED" }),
  });
}

// --- Console commerce flow (merchant JWT, never agent keys) ---

export interface RefundResult {
  refund_id: string;
  order_id: string;
  amount_paise: number;
  provider_payment_id: string | null;
  provider_refund_id: string | null;
  refund_status: string;
  reason: string;
  trace_id: string;
}

export async function refundOrder(
  orderId: string,
  reason = "merchant_initiated",
  options?: { amountPaise?: number; idempotencyKey?: string }
): Promise<RefundResult> {
  if (isDemoMode()) return demoAdapter.refundOrder(orderId, reason);
  const params = new URLSearchParams({ reason });
  if (options?.amountPaise !== undefined) params.set("amount_paise", String(options.amountPaise));
  if (options?.idempotencyKey) params.set("idempotency_key", options.idempotencyKey);
  return apiFetch<RefundResult>(`/orders/${orderId}/refund?${params.toString()}`, {
    method: "POST",
  });
}

/** Owner confirms the source system has applied this exact order to stock. */
export async function acknowledgeInventorySourceOrder(
  orderId: string
): Promise<{ status: "acknowledged" | "already_acknowledged"; order_id: string }> {
  if (isDemoMode()) {
    throw new ApiError(403, "Forbidden", "Inventory source acknowledgements are unavailable in demo mode");
  }
  return apiFetch<{ status: "acknowledged" | "already_acknowledged"; order_id: string }>(
    `/console/orders/${encodeURIComponent(orderId)}/inventory/acknowledge`,
    { method: "POST" }
  );
}

/** Mark a paid order FULFILLED (merchant confirmation of delivery). */
export async function fulfillOrder(orderId: string): Promise<{ status: string; order_id: string }> {
  if (isDemoMode()) return demoAdapter.fulfillOrder(orderId);
  return apiFetch<{ status: string; order_id: string }>(`/console/orders/${orderId}/fulfill`, {
    method: "POST",
  });
}

// --- Development-only webhook simulation (goes through the verified boundary) ---

export async function simulatePaymentCapture(orderId: string): Promise<PaymentAttemptPayload> {
  if (isDemoMode()) return demoAdapter.simulatePaymentCapture(orderId);
  return apiFetch<PaymentAttemptPayload>(`/console/orders/${orderId}/simulate-capture`, {
    method: "POST",
  });
}

export async function simulatePaymentFailure(orderId: string): Promise<PaymentAttemptPayload> {
  if (isDemoMode()) return demoAdapter.simulatePaymentFailure(orderId);
  return apiFetch<PaymentAttemptPayload>(`/console/orders/${orderId}/simulate-failure`, {
    method: "POST",
  });
}

export async function consoleSellerRespond(
  body: SellerRequestPayload & { trace_id?: string }
): Promise<SellerDecisionPayload> {
  if (isDemoMode()) {
    const { trace_id, ...payload } = body;
    return demoAdapter.consoleSellerRespond({ ...payload, trace_id });
  }
  // The trace rides the X-Trace-Id header so every negotiation turn in one
  // session lands on the same replayable trace instead of forking a fresh
  // one per counteroffer. Malformed persisted ids are dropped — the backend
  // 422s them and a fresh trace is strictly better than a failed turn.
  const { trace_id, ...payload } = body;
  const cleanTrace = sanitizeTraceId(trace_id);
  return apiFetch<SellerDecisionPayload>("/console/agent/seller/respond", {
    method: "POST",
    headers: cleanTrace ? { "X-Trace-Id": cleanTrace } : undefined,
    body: JSON.stringify(payload),
  });
}

export async function consoleCreateOrder(body: {
  intent: IntentMandate;
  message: string;
  idempotency_key: string;
  request_upsell: boolean;
  trace_id?: string;
  // Checkout must re-evaluate the SAME negotiated quote the seller returned:
  // without these the backend re-quotes at list price and the order diverges
  // from the displayed cart.
  requested_sku?: string | null;
  quantity?: number;
  buyer_offer_paise?: number | null;
}): Promise<OrderCreateResult> {
  if (isDemoMode()) return demoAdapter.consoleCreateOrder(body);
  // Drop malformed persisted trace ids (backend 422s them); the backend
  // mints a fresh trace when none is supplied.
  const cleanBody = body.trace_id && !TRACE_ID_PATTERN.test(body.trace_id)
    ? { ...body, trace_id: undefined }
    : body;
  return apiFetch<OrderCreateResult>("/console/orders", {
    method: "POST",
    body: JSON.stringify(cleanBody),
  });
}

export async function consoleRequestConsent(orderId: string): Promise<ConsentInfo> {
  if (isDemoMode()) return demoAdapter.consoleRequestConsent(orderId);
  return apiFetch<ConsentInfo>(`/console/orders/${orderId}/consent`, {
    method: "POST",
  });
}

export async function consoleStartPayment(
  orderId: string,
  consentId: string
): Promise<PaymentAttemptPayload> {
  if (isDemoMode()) return demoAdapter.consoleStartPayment(orderId, consentId);
  return apiFetch<PaymentAttemptPayload>(`/console/orders/${orderId}/payment`, {
    method: "POST",
    body: JSON.stringify({ consent_id: consentId }),
  });
}

export async function consoleRetryPayment(orderId: string): Promise<PaymentAttemptPayload> {
  if (isDemoMode()) return demoAdapter.consoleRetryPayment(orderId);
  return apiFetch<PaymentAttemptPayload>(`/console/orders/${orderId}/payment/retry`, {
    method: "POST",
  });
}

// --- Agent API keys (merchant-issued credentials for external AI buyers) ---

export interface AgentApiKeyView {
  key_id: string;
  label: string;
  buyer_agent_id: string;
  key_prefix: string;
  created_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
}

export interface AgentKeyCreated {
  plaintext: string;
  key: AgentApiKeyView;
  rotated_from?: AgentApiKeyView;
}

export async function listAgentKeys(): Promise<AgentApiKeyView[]> {
  if (isDemoMode()) return demoAdapter.listAgentKeys();
  const data = await apiFetch<{ keys: AgentApiKeyView[] }>("/console/agent-keys");
  return data.keys ?? [];
}

export async function createAgentKey(body: {
  label: string;
  buyer_agent_id: string;
}): Promise<AgentKeyCreated> {
  if (isDemoMode()) return demoAdapter.createAgentKey(body);
  return apiFetch<AgentKeyCreated>("/console/agent-keys", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function rotateAgentKey(keyId: string): Promise<AgentKeyCreated> {
  if (isDemoMode()) return demoAdapter.rotateAgentKey(keyId);
  return apiFetch<AgentKeyCreated>(
    `/console/agent-keys/${encodeURIComponent(keyId)}/rotate`,
    { method: "POST" }
  );
}

export async function revokeAgentKey(keyId: string): Promise<AgentApiKeyView> {
  if (isDemoMode()) return demoAdapter.revokeAgentKey(keyId);
  return apiFetch<AgentApiKeyView>(
    `/console/agent-keys/${encodeURIComponent(keyId)}`,
    { method: "DELETE" }
  );
}

/** Run the reference AI buyer against the merchant's OWN store (merchant JWT). */
export async function consoleRunBuyerMission(body: {
  buyer_agent_id: string;
  message: string;
  budget_ceiling_paise: number;
  allowed_categories: string[];
  purpose: string;
  expires_at: string;
  request_upsell: boolean;
  requested_sku?: string | null;
  quantity?: number;
  buyer_offer_paise?: number | null;
}): Promise<BuyerResultPayload> {
  if (isDemoMode()) return demoAdapter.consoleRunBuyerMission(body);
  return apiFetch<BuyerResultPayload>("/console/agent/buyer/run", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Authoritative, re-derived state for one persisted buyer mission. */
export async function getBuyerMission(
  missionId: string
): Promise<BuyerMissionPayload> {
  if (isDemoMode()) return demoAdapter.getBuyerMission(missionId);
  return apiFetch<BuyerMissionPayload>(
    `/console/buyer-missions/${encodeURIComponent(missionId)}`
  );
}

/** Recent resumable buyer missions for this merchant (newest first). */
export async function listBuyerMissions(
  limit = 20
): Promise<BuyerMissionPayload[]> {
  if (isDemoMode()) return demoAdapter.listBuyerMissions(limit);
  return apiFetch<BuyerMissionPayload[]>(
    `/console/buyer-missions?limit=${limit}`
  );
}

/**
 * Server-side mission continuation: the backend re-verifies the order,
 * reuses/issues consent, and starts payment through the existing
 * PaymentService — idempotent, never a duplicate order or payment.
 */
export async function continueBuyerMission(
  missionId: string
): Promise<BuyerMissionPayload> {
  if (isDemoMode()) return demoAdapter.continueBuyerMission(missionId);
  return apiFetch<BuyerMissionPayload>(
    `/console/buyer-missions/${encodeURIComponent(missionId)}/continue`,
    { method: "POST" }
  );
}

// --- Console: Operations (event bus, notifications, analytics, webhooks) ---

export interface OpsOverview {
  merchant_id: string;
  outbox: { pending: number; dead_lettered: number };
  risk: { recent_blocks: number; recent_decisions: number };
  fraud: { recent: Array<{ kind: string; subject_id: string; created_at: string }> };
  agent_runs: {
    recent: number;
    failures: number;
    runs: Array<{
      run_id: string;
      trace_id: string;
      agent_id: string;
      agent_version: string;
      status: string;
      outcome: string | null;
      error: string | null;
      started_at: string;
      ended_at: string | null;
    }>;
  };
  webhooks: {
    dispatches: number;
    failures: number;
    recent: Array<{
      dispatch_id: string;
      subscription_id: string;
      event_id: string;
      event_type: string;
      status: string;
      attempts: number;
      last_status_code: number | null;
      last_error: string | null;
      created_at: string;
    }>;
  };
}

export interface MerchantNotification {
  notification_id: string;
  event_type: string;
  title: string;
  body: string;
  urgency: string;
  status: string;
  trace_id: string | null;
  read_at: string | null;
  created_at: string;
}

export interface AnalyticsOverview {
  gmv_paise: number;
  orders_created: number;
  orders_paid: number;
  conversion_rate_bps: number;
  aov_paise: number;
  checkouts_completed: number;
  agent_assisted_checkouts: number;
  refunds_completed: number;
  refund_amount_paise: number;
  returns_created: number;
  promotion_redemptions: number;
  promotion_discount_paise: number;
  computed_at: string;
}

export interface AnalyticsDay {
  date: string;
  gmv_paise: number;
  orders: number;
}

export interface WebhookSubscriptionView {
  subscription_id: string;
  url: string;
  events: string[];
  active: boolean;
  created_at: string;
}

export async function getOpsOverview(): Promise<OpsOverview> {
  if (isDemoMode()) return demoAdapter.getOpsOverview();
  return apiFetch<OpsOverview>("/console/ops/overview");
}

export async function drainEventBus(): Promise<Record<string, number>> {
  if (isDemoMode()) return demoAdapter.drainEventBus();
  return apiFetch<Record<string, number>>("/console/ops/bus/drain", {
    method: "POST",
  });
}

export async function listDeadLetters(): Promise<
  Array<{
    event_id: string;
    event_type: string;
    merchant_id: string;
    aggregate_type: string;
    aggregate_id: string;
    trace_id: string;
    attempts: number;
    last_error: string | null;
    occurred_at: string;
  }>
> {
  if (isDemoMode()) return demoAdapter.listDeadLetters();
  return apiFetch("/console/ops/dead-letters");
}

export async function retryDeadLetter(eventId: string): Promise<unknown> {
  if (isDemoMode()) return demoAdapter.retryDeadLetter(eventId);
  return apiFetch(
    `/console/ops/dead-letters/${encodeURIComponent(eventId)}/retry`,
    { method: "POST" }
  );
}

export async function listNotifications(
  unreadOnly = false
): Promise<MerchantNotification[]> {
  if (isDemoMode()) return demoAdapter.listNotifications(unreadOnly);
  return apiFetch<MerchantNotification[]>(
    `/console/notifications${unreadOnly ? "?unread_only=true" : ""}`
  );
}

export async function markNotificationRead(
  notificationId: string
): Promise<unknown> {
  if (isDemoMode()) return demoAdapter.markNotificationRead(notificationId);
  return apiFetch(
    `/console/notifications/${encodeURIComponent(notificationId)}/read`,
    { method: "POST" }
  );
}

export async function getAnalyticsOverview(
  days = 30
): Promise<AnalyticsOverview> {
  if (isDemoMode()) return demoAdapter.getAnalyticsOverview();
  return apiFetch<AnalyticsOverview>(
    `/console/analytics/overview?days=${days}`
  );
}

export async function getAnalyticsTimeseries(
  days = 30
): Promise<AnalyticsDay[]> {
  if (isDemoMode()) return demoAdapter.getAnalyticsTimeseries();
  return apiFetch<AnalyticsDay[]>(
    `/console/analytics/timeseries?days=${days}`
  );
}

export async function listWebhookSubscriptions(): Promise<
  WebhookSubscriptionView[]
> {
  if (isDemoMode()) return demoAdapter.listWebhookSubscriptions();
  return apiFetch<WebhookSubscriptionView[]>("/console/webhooks/subscriptions");
}

export async function createWebhookSubscription(
  url: string,
  events: string[]
): Promise<WebhookSubscriptionView & { secret: string }> {
  if (isDemoMode()) return demoAdapter.createWebhookSubscription(url, events);
  return apiFetch("/console/webhooks/subscriptions", {
    method: "POST",
    body: JSON.stringify({ url, events }),
  });
}

export async function deleteWebhookSubscription(
  subscriptionId: string
): Promise<unknown> {
  if (isDemoMode()) return demoAdapter.deleteWebhookSubscription(subscriptionId);
  return apiFetch(
    `/console/webhooks/subscriptions/${encodeURIComponent(subscriptionId)}`,
    { method: "DELETE" }
  );
}

export interface WebhookDispatchView {
  dispatch_id: string;
  subscription_id: string;
  event_id: string;
  event_type: string;
  status: string;
  attempts: number;
  last_status_code: number | null;
  last_error: string | null;
  created_at: string;
}

export async function listWebhookDispatches(
  limit = 50
): Promise<WebhookDispatchView[]> {
  if (isDemoMode()) return demoAdapter.listWebhookDispatches();
  return apiFetch<WebhookDispatchView[]>(
    `/console/webhooks/dispatches?limit=${limit}`
  );
}

// --- Console: Customer Service Agent ---

export interface CSResponse {
  trace_id: string;
  action: string;
  response_message: string;
  case_id: string | null;
  order_status: string | null;
  tool_calls: string[];
  stage: string;
  agent_id: string;
  agent_version: string;
  prompt_version: string;
  guardrail_blocks: string[];
}

export async function consoleServiceRespond(body: {
  message: string;
  customer_id?: string | null;
  order_id?: string | null;
  return_id?: string | null;
  action_hint?: string | null;
  items?: Array<{ sku: string; quantity: number }>;
  replacement_sku?: string | null;
  replacement_quantity?: number;
  amount_paise?: number | null;
  reason?: string | null;
}): Promise<CSResponse> {
  if (isDemoMode()) return demoAdapter.consoleServiceRespond(body);
  return apiFetch<CSResponse>("/console/agent/service/respond", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

// --- Console: Evaluation ---

export interface EvalSuiteView {
  suite_id: string;
  name: string;
  version: string;
  description: string;
  cases: number;
  latest_run: {
    run_id: string;
    status: string;
    passed: number;
    failed: number;
    started_at: string;
  } | null;
}

export interface EvalRunSummary {
  run_id: string;
  suite_id: string;
  passed: number;
  failed: number;
  duration_ms: number;
  cost_usd: number;
}

export interface EvalCaseResult {
  result_id: string;
  run_id: string;
  case_id: string;
  passed: boolean;
  score_bps: number;
  duration_ms: number;
  error: string | null;
  details: Record<string, unknown>;
}

export async function listEvalSuites(): Promise<EvalSuiteView[]> {
  if (isDemoMode()) return demoAdapter.listEvalSuites();
  return apiFetch<EvalSuiteView[]>("/console/evals/suites");
}

export async function runEvalSuite(suiteId: string): Promise<EvalRunSummary> {
  if (isDemoMode()) return demoAdapter.runEvalSuite(suiteId);
  return apiFetch<EvalRunSummary>(
    `/console/evals/suites/${encodeURIComponent(suiteId)}/run`,
    { method: "POST" }
  );
}

export async function getEvalRun(runId: string): Promise<{
  run_id: string;
  results: EvalCaseResult[];
}> {
  if (isDemoMode()) return demoAdapter.getEvalRun(runId);
  return apiFetch(`/console/evals/runs/${encodeURIComponent(runId)}`);
}

export interface DriftMetric {
  metric: string;
  baseline: number;
  current: number;
  delta_bps: number;
  drifted: boolean;
}

export async function getEvalDrift(
  days = 7,
  baselineDays = 7
): Promise<{
  drifted: boolean;
  baseline: Record<string, number>;
  current: Record<string, number>;
  metrics: DriftMetric[];
}> {
  if (isDemoMode()) return demoAdapter.getEvalDrift();
  return apiFetch(
    `/console/evals/drift?days=${days}&baseline_days=${baselineDays}`
  );
}

// --- Console: Connectors ---

export interface ConnectorView {
  connector_id: string;
  kind: string;
  provider: string;
  base_url: string;
  active: boolean;
  status: string;
  last_sync_at: string | null;
}

export async function listConnectors(): Promise<ConnectorView[]> {
  if (isDemoMode()) return demoAdapter.listConnectors();
  return apiFetch<ConnectorView[]>("/console/connectors");
}

export async function registerConnector(body: {
  connector_id: string;
  provider?: string;
  kind?: string;
  base_url?: string;
  products_path?: string;
  field_map?: Record<string, string>;
  timeout_seconds?: number;
}): Promise<ConnectorView> {
  if (isDemoMode()) return demoAdapter.registerConnector(body);
  return apiFetch<ConnectorView>("/console/connectors", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteConnector(connectorId: string): Promise<unknown> {
  if (isDemoMode()) return demoAdapter.deleteConnector(connectorId);
  return apiFetch(
    `/console/connectors/${encodeURIComponent(connectorId)}`,
    { method: "DELETE" }
  );
}

export async function connectorHealth(
  connectorId: string
): Promise<{ connector_id: string; ok: boolean; detail: string }> {
  if (isDemoMode()) return demoAdapter.connectorHealth(connectorId);
  return apiFetch(
    `/console/connectors/${encodeURIComponent(connectorId)}/health`
  );
}

export async function syncConnector(
  connectorId: string
): Promise<Record<string, unknown>> {
  if (isDemoMode()) return demoAdapter.syncConnector(connectorId);
  return apiFetch(
    `/console/connectors/${encodeURIComponent(connectorId)}/sync`,
    { method: "POST" }
  );
}

// --- Console: Billing + onboarding readiness ---

export interface BillingView {
  merchant_id: string;
  plan: string;
  window_days: number;
  usage: { orders: number; agent_runs: number; ledger_events: number };
  quotas: {
    orders_per_month: number;
    agent_runs_per_month: number;
    events_per_month: number;
  };
  over_quota: boolean;
}

export async function getBilling(days = 30): Promise<BillingView> {
  if (isDemoMode()) return demoAdapter.getBilling();
  return apiFetch<BillingView>(`/console/billing?days=${days}`);
}

export interface ReadinessView {
  merchant_id: string;
  stage: string;
  checks: Record<string, boolean>;
  activation_ready: boolean;
  evidence?: {
    provider: string;
    payment_credentials_valid: boolean;
    webhook_last_verified_at: string | null;
  } | null;
  sandbox_blockers?: string[];
  /** @deprecated Use sandbox_blockers; retained for older API clients. */
  live_blockers?: string[];
}

export async function getOnboardingReadiness(): Promise<ReadinessView> {
  if (isDemoMode()) return demoAdapter.getOnboardingReadiness();
  return apiFetch<ReadinessView>("/console/onboarding/readiness");
}

// --- Console: Onboarding wizard progress (shared multi-page onboarding) ---

export type OnboardingWizardStep =
  | "welcome"
  | "store"
  | "catalog"
  | "rules"
  | "agents"
  | "payments"
  | "review";

export interface OnboardingWizardProgress {
  merchant_id: string;
  current_step: OnboardingWizardStep;
  completed_steps: OnboardingWizardStep[];
  data: Record<string, unknown>;
  updated_at?: string | null;
}

export async function getOnboardingProgress(): Promise<OnboardingWizardProgress> {
  if (isDemoMode()) {
    // Demo progress lives in session storage (lib/onboarding.ts) and never
    // touches the backend. This client throws so callers fall back locally.
    throw new ApiError(403, "Forbidden", "Demo onboarding uses local progress");
  }
  return apiFetch<OnboardingWizardProgress>("/console/onboarding/progress");
}

export async function saveOnboardingProgress(body: {
  current_step?: OnboardingWizardStep;
  completed_steps?: OnboardingWizardStep[];
  data?: Record<string, unknown>;
}): Promise<OnboardingWizardProgress> {
  if (isDemoMode()) {
    throw new ApiError(403, "Forbidden", "Demo onboarding uses local progress");
  }
  return apiFetch<OnboardingWizardProgress>("/console/onboarding/progress", {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

// --- Console: Replay + metrics ---

export interface ReplayView {
  trace_id: string;
  merchant_id: string;
  order_id: string | null;
  sections: Array<{
    section: string;
    events: Array<{
      action: string;
      actor: string;
      summary: string | null;
      policies: string[];
      outcome: Record<string, unknown> | null;
      at: string;
    }>;
  }>;
  event_count: number;
}

export async function getTransactionReplay(
  orderId: string
): Promise<ReplayView> {
  if (isDemoMode()) return demoAdapter.getTransactionReplay(orderId);
  return apiFetch<ReplayView>(
    `/console/transactions/${encodeURIComponent(orderId)}/replay`
  );
}

export async function getAgentMetrics(
  days = 7
): Promise<Record<string, unknown>> {
  if (isDemoMode()) return demoAdapter.getAgentMetrics();
  return apiFetch(`/console/metrics/agents?days=${days}`);
}

export async function getCommerceMetrics(
  days = 30
): Promise<Record<string, unknown>> {
  if (isDemoMode()) return demoAdapter.getCommerceMetrics();
  return apiFetch(`/console/metrics/commerce?days=${days}`);
}
