"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import { Save, Check, ArrowRight } from "lucide-react";
import {
  getStore,
  getConsolePolicy,
  isDemoMode,
  updateMerchantTaxOrigin,
  updateConsolePolicy,
  type ConsolePolicySettings,
  type StoreInfo,
} from "@/lib/api";
import { StatusIndicator } from "@/components/dashboard/status-indicator";
import { useSystemStatus, classifyError, type StatusError } from "@/components/dashboard/use-system-status";
import { providerLabel, modelLabel, llmDisplayState } from "@/lib/llm-display";
import { EmptyState } from "@/components/dashboard/empty-state";
import { TableSkeleton } from "@/components/dashboard/loading-skeleton";
import { ErrorBanner } from "@/components/dashboard/error-banner";
import { RefreshButton } from "@/components/dashboard/commerce-ui";
import {
  Section,
  PartialBanner,
} from "@/components/dashboard/tier-fallbacks";

const LLM_STATE_TEXT: Record<string, { text: string; color: string }> = {
  connected: { text: "Connected", color: "text-green-700" },
  scripted: { text: "Scripted", color: "text-amber-600" },
  unconfigured: { text: "Unconfigured", color: "text-amber-600" },
  error: { text: "Error", color: "text-red-700" },
  unknown: { text: "Unknown", color: "text-neutral-400" },
};

const PRIMARY_PILL =
  "inline-flex items-center gap-2 h-9 px-5 rounded-full bg-ink text-white text-[13px] font-semibold shadow-sm hover:bg-ink-2 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-accent active:scale-[0.98]";
const APPLE_INPUT =
  "h-9 rounded-[10px] bg-white border border-black/[0.12] text-[14px] text-neutral-900 px-3 placeholder:text-neutral-400 focus:outline-none focus:border-hairline focus:ring-[3px] focus:ring-ink/20 transition-shadow";
const CROSS_LINK =
  "mt-3 inline-flex items-center gap-1.5 text-[13px] font-medium text-accent-strong hover:underline focus-visible:outline-2 focus-visible:outline-accent";
const ROW = "py-3 flex items-center justify-between gap-3 border-b border-black/[0.06] last:border-b-0";

function TraceRef({ traceId }: { traceId?: string | null }) {
  if (!traceId) return null;
  return (
    <span className="mt-1 block text-[12px] opacity-80 font-mono">
      Reference: {traceId}
    </span>
  );
}

function PolicyLoadBanner({ error, loading }: { error: StatusError | null; loading: boolean }) {
  if (loading) return null;
  if (!error) return null;
  // No merchant store yet: onboarding, not an auth failure. The dashboard
  // guard also redirects, but a direct visit here must explain itself.
  if (error.code === "onboarding_required") {
    return (
      <div className="rounded-2xl bg-blue-50 border border-blue-200/60 px-4 py-3 flex flex-wrap items-center gap-3">
        <p className="min-w-0 flex-1 text-[13px] text-blue-900">
          Your account has no merchant store yet. Finish setup to configure selling rules.
        </p>
        <Link
          href="/dashboard/onboarding"
          className="inline-flex items-center gap-1.5 h-8 px-4 rounded-full bg-ink text-white text-[13px] font-semibold hover:bg-ink-2 transition-colors focus-visible:outline-2 focus-visible:outline-accent"
        >
          Continue setup <ArrowRight size={12} />
        </Link>
      </div>
    );
  }
  const message =
    error.kind === "auth"
      ? "Authentication problem — policy could not be loaded. Sign in again or check the backend Supabase configuration."
      : error.kind === "endpoint"
        ? "Wrong endpoint — the policy route was not found on the backend."
        : error.kind === "network"
          ? "Backend unreachable — policy could not be loaded."
          : error.kind === "contract"
            ? "Malformed policy response from the backend."
            : `Backend error while loading policy: ${error.message}`;
  return (
    <div>
      <ErrorBanner message={message} />
      <TraceRef traceId={error.traceId} />
    </div>
  );
}

function DefaultPolicyBanner({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div className="rounded-2xl bg-amber-50 border border-amber-200/60 px-4 py-3">
      <p className="text-[13px] text-amber-900">
        No saved policy yet — these are first-run defaults, not an error. Review
        them and <span className="font-semibold">Save changes</span> to activate
        your store&apos;s guardrails.
      </p>
    </div>
  );
}

export default function SettingsPage() {
  const [policy, setPolicy] = useState<ConsolePolicySettings | null>(null);
  const [store, setStore] = useState<StoreInfo | null>(null);
  const [taxOrigin, setTaxOrigin] = useState("");
  const [storeLoading, setStoreLoading] = useState(true);
  const [taxOriginSaving, setTaxOriginSaving] = useState(false);
  const [taxOriginMessage, setTaxOriginMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState<Partial<ConsolePolicySettings>>({});
  const [loading, setLoading] = useState(true);
  const [policyError, setPolicyError] = useState<StatusError | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<"success" | "error" | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const { data: status, loading: statusLoading, error: statusError, reload: reloadStatus } = useSystemStatus();
  const demoMode = isDemoMode();

  const fetchPolicy = useCallback(async () => {
    setLoading(true);
    setPolicyError(null);
    try {
      const p = await getConsolePolicy();
      setPolicy(p);
      setEditing({});
    } catch (err) {
      setPolicy(null);
      setPolicyError(classifyError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const t = window.setTimeout(() => void fetchPolicy(), 0);
    return () => window.clearTimeout(t);
  }, [fetchPolicy]);

  const fetchStore = useCallback(async () => {
    setStoreLoading(true);
    try {
      const loaded = await getStore();
      setStore(loaded);
      setTaxOrigin(loaded.tax_origin_state ?? "");
    } catch {
      setStore(null);
    } finally {
      setStoreLoading(false);
    }
  }, []);

  useEffect(() => {
    const t = window.setTimeout(() => void fetchStore(), 0);
    return () => window.clearTimeout(t);
  }, [fetchStore]);

  const handleRefresh = () => {
    void fetchPolicy();
    void fetchStore();
    reloadStatus();
  };

  const handleSaveTaxOrigin = async () => {
    const state = taxOrigin.trim().toUpperCase();
    if (!/^[A-Z]{2}$/.test(state)) {
      setTaxOriginMessage("Enter a two-letter state code, such as KA.");
      return;
    }
    setTaxOriginSaving(true);
    setTaxOriginMessage(null);
    try {
      const updated = await updateMerchantTaxOrigin(state);
      setTaxOrigin(updated.tax_origin_state ?? state);
      setStore((currentStore) => currentStore
        ? { ...currentStore, tax_origin_state: updated.tax_origin_state ?? state }
        : currentStore);
      setTaxOriginMessage("Tax origin saved. Checkout pricing now uses this merchant state.");
    } catch {
      setTaxOriginMessage("Could not save the tax origin. Check your owner access and try again.");
    } finally {
      setTaxOriginSaving(false);
    }
  };

  const handleChange = (key: keyof ConsolePolicySettings, value: string) => {
    if (!policy) return;
    let parsed: string | number | string[];
    if (key === "allowed_categories") {
      parsed = value.split(",").map((s) => s.trim()).filter(Boolean);
    } else if (key === "merchant_id" || key === "currency") {
      parsed = value;
    } else {
      parsed = parseInt(value, 10) || 0;
    }
    setEditing((prev) => ({ ...prev, [key]: parsed }));
  };

  const current = policy ? { ...policy, ...editing } : null;

  const handleSave = async () => {
    if (!policy || Object.keys(editing).length === 0) return;
    // Client-side guardrails mirror the backend contract (PositivePaise,
    // 0-100 discount, non-negative counts) so a cleared field fails fast
    // here instead of surfacing a generic 422 from the API.
    const merged = { ...policy, ...editing };
    const positivePaise: Array<keyof ConsolePolicySettings> = [
      "max_order_value_paise",
      "max_single_item_value_paise",
      "human_approval_threshold_paise",
    ];
    for (const key of positivePaise) {
      const v = merged[key];
      if (typeof v !== "number" || !Number.isInteger(v) || v <= 0) {
        setSaveMsg(null);
        setValidationError(`${String(key)} must be a positive whole paise amount.`);
        return;
      }
    }
    if (
      typeof merged.max_discount_percent !== "number" ||
      merged.max_discount_percent < 0 ||
      merged.max_discount_percent > 100
    ) {
      setSaveMsg(null);
      setValidationError("max_discount_percent must be between 0 and 100.");
      return;
    }
    for (const key of ["max_negotiation_rounds", "max_upsells_per_session"] as const) {
      const v = merged[key];
      if (typeof v !== "number" || !Number.isInteger(v) || v < 0) {
        setSaveMsg(null);
        setValidationError(`${key} must be a whole number of 0 or more.`);
        return;
      }
    }
    if (merged.human_approval_threshold_paise > merged.max_order_value_paise) {
      setSaveMsg(null);
      setValidationError("The approval threshold cannot exceed the max order value.");
      return;
    }
    setValidationError(null);
    setSaving(true);
    setSaveMsg(null);
    try {
      const allowed = ["max_order_value_paise", "max_single_item_value_paise", "max_discount_percent", "allowed_categories", "max_negotiation_rounds", "max_upsells_per_session", "human_approval_threshold_paise"];
      const payload: Record<string, unknown> = {};
      for (const key of allowed) {
        if (key in editing) payload[key] = editing[key as keyof ConsolePolicySettings];
      }
      const updated = await updateConsolePolicy(payload);
      setPolicy(updated);
      setEditing({});
      setSaveMsg("success");
      setTimeout(() => setSaveMsg(null), 3000);
    } catch {
      setSaveMsg("error");
      setTimeout(() => setSaveMsg(null), 3000);
    } finally { setSaving(false); }
  };

  const hasChanges = Object.keys(editing).length > 0;

  const sellingFields = [
    { label: "Max order value", key: "max_order_value_paise" as const, isPaise: true },
    { label: "Max item value", key: "max_single_item_value_paise" as const, isPaise: true },
    { label: "Max discount", key: "max_discount_percent" as const, isPaise: false, suffix: "%" },
    { label: "Negotiation rounds", key: "max_negotiation_rounds" as const, isPaise: false },
    { label: "Max upsells / session", key: "max_upsells_per_session" as const, isPaise: false },
    { label: "Approval threshold", key: "human_approval_threshold_paise" as const, isPaise: true, highlight: true },
  ];

  const llmState = llmDisplayState(status?.llm ?? null);
  const llmMeta = LLM_STATE_TEXT[llmState] ?? LLM_STATE_TEXT.unknown;

  return (
    <div className="px-6 lg:px-8 py-6 space-y-6 max-w-[1200px]">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="font-[var(--font-mono)] text-[11px] tracking-[0.12em] uppercase text-faint">
            Configure
          </div>
          <h1 className="mt-1.5 text-[24px] font-semibold tracking-[-0.01em] text-ink">
            Settings
          </h1>
          <p className="mt-1 max-w-[46rem] text-[13px] leading-relaxed text-muted">
            Identity, selling limits, payments, AI, and security. Policy edits take effect immediately and are written to the ledger.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <RefreshButton onRefresh={handleRefresh} loading={loading || statusLoading} />
          <button onClick={() => void handleSave()} disabled={!hasChanges || saving || !current} className={PRIMARY_PILL}>
            <Save size={13} /> {saving ? "Saving…" : "Save changes"}
          </button>
        </div>
      </div>

      {saveMsg === "success" && (
        <div className="rounded-2xl bg-green-50 border border-green-200/60 px-4 py-3 flex items-center gap-2.5">
          <span className="flex items-center justify-center size-6 rounded-full bg-green-100 shrink-0" aria-hidden>
            <Check size={13} className="text-green-700" />
          </span>
          <span className="text-[13px] text-green-900">
            Policy updated successfully. Changes are enforced immediately.
          </span>
        </div>
      )}
      {saveMsg === "error" && <ErrorBanner message="Failed to update policy. Please try again." onRetry={() => void handleSave()} />}
      {validationError && <PartialBanner message={validationError} />}

      <PolicyLoadBanner error={policyError} loading={loading} />
      {!loading && !policyError && <DefaultPolicyBanner show={policy?.is_default === true} />}

      {loading ? (
        <TableSkeleton rows={8} />
      ) : !current ? (
        <EmptyState title="Policy unavailable" message="Policy could not be loaded from the backend." />
      ) : (
        <>
          {/* Store — identity + what the seller may sell */}
          <Section
            title="Store"
            hint="Identity · read-only"
            description="Which store these settings belong to."
          >
            <div className="py-2 border-b border-black/[0.06]">
              <div className="text-[13px] text-neutral-500 mb-1">Merchant</div>
              <div className="text-[15px] font-medium text-neutral-900">{current.merchant_id}</div>
            </div>
            <div className="py-2 border-b border-black/[0.06]">
              <div className="text-[13px] text-neutral-500 mb-1">Currency</div>
              <div className="text-[15px] font-medium text-neutral-900">{current.currency}</div>
            </div>
            <div className="pt-3">
              <div className="text-[13px] text-neutral-500 mb-2">Allowed categories</div>
              <input
                type="text"
                value={current.allowed_categories.join(", ")}
                onChange={(e) => handleChange("allowed_categories", e.target.value)}
                className={`${APPLE_INPUT} w-full`}
                style={{ borderColor: "allowed_categories" in editing ? "var(--c-ink)" : undefined }}
              />
              <div className="text-[12px] text-neutral-400 mt-1.5">Comma-separated list of allowed product categories</div>
            </div>
          </Section>

          <Section
            title="Tax and delivery"
            hint={store?.tax_origin_state ? `Origin ${store.tax_origin_state}` : "Setup required"}
            description="Server-side checkout pricing uses this store origin and the buyer's destination."
          >
            <div className="flex flex-wrap items-end gap-3 py-2">
              <label className="grid gap-1.5 text-[13px] text-neutral-500">
                Merchant origin state
                <input
                  type="text"
                  value={taxOrigin}
                  onChange={(event) => setTaxOrigin(event.target.value.toUpperCase().slice(0, 2))}
                  maxLength={2}
                  placeholder="KA"
                  disabled={storeLoading || demoMode || store?.role !== "owner"}
                  className={`${APPLE_INPUT} w-24 uppercase`}
                  aria-label="Merchant origin state code"
                />
              </label>
              <button
                onClick={() => void handleSaveTaxOrigin()}
                disabled={storeLoading || taxOriginSaving || demoMode || store?.role !== "owner" || !taxOrigin}
                className={PRIMARY_PILL}
              >
                <Save size={13} /> {taxOriginSaving ? "Saving…" : "Save state"}
              </button>
            </div>
            <p className="text-[12px] leading-relaxed text-neutral-500">
              Checkout requires the buyer&apos;s two-letter destination state and six-digit pincode. The backend calculates tax and shipping; agent-supplied totals and merchant origin are rejected.
            </p>
            {demoMode && <p className="mt-2 text-[12px] text-amber-700">Demo mode uses a fixed sample origin. Changes are disabled and are not saved.</p>}
            {taxOriginMessage && <p role="status" className="mt-2 text-[12px] text-neutral-600">{taxOriginMessage}</p>}
            {!storeLoading && !store?.tax_origin_state && !demoMode && (
              <p className="mt-2 text-[12px] text-amber-700">Set this before checkout can be priced or authorized.</p>
            )}
          </Section>

          {/* Selling — the editable policy core (full editor lives in Selling Rules) */}
          <Section
            title="Selling"
            hint={hasChanges ? "Unsaved changes" : undefined}
            description="The same limits as Selling rules. Edit them here or there."
          >
            {sellingFields.map((field) => {
              const value = current[field.key];
              const isEditing = field.key in editing;
              const unit = field.suffix ?? (field.isPaise ? "₹" : "");
              return (
                <div key={field.key} className={ROW}>
                  <span className={`text-[13px] ${field.highlight ? "font-medium text-accent-strong" : "text-neutral-500"}`}>{field.label}</span>
                  <div className="flex items-center gap-2">
                    {field.isPaise ? (
                      <input
                        type="number"
                        value={Math.round((value as number) / 100)}
                        onChange={(e) => handleChange(field.key, String(parseInt(e.target.value || "0", 10) * 100))}
                        className="w-[120px] h-9 rounded-[10px] bg-white border text-[14px] text-right tabular-nums px-2.5 text-neutral-900 focus:outline-none focus:border-hairline focus:ring-[3px] focus:ring-ink/20 transition-shadow"
                        style={{ borderColor: isEditing ? "var(--c-ink)" : "var(--c-hairline)" }}
                        aria-label={field.label}
                      />
                    ) : (
                      <input
                        type="number"
                        value={value as number}
                        onChange={(e) => handleChange(field.key, e.target.value)}
                        className="w-[80px] h-9 rounded-[10px] bg-white border text-[14px] text-right tabular-nums px-2.5 text-neutral-900 focus:outline-none focus:border-hairline focus:ring-[3px] focus:ring-ink/20 transition-shadow"
                        style={{ borderColor: isEditing ? "var(--c-ink)" : "var(--c-hairline)" }}
                        aria-label={field.label}
                      />
                    )}
                    <span className="text-[13px] text-neutral-400 w-[20px]">{unit}</span>
                  </div>
                </div>
              );
            })}
            <Link href="/dashboard/selling-rules" className={CROSS_LINK}>
              Open full selling rules + simulator <ArrowRight size={12} />
            </Link>
            <div className="mt-3 text-[13px] text-muted leading-relaxed">
              Every change is written to the ledger and enforced by the policy engine, not the browser.
            </div>
          </Section>

          {/* Payments — read-only rail status */}
          <Section
            title="Payments"
            hint="Read-only"
            description="Rail state straight from the backend."
          >
            {statusError ? (
              <PartialBanner message="Backend unreachable while fetching status." />
            ) : (
              <>
                <StatusIndicator label="Payment Rail" state={status?.payment_rail.state} detail={status?.payment_rail.detail} loading={statusLoading} />
                {status?.payment_rail.webhook_last_verified_at && (
                  <div className="mt-2 text-[12px] text-neutral-500">
                    Payment API configured · Webhook configured · Last webhook verified {new Date(status.payment_rail.webhook_last_verified_at).toLocaleString("en-IN", { hour12: false })}
                  </div>
                )}
                <Link href="/dashboard/payments" className={CROSS_LINK}>
                  Open payment records <ArrowRight size={12} />
                </Link>
              </>
            )}
          </Section>

          {/* AI — model configuration + agent states */}
          <Section
            title="AI"
            hint="Swappable provider"
            description="Model setup. Swapping providers never touches orders, policy, or the ledger."
          >
            {statusError ? (
              <PartialBanner message="Backend unreachable while fetching status." />
            ) : (
              <>
                <StatusIndicator label="Seller Agent" state={status?.seller_agent.state} detail={status?.seller_agent.detail} mode={status?.seller_agent.mode} loading={statusLoading} />
                <StatusIndicator label="External buyer agents" state={status?.buyer_agent.state} detail={status?.buyer_agent.detail} mode={status?.buyer_agent.mode} loading={statusLoading} />
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mt-3 pt-3 border-t border-black/[0.06]">
                  <div>
                    <div className="text-[13px] text-neutral-500 mb-1">Provider</div>
                    <div className="text-[14px] font-medium text-neutral-900">{providerLabel(status?.llm.provider)}</div>
                  </div>
                  <div>
                    <div className="text-[13px] text-neutral-500 mb-1">Model</div>
                    <div className="text-[14px] font-medium text-neutral-900">{modelLabel(status?.llm.model)}</div>
                  </div>
                  <div>
                    <div className="text-[13px] text-neutral-500 mb-1">Status</div>
                    <div className="flex items-center gap-2">
                      <span className={`size-1.5 rounded-full ${llmState === "connected" ? "bg-green-600" : llmState === "scripted" ? "bg-amber-500" : llmState === "error" ? "bg-red-500" : "bg-neutral-300"}`} />
                      <span className={`text-[13px] font-medium ${llmMeta.color}`}>{llmMeta.text}</span>
                    </div>
                    {status?.llm.reason && (
                      <div className="text-[13px] text-neutral-500 mt-1">Reason: {status.llm.reason}</div>
                    )}
                    {status?.llm.detail && (
                      <div className="text-[12px] text-neutral-400 mt-1">{status.llm.detail}</div>
                    )}
                  </div>
                </div>
                <div className="mt-3 text-[13px] text-muted leading-relaxed">
                  Switching providers never touches Commerce Core, policy, payments, ledger, or this console. Keys stay on the backend.
                </div>
              </>
            )}
          </Section>

          {/* Security — trust boundaries, read-only */}
          <Section
            title="Security"
            hint="Read-only"
            description="The boundaries money cannot cross without verification."
          >
            {statusError ? (
              <PartialBanner message="Backend unreachable while fetching status." />
            ) : (
              <>
                <StatusIndicator label="Agent Gateway" state={status?.agent_gateway.state} detail={status?.agent_gateway.detail} loading={statusLoading} />
                <StatusIndicator label="Policy Engine" state={status?.policy_engine.state} detail={status?.policy_engine.detail} loading={statusLoading} />
                <StatusIndicator label="Ledger" state={status?.ledger.state} detail={status?.ledger.detail} loading={statusLoading} />
                <div className="mt-3 text-[13px] text-neutral-500 leading-relaxed">
                  Transactional endpoints authenticate with agent keys plus HMAC signatures and replay protection. Rotate or revoke keys in Developers at any time.
                </div>
              </>
            )}
          </Section>

          {/* Developer — pointers to the Developers page */}
          <Section
            title="Developer"
            hint="Keys · discovery · endpoints"
            description="Agent API keys, webhooks, and transaction endpoints."
          >
            <div className="text-[14px] text-neutral-600 leading-relaxed mb-1">
              Agent API keys, webhook verification, discovery surfaces, and transaction endpoints live on the Developers page.
            </div>
            <Link href="/dashboard/developers" className={CROSS_LINK}>
              Open developers <ArrowRight size={12} />
            </Link>
          </Section>
        </>
      )}
    </div>
  );
}
