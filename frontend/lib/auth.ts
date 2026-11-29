import {
  UserManager,
  WebStorageStateStore,
  type User,
  type UserManagerSettings,
} from "oidc-client-ts";

import { clearCache } from "@/lib/cache";

type Env = Record<string, string | undefined>;

/** OIDC settings for Keycloak (authorization code flow with PKCE, public client). */
export function getAuthConfig(env?: Env): UserManagerSettings {
  // Literal property reads so Next.js can inline NEXT_PUBLIC_* values into the client bundle.
  const e: Env = env ?? {
    NEXT_PUBLIC_OIDC_AUTHORITY: process.env.NEXT_PUBLIC_OIDC_AUTHORITY,
    NEXT_PUBLIC_OIDC_CLIENT_ID: process.env.NEXT_PUBLIC_OIDC_CLIENT_ID,
    NEXT_PUBLIC_OIDC_REDIRECT_URI: process.env.NEXT_PUBLIC_OIDC_REDIRECT_URI,
    NEXT_PUBLIC_OIDC_POST_LOGOUT_REDIRECT_URI:
      process.env.NEXT_PUBLIC_OIDC_POST_LOGOUT_REDIRECT_URI,
  };
  return {
    authority: e.NEXT_PUBLIC_OIDC_AUTHORITY ?? "http://localhost:8080/realms/bina",
    client_id: e.NEXT_PUBLIC_OIDC_CLIENT_ID ?? "bina-web",
    redirect_uri: e.NEXT_PUBLIC_OIDC_REDIRECT_URI ?? "http://localhost:3000/en/auth/callback",
    post_logout_redirect_uri:
      e.NEXT_PUBLIC_OIDC_POST_LOGOUT_REDIRECT_URI ?? "http://localhost:3000/en",
    response_type: "code", // oidc-client-ts adds the PKCE challenge for the code flow
    scope: "openid profile email",
  };
}

/** The sign-in settings a deployment serves at `/config.json` (the laptop kit: Caddy). */
export type RuntimeAuthConfig = { oidcIssuer: string; oidcClientId: string };

type LoadOptions = {
  fetchFn?: typeof fetch;
  /** The page's origin; redirects return here, so an address change needs no rebuild. */
  origin?: string;
  env?: Env;
};

function isRuntimeConfig(body: unknown): body is RuntimeAuthConfig {
  const b = body as Partial<RuntimeAuthConfig> | null;
  return (
    typeof b?.oidcIssuer === "string" &&
    b.oidcIssuer !== "" &&
    typeof b.oidcClientId === "string" &&
    b.oidcClientId !== ""
  );
}

/**
 * Sign-in settings read at runtime from `/config.json`. Only a 404 (no runtime config, as under
 * `next dev`) falls back to the build-time `NEXT_PUBLIC_*` values: a broken file or a server
 * error rejects, so sign-in never silently goes to the wrong identity provider.
 */
export async function loadAuthConfig(options: LoadOptions = {}): Promise<UserManagerSettings> {
  const fetchFn = options.fetchFn ?? fetch;
  const response = await fetchFn("/config.json", { cache: "no-store" });
  if (response.status === 404) return getAuthConfig(options.env);
  if (!response.ok) throw new Error(`/config.json could not be loaded (${response.status})`);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!isRuntimeConfig(body)) throw new Error("/config.json has no oidcIssuer or oidcClientId");
  const origin = options.origin ?? window.location.origin;
  return {
    authority: body.oidcIssuer,
    client_id: body.oidcClientId,
    redirect_uri: `${origin}/en/auth/callback`,
    post_logout_redirect_uri: `${origin}/en`,
    response_type: "code",
    scope: "openid profile email",
  };
}

/** Where to send the user after sign-in. Travels in the OIDC `state`. */
export type ReturnState = { locale: string; returnTo: string };

const LOCALES = ["en", "ar"];

/** Locale-preserving return target; ignores anything that is not a same-site path. */
export function resolveReturnPath(state: unknown, fallbackLocale = "en"): string {
  const s = (state ?? {}) as Partial<ReturnState>;
  const locale =
    typeof s.locale === "string" && LOCALES.includes(s.locale) ? s.locale : fallbackLocale;
  const to = s.returnTo;
  const safe =
    typeof to === "string" && to.startsWith("/") && !to.startsWith("//") ? to : "/documents";
  return `/${locale}${safe === "/" ? "" : safe}`;
}

/** What the shell shows of the signed-in user. */
export type Profile = { name: string | null; email: string | null };

/**
 * `makeManager` runs once (it may load `/config.json`); a failed attempt is retried next call.
 * `onUserChange` is called when the signed-in user is not the one seen before (another account,
 * or none): the place to forget what the earlier user was shown.
 */
export function createAuth(
  makeManager: () => UserManager | Promise<UserManager>,
  onUserChange?: () => void,
) {
  let manager: Promise<UserManager> | undefined;
  const get = (): Promise<UserManager> =>
    (manager ??= Promise.resolve()
      .then(makeManager)
      .catch((error: unknown) => {
        manager = undefined;
        throw error;
      }));
  let completion: Promise<User | undefined> | undefined;
  let seen: string | null | undefined; // undefined: no user looked at yet
  const current = async (): Promise<User | null> => {
    const user = await (await get()).getUser();
    const valid = !!user && !user.expired && !!user.access_token;
    const id = valid ? (user.profile?.sub ?? null) : null;
    if (seen !== undefined && seen !== id) onUserChange?.();
    seen = id;
    return user;
  };

  return {
    signIn: async (state?: ReturnState) => (await get()).signinRedirect({ state }),
    /** Completes the redirect callback exactly once, however often it is called (Strict Mode). */
    completeSignIn(): Promise<User | undefined> {
      return (completion ??= get().then((m) => m.signinRedirectCallback()));
    },
    async hasSession(): Promise<boolean> {
      const user = await current();
      return !!user && !user.expired && !!user.access_token;
    },
    /** The signed-in user's name and email from the ID token, or null without a session. */
    async getProfile(): Promise<Profile | null> {
      const user = await current();
      if (!user || user.expired || !user.access_token) return null;
      const p = user.profile ?? {};
      const name = p.name || p.preferred_username || null;
      return { name: name ?? null, email: p.email || null };
    },
    /**
     * Ends the session here and at Keycloak, then comes back to `/{locale}`, where the guard
     * starts a fresh sign-in. The local user is removed first, so even if the redirect fails
     * this tab no longer holds the old account; what it was shown is forgotten too.
     */
    async signOut(locale = "en"): Promise<void> {
      const m = await get();
      const user = await m.getUser();
      await m.removeUser();
      if (seen !== null) onUserChange?.();
      seen = null;
      const back = new URL(m.settings.post_logout_redirect_uri ?? `${window.location.origin}/en`);
      back.pathname = `/${LOCALES.includes(locale) ? locale : "en"}`;
      await m.signoutRedirect({
        id_token_hint: user?.id_token,
        post_logout_redirect_uri: back.toString(),
      });
    },
    /** Returns the current access token, or rejects when there is no valid session.
     * It never redirects: the caller decides how to restart sign-in (see lib/api.ts). */
    async getAccessToken(): Promise<string> {
      const user = await current();
      if (user && !user.expired && user.access_token) return user.access_token;
      throw new Error("Not signed in");
    },
  };
}

async function defaultManager(): Promise<UserManager> {
  return new UserManager({
    ...(await loadAuthConfig()),
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
}

const auth = createAuth(defaultManager, clearCache);

export const signIn = auth.signIn;
export const completeSignIn = auth.completeSignIn;
export const getAccessToken = auth.getAccessToken;
export const hasSession = auth.hasSession;
export const getProfile = auth.getProfile;
export const signOut = auth.signOut;
