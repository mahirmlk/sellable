/**
 * Restrictive policy for merchant dashboard HTML. Proxy generates a fresh
 * cryptographic nonce for every request and passes this policy to Next.js
 * before rendering so framework-generated scripts receive the same nonce.
 */
export function createDashboardCsp(
  nonce: string,
  isDevelopment = false,
  apiOrigin = "https://api.sellable.shop"
): string {
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(nonce)) {
    throw new Error("CSP nonce must be base64 encoded");
  }

  const apiUrl = new URL(apiOrigin);
  const loopback = new Set(["localhost", "127.0.0.1", "[::1]"]);
  if (
    apiUrl.username ||
    apiUrl.password ||
    (apiUrl.protocol !== "https:" && !(isDevelopment && apiUrl.protocol === "http:" && loopback.has(apiUrl.hostname)))
  ) {
    throw new Error("Dashboard API origin must use HTTPS (except local development)");
  }

  const scriptSources = [
    "'self'",
    `'nonce-${nonce}'`,
    ...(isDevelopment ? ["'unsafe-eval'"] : []),
    "https://*.razorpay.com",
    "https://*.rzp.io",
  ];

  return [
    "default-src 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "form-action 'self'",
    `script-src ${scriptSources.join(" ")}`,
    // Existing UI components use style attributes; scripts are nonce-only.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self' ${apiUrl.origin} https://*.supabase.co https://*.razorpay.com https://*.rzp.io${isDevelopment ? " http://localhost:8000 http://127.0.0.1:8000" : ""}`,
    "frame-src 'self' https://*.razorpay.com https://*.rzp.io",
    "frame-ancestors 'none'",
  ].join("; ");
}
