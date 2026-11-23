import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

/** A value from the repo-root .env (dev-only values), or undefined. Never logged. */
export function rootEnv(name: string): string | undefined {
  const envFile = path.resolve(__dirname, "../../.env");
  if (!existsSync(envFile)) return undefined;
  const line = readFileSync(envFile, "utf8")
    .split(/\r?\n/)
    .find((l) => l.startsWith(`${name}=`));
  return line?.slice(name.length + 1).trim();
}

/**
 * The e2e specs expect the scripted fake AI backend: they must never call the real API.
 * The backend Playwright starts gets BINA_AI_BACKEND=fake; a backend that is already running
 * (reused locally) reads the process environment and the repo-root .env, so both must say fake.
 */
export function assertFakeAiBackend(env: Record<string, string | undefined> = process.env): void {
  const sources = [
    ["the environment", env.BINA_AI_BACKEND],
    ["the repo-root .env", rootEnv("BINA_AI_BACKEND")],
  ] as const;
  for (const [where, value] of sources) {
    if (value !== undefined && value !== "fake") {
      throw new Error(
        `e2e needs the fake AI backend, but BINA_AI_BACKEND is "${value}" in ${where}. ` +
          "Set it to fake (and restart any running backend) before running pnpm e2e.",
      );
    }
  }
}
