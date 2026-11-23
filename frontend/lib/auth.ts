import {
  UserManager,
  WebStorageStateStore,
  type User,
  type UserManagerSettings,
} from "oidc-client-ts";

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

export function createAuth(makeManager: () => UserManager) {
  let manager: UserManager | undefined;
  const get = () => (manager ??= makeManager());
  let completion: Promise<User | undefined> | undefined;

  return {
    signIn: (state?: ReturnState) => get().signinRedirect({ state }),
    /** Completes the redirect callback exactly once, however often it is called (Strict Mode). */
    completeSignIn(): Promise<User | undefined> {
      return (completion ??= get().signinRedirectCallback());
    },
    async hasSession(): Promise<boolean> {
      const user = await get().getUser();
      return !!user && !user.expired && !!user.access_token;
    },
    /** Returns the current access token, or rejects when there is no valid session.
     * It never redirects: the caller decides how to restart sign-in (see lib/api.ts). */
    async getAccessToken(): Promise<string> {
      const user = await get().getUser();
      if (user && !user.expired && user.access_token) return user.access_token;
      throw new Error("Not signed in");
    },
  };
}

function defaultManager(): UserManager {
  return new UserManager({
    ...getAuthConfig(),
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
}

const auth = createAuth(defaultManager);

export const signIn = auth.signIn;
export const completeSignIn = auth.completeSignIn;
export const getAccessToken = auth.getAccessToken;
export const hasSession = auth.hasSession;
