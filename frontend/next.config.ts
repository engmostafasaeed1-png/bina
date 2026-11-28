import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./i18n/request.ts");

// The pages moved in Plan 07: every project tool lives under /projects/[id]/<tool>. The old
// addresses redirect for good. Each rule is given with the locale prefix (it stays in the
// address) and without (the middleware adds the locale afterwards). Order matters: the first
// match wins, so the specific rules come before the catch-all.
const MOVED: readonly [from: string, to: string][] = [
  ["/overview", "/portfolio"],
  ["/pmo/:id/links", "/projects/:id/imports?tab=links"],
  ["/pmo/:id", "/projects/:id/overview"],
  ["/pmo/:id/:path*", "/projects/:id/:path*"],
  ["/pmo", "/projects"],
  ["/projects/:id/letters", "/projects/:id/contract?tab=letters"],
  // one segment only: /projects/:id/<tool> is not caught
  ["/projects/:id", "/projects/:id/overview"],
];

const redirectsFor = (from: string, to: string) => [
  { source: `/:locale(en|ar)${from}`, destination: `/:locale${to}`, permanent: true },
  { source: from, destination: to, permanent: true },
];

const nextConfig: NextConfig = {
  // A self-contained server (node server.js) for the laptop image, see frontend/Dockerfile.
  output: "standalone",
  experimental: {
    // How long the /api proxy waits for the backend (Next's default is 30 s). The backend sends
    // nothing until the model has finished, and a cited answer over a long contract can take
    // minutes. Any proxy or ingress in front of the backend needs the same (or longer) timeout.
    proxyTimeout: 10 * 60 * 1000,
  },
  // The browser calls the API same-origin; this proxies to the backend (no CORS needed).
  async rewrites() {
    const api = process.env.BINA_API_URL ?? "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${api}/:path*` }];
  },
  async redirects() {
    return MOVED.flatMap(([from, to]) => redirectsFor(from, to));
  },
};

export default withNextIntl(nextConfig);
