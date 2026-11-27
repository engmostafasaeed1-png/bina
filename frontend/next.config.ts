import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./i18n/request.ts");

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
};

export default withNextIntl(nextConfig);
