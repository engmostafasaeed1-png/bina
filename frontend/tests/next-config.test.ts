import { describe, expect, it } from "vitest";

import nextConfig from "@/next.config";

describe("next.config", () => {
  it("lets the /api proxy wait 10 minutes for slow answers (Next's default is 30 s)", () => {
    expect(nextConfig.experimental?.proxyTimeout).toBe(600_000);
  });

  it("proxies /api to the backend", async () => {
    const rewrites = await nextConfig.rewrites?.();
    expect(rewrites).toEqual([
      {
        source: "/api/:path*",
        destination: `${process.env.BINA_API_URL ?? "http://localhost:8000"}/:path*`,
      },
    ]);
  });

  it("redirects every moved address for good, specific rules first, with and without locale", async () => {
    const rules = (await nextConfig.redirects?.()) ?? [];
    expect(rules.every((r) => r.permanent === true)).toBe(true);
    const pairs = rules
      .filter((r) => r.source.startsWith("/:locale(en|ar)"))
      .map((r) => [r.source.replace("/:locale(en|ar)", ""), r.destination.replace("/:locale", "")]);
    expect(pairs).toEqual([
      ["/overview", "/portfolio"],
      ["/pmo/:id/links", "/projects/:id/imports?tab=links"],
      ["/pmo/:id", "/projects/:id/overview"],
      ["/pmo/:id/:path*", "/projects/:id/:path*"],
      ["/pmo", "/projects"],
      ["/projects/:id/letters", "/projects/:id/contract?tab=letters"],
      ["/projects/:id", "/projects/:id/overview"],
    ]);
    // the same rules, bare, for addresses without a locale
    expect(
      rules.filter((r) => !r.source.startsWith("/:locale")).map((r) => [r.source, r.destination]),
    ).toEqual(pairs);
  });

  it("builds a standalone server for the laptop image (frontend/Dockerfile)", () => {
    expect(nextConfig.output).toBe("standalone");
  });
});
