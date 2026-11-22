import { UserManager, WebStorageStateStore, type UserManagerSettings } from "oidc-client-ts";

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

export function createAuth(makeManager: () => UserManager) {
  let manager: UserManager | undefined;
  const get = () => (manager ??= makeManager());

  return {
    signIn: () => get().signinRedirect(),
    completeSignIn: () => get().signinRedirectCallback(),
    /** Returns the current access token, or starts sign-in and rejects when there is none. */
    async getAccessToken(): Promise<string> {
      const user = await get().getUser();
      if (user && !user.expired && user.access_token) return user.access_token;
      await get().signinRedirect();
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
