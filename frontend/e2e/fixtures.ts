import { existsSync, readFileSync } from "node:fs";

import { test as base } from "@playwright/test";

import { SESSION_FILE } from "./paths";

/** `test` whose pages start signed in: restores the OIDC user saved by auth.setup.ts. */
export const test = base.extend({
  context: async ({ context }, provide) => {
    if (existsSync(SESSION_FILE)) {
      const { origin, session } = JSON.parse(readFileSync(SESSION_FILE, "utf8")) as {
        origin: string;
        session: Record<string, string>;
      };
      await context.addInitScript(
        ([o, data]) => {
          if (window.location.origin !== o) return;
          for (const [k, v] of Object.entries(data as Record<string, string>)) {
            if (sessionStorage.getItem(k) === null) sessionStorage.setItem(k, v);
          }
        },
        [origin, session] as const,
      );
    }
    await provide(context);
  },
});

export { expect } from "@playwright/test";
