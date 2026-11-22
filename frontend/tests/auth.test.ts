import type { User, UserManager } from "oidc-client-ts";
import { describe, expect, it, vi } from "vitest";

import { createAuth, getAuthConfig } from "@/lib/auth";

function fakeManager(user: Partial<User> | null) {
  return {
    getUser: vi.fn().mockResolvedValue(user),
    signinRedirect: vi.fn().mockResolvedValue(undefined),
    signinRedirectCallback: vi.fn().mockResolvedValue(user),
  } as unknown as UserManager & {
    signinRedirect: ReturnType<typeof vi.fn>;
  };
}

describe("auth config", () => {
  it("defaults to the local Keycloak realm with PKCE", () => {
    const cfg = getAuthConfig({});
    expect(cfg.authority).toBe("http://localhost:8080/realms/bina");
    expect(cfg.client_id).toBe("bina-web");
    expect(cfg.response_type).toBe("code");
    expect(cfg.redirect_uri).toBe("http://localhost:3000/en/auth/callback");
  });

  it("is configurable through NEXT_PUBLIC_* env vars", () => {
    const cfg = getAuthConfig({
      NEXT_PUBLIC_OIDC_AUTHORITY: "https://idp.example/realms/x",
      NEXT_PUBLIC_OIDC_CLIENT_ID: "web2",
      NEXT_PUBLIC_OIDC_REDIRECT_URI: "https://app.example/en/auth/callback",
    });
    expect(cfg.authority).toBe("https://idp.example/realms/x");
    expect(cfg.client_id).toBe("web2");
    expect(cfg.redirect_uri).toBe("https://app.example/en/auth/callback");
  });
});

describe("getAccessToken", () => {
  it("returns the access token of a valid session", async () => {
    const auth = createAuth(() => fakeManager({ access_token: "tok", expired: false }));
    await expect(auth.getAccessToken()).resolves.toBe("tok");
  });

  it("starts the sign-in redirect and rejects when there is no session", async () => {
    const manager = fakeManager(null);
    const auth = createAuth(() => manager);
    await expect(auth.getAccessToken()).rejects.toThrow(/not signed in/i);
    expect(manager.signinRedirect).toHaveBeenCalledTimes(1);
  });

  it("treats an expired session as signed out", async () => {
    const manager = fakeManager({ access_token: "old", expired: true });
    const auth = createAuth(() => manager);
    await expect(auth.getAccessToken()).rejects.toThrow();
    expect(manager.signinRedirect).toHaveBeenCalled();
  });
});
