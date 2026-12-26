"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { ApiError, getOnboardingProgress, getStore, isDemoMode } from "@/lib/api";

// Dashboard entry guard: the middleware owns the login wall (it redirects
// anon visitors without a demo flag to /sign-in). This guard only handles
// the backend-driven onboarding redirect plus expired/revoked sessions —
// a merchant without a store goes to onboarding, a 401 goes to sign-in.
export function DashboardGuard() {
  const router = useRouter();

  useEffect(() => {
    let cancelled = false;

    async function check() {
      // Never guard the onboarding route itself (it runs inside this layout).
      if (typeof window !== "undefined" && window.location.pathname.startsWith("/dashboard/onboarding")) {
        return;
      }
      // Verified user: check real merchant authorization. A user without a
      // store goes to onboarding instead of seeing any demo data.
      try {
        await getStore();
        if (cancelled || isDemoMode()) return;
        // Merchant exists but the wizard was never finished → resume at the
        // first incomplete step (UPDATE.md §2/§5) instead of landing on the
        // dashboard. The backend returns the default first-step pointer when
        // no progress row exists, so never-started wizards resume too. A
        // failed progress read is ignored: pages surface backend errors
        // themselves, and redirecting on a flaky read could loop.
        try {
          const progress = await getOnboardingProgress();
          if (!cancelled && !progress.completed_steps.includes("review")) {
            router.replace("/dashboard/onboarding");
          }
        } catch {
          // Progress unknown → stay put; the dashboard renders its own errors.
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.isOnboardingRequired) {
          router.replace("/dashboard/onboarding");
        } else if (err instanceof ApiError && err.status === 401) {
          // Expired/revoked token: central redirect instead of leaving
          // each page to surface its own banner. Other 403s (owner-only
          // actions, stale roles) surface in place — sending them to
          // sign-in would loop: sign in → 403 → sign in.
          const next = window.location.pathname;
          router.replace(`/sign-in?next=${encodeURIComponent(next)}`);
        }
        // Other errors (network/5xx) are surfaced by the pages themselves.
      }
    }

    check();
    return () => {
      cancelled = true;
    };
  }, [router]);

  return null;
}
