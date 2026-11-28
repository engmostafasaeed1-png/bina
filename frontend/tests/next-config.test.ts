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

  it("builds a standalone server for the laptop image (frontend/Dockerfile)", () => {
    expect(nextConfig.output).toBe("standalone");
  });
});
