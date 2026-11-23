import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./i18n/request.ts");

const nextConfig: NextConfig = {
  // The browser calls the API same-origin; this proxies to the backend (no CORS needed).
  async rewrites() {
    const api = process.env.BINA_API_URL ?? "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${api}/:path*` }];
  },
};

export default withNextIntl(nextConfig);
