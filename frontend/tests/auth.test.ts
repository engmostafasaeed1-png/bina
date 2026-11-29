import type { User, UserManager } from "oidc-client-ts";
import { describe, expect, it, vi } from "vitest";

import { createAuth, getAuthConfig, resolveReturnPath } from "@/lib/auth";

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

  it("rejects without redirecting when there is no session", async () => {
    const manager = fakeManager(null);
    const auth = createAuth(() => manager);
    await expect(auth.getAccessToken()).rejects.toThrow(/not signed in/i);
    expect(manager.signinRedirect).not.toHaveBeenCalled();
  });

  it("treats an expired session as signed out", async () => {
    const manager = fakeManager({ access_token: "old", expired: true });
    const auth = createAuth(() => manager);
    await expect(auth.getAccessToken()).rejects.toThrow();
    expect(manager.signinRedirect).not.toHaveBeenCalled();
  });
});

describe("sign-in completion", () => {
  it("completes the callback only once even when called twice (Strict Mode)", async () => {
    const manager = fakeManager({ access_token: "t", expired: false });
    const auth = createAuth(() => manager);
    const [a, b] = await Promise.all([auth.completeSignIn(), auth.completeSignIn()]);
    expect(a).toBe(b);
    expect(
      (manager as unknown as { signinRedirectCallback: ReturnType<typeof vi.fn> })
        .signinRedirectCallback,
    ).toHaveBeenCalledTimes(1);
  });

  it("starts sign-in carrying locale and return path in state", async () => {
    const manager = fakeManager(null);
    await createAuth(() => manager).signIn({ locale: "ar", returnTo: "/documents" });
    expect(manager.signinRedirect).toHaveBeenCalledWith({
      state: { locale: "ar", returnTo: "/documents" },
    });
  });
});

describe("resolveReturnPath", () => {
  it("returns to the page the user started from, in their locale", () => {
    expect(resolveReturnPath({ locale: "ar", returnTo: "/tenders" })).toBe("/ar/tenders");
  });
  it("defaults to the documents page", () => {
    expect(resolveReturnPath(undefined, "ar")).toBe("/ar/documents");
  });
  it("rejects off-site and unknown-locale values", () => {
    expect(resolveReturnPath({ locale: "xx", returnTo: "//evil.test" })).toBe("/en/documents");
    expect(resolveReturnPath({ locale: "ar", returnTo: "https://evil.test" })).toBe(
      "/ar/documents",
    );
  });
});

describe("sign-in completion", () => {
  it("completes the callback only once even when called twice (Strict Mode)", async () => {
    const manager = fakeManager({ access_token: "t", expired: false });
    const auth = createAuth(() => manager);
    const [a, b] = await Promise.all([auth.completeSignIn(), auth.completeSignIn()]);
    expect(a).toBe(b);
    expect(
      (manager as unknown as { signinRedirectCallback: ReturnType<typeof vi.fn> })
        .signinRedirectCallback,
    ).toHaveBeenCalledTimes(1);
  });

  it("starts sign-in carrying locale and return path in state", async () => {
    const manager = fakeManager(null);
    await createAuth(() => manager).signIn({ locale: "ar", returnTo: "/documents" });
    expect(manager.signinRedirect).toHaveBeenCalledWith({
      state: { locale: "ar", returnTo: "/documents" },
    });
  });
});

describe("resolveReturnPath", () => {
  it("returns to the page the user started from, in their locale", () => {
    expect(resolveReturnPath({ locale: "ar", returnTo: "/tenders" })).toBe("/ar/tenders");
  });
  it("defaults to the documents page", () => {
    expect(resolveReturnPath(undefined, "ar")).toBe("/ar/documents");
  });
  it("rejects off-site and unknown-locale values", () => {
    expect(resolveReturnPath({ locale: "xx", returnTo: "//evil.test" })).toBe("/en/documents");
    expect(resolveReturnPath({ locale: "ar", returnTo: "https://evil.test" })).toBe(
      "/ar/documents",
    );
  });
});

describe("getProfile", () => {
  it("returns the signed-in name and email", async () => {
    const auth = createAuth(() =>
      fakeManager({
        access_token: "t",
        expired: false,
        profile: { name: "Ali Hassan", email: "ali@example.test" } as User["profile"],
      }),
    );
    await expect(auth.getProfile()).resolves.toEqual({
      name: "Ali Hassan",
      email: "ali@example.test",
    });
  });

  it("falls back to the user name, and is null without a session", async () => {
    const auth = createAuth(() =>
      fakeManager({
        access_token: "t",
        expired: false,
        profile: { preferred_username: "ali" } as User["profile"],
      }),
    );
    await expect(auth.getProfile()).resolves.toEqual({ name: "ali", email: null });
    await expect(createAuth(() => fakeManager(null)).getProfile()).resolves.toBeNull();
  });
});

describe("signOut", () => {
  function signOutManager(user: Partial<User> | null) {
    return {
      getUser: vi.fn().mockResolvedValue(user),
      removeUser: vi.fn().mockResolvedValue(undefined),
      signoutRedirect: vi.fn().mockResolvedValue(undefined),
      settings: { post_logout_redirect_uri: "http://localhost:3000/en" },
    } as unknown as UserManager & {
      removeUser: ReturnType<typeof vi.fn>;
      signoutRedirect: ReturnType<typeof vi.fn>;
    };
  }

  it("forgets the user here, then signs out at Keycloak with the ID token", async () => {
    const manager = signOutManager({ access_token: "t", id_token: "idt", expired: false });
    const changed = vi.fn();
    const auth = createAuth(() => manager, changed);
    await auth.signOut("en");
    expect(manager.removeUser).toHaveBeenCalledTimes(1);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(manager.signoutRedirect).toHaveBeenCalledWith({
      id_token_hint: "idt",
      post_logout_redirect_uri: "http://localhost:3000/en",
    });
    expect(manager.removeUser.mock.invocationCallOrder[0]).toBeLessThan(
      manager.signoutRedirect.mock.invocationCallOrder[0],
    );
  });

  it("comes back in the user's language, and only to a known one", async () => {
    const manager = signOutManager({ access_token: "t", id_token: "idt", expired: false });
    const auth = createAuth(() => manager);
    await auth.signOut("ar");
    expect(manager.signoutRedirect.mock.calls[0][0].post_logout_redirect_uri).toBe(
      "http://localhost:3000/ar",
    );
    await auth.signOut("../evil");
    expect(manager.signoutRedirect.mock.calls[1][0].post_logout_redirect_uri).toBe(
      "http://localhost:3000/en",
    );
  });

  it("signs out even when no user is stored", async () => {
    const manager = signOutManager(null);
    await createAuth(() => manager).signOut();
    expect(manager.signoutRedirect).toHaveBeenCalledWith({
      id_token_hint: undefined,
      post_logout_redirect_uri: "http://localhost:3000/en",
    });
  });
});
