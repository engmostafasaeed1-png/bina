import type { UserManager, UserManagerSettings } from "oidc-client-ts";
import { describe, expect, it, vi } from "vitest";

import { createAuth, loadAuthConfig } from "@/lib/auth";

const ORIGIN = "https://manara.local";
const RUNTIME = {
  oidcIssuer: "https://manara.local/auth/realms/manara",
  oidcClientId: "bina-web",
};

function fetchReturning(status: number, body?: unknown) {
  return vi.fn().mockResolvedValue(
    new Response(body === undefined ? "Not found" : JSON.stringify(body), {
      status,
      headers: { "Content-Type": body === undefined ? "text/plain" : "application/json" },
    }),
  );
}

describe("runtime sign-in config (/config.json)", () => {
  it("auth uses config.json when present", async () => {
    const fetchFn = fetchReturning(200, RUNTIME);
    const cfg = await loadAuthConfig({ fetchFn, origin: ORIGIN, env: {} });

    expect(fetchFn).toHaveBeenCalledWith("/config.json", { cache: "no-store" });
    expect(cfg.authority).toBe(RUNTIME.oidcIssuer);
    expect(cfg.client_id).toBe("bina-web");
    // Redirects follow the address the page was opened at, not a build-time value.
    expect(cfg.redirect_uri).toBe("https://manara.local/en/auth/callback");
    expect(cfg.post_logout_redirect_uri).toBe("https://manara.local/en");
    expect(cfg.response_type).toBe("code");
    expect(cfg.scope).toBe("openid profile email");
  });

  it("falls back to env", async () => {
    const env = {
      NEXT_PUBLIC_OIDC_AUTHORITY: "http://localhost:8080/realms/bina",
      NEXT_PUBLIC_OIDC_CLIENT_ID: "bina-web",
      NEXT_PUBLIC_OIDC_REDIRECT_URI: "http://localhost:3000/en/auth/callback",
    };
    const cfg = await loadAuthConfig({ fetchFn: fetchReturning(404), origin: ORIGIN, env });

    expect(cfg.authority).toBe("http://localhost:8080/realms/bina");
    expect(cfg.redirect_uri).toBe("http://localhost:3000/en/auth/callback");
  });

  it("does not fall back when config.json is broken or the server fails", async () => {
    await expect(
      loadAuthConfig({ fetchFn: fetchReturning(200, { oidcIssuer: "" }), origin: ORIGIN, env: {} }),
    ).rejects.toThrow(/config\.json/);
    await expect(
      loadAuthConfig({ fetchFn: fetchReturning(502), origin: ORIGIN, env: {} }),
    ).rejects.toThrow(/config\.json/);
  });

  it("config.json drives auth: fetched once, then sign-in uses it", async () => {
    const fetchFn = fetchReturning(200, RUNTIME);
    const made: UserManagerSettings[] = [];
    const signinRedirect = vi.fn().mockResolvedValue(undefined);
    const auth = createAuth(async () => {
      const settings = await loadAuthConfig({ fetchFn, origin: ORIGIN, env: {} });
      made.push(settings);
      return {
        getUser: vi.fn().mockResolvedValue(null),
        signinRedirect,
      } as unknown as UserManager;
    });

    await expect(auth.hasSession()).resolves.toBe(false);
    await auth.signIn({ locale: "ar", returnTo: "/overview" });

    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(made).toHaveLength(1);
    expect(made[0].authority).toBe(RUNTIME.oidcIssuer);
    expect(signinRedirect).toHaveBeenCalledWith({
      state: { locale: "ar", returnTo: "/overview" },
    });
  });

  it("retries the config after a failed load", async () => {
    const fetchFn = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("network down"))
      .mockResolvedValue(new Response(JSON.stringify(RUNTIME), { status: 200 }));
    const auth = createAuth(async () => {
      await loadAuthConfig({ fetchFn, origin: ORIGIN, env: {} });
      return { getUser: vi.fn().mockResolvedValue(null) } as unknown as UserManager;
    });

    await expect(auth.hasSession()).rejects.toThrow();
    await expect(auth.hasSession()).resolves.toBe(false);
    expect(fetchFn).toHaveBeenCalledTimes(2);
  });
});
