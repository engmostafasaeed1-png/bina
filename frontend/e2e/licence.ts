import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync } from "node:fs";
import path from "node:path";

import type { Locator, Page } from "@playwright/test";

// Issues dev-signed licence files for the e2e specs with the vendor tool (backend/tools/licence).
// The backend runs from source in e2e, which is the dev build, so it trusts the committed dev key.

export const TENANT_A = "11111111-1111-1111-1111-111111111111"; // ali, pat, vic
export const TENANT_B = "22222222-2222-2222-2222-222222222222"; // sara

const REPO = path.resolve(__dirname, "../..");
const AUTH_DIR = path.join(__dirname, ".auth");
const DEV_PRIVATE_KEY = "tests/fixtures/licence-dev-keys/dev-private.pem"; // relative to backend/
const DEV_KEY_ID = "dev-1";
const DOCKER_IMAGE = "ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim";

export type LicenceOptions = {
  tenant?: string;
  /** Pooled seats (default 5). */
  seats?: number;
  /** Whole days from today (UTC) for `starts_on` (default -1: already running). */
  startsInDays?: number;
  /** Whole days from today (UTC) for `ends_on` (default 365). */
  endsInDays?: number;
  graceDays?: number;
  /** ISO timestamp with a timezone; default now, so a later call is always newer. */
  issuedAt?: string;
  /** The tool's `--modules` (default every module the e2e specs use). */
  modules?: string;
};

const DEFAULT_MODULES = "notices_claims,pmo,tender_analysis,offplan_escrow,price_escalation";

function dayOffset(days: number): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/**
 * The tool's `issue` command: on the host with `uv run`, or, when the host cannot run the
 * backend's compiled wheels (Windows with Smart App Control), in a Linux container with
 * E2E_LICENCE_TOOL=docker. CI uses the host.
 */
function runTool(args: string[], outPath: string): void {
  const stdio: ("ignore" | "pipe")[] = ["ignore", "ignore", "pipe"];
  if (process.env.E2E_LICENCE_TOOL === "docker") {
    const local = process.env.LOCALAPPDATA;
    const env = local
      ? {
          ...process.env,
          PATH: `${path.join(local, "Programs/DockerDesktop/resources/bin")}${path.delimiter}${process.env.PATH ?? ""}`,
        }
      : process.env;
    const outInContainer = `/repo/${path.relative(REPO, outPath).split(path.sep).join("/")}`;
    execFileSync(
      "docker",
      [
        "run",
        "--rm",
        "-e",
        "UV_PROJECT_ENVIRONMENT=/tmp/venv",
        "-e",
        "UV_LINK_MODE=copy",
        "-e",
        "UV_CACHE_DIR=/uvcache",
        "-v",
        "bina-uv-cache:/uvcache",
        "-v",
        `${REPO}:/repo`,
        "-w",
        "/repo/backend",
        DOCKER_IMAGE,
        "sh",
        "-c",
        'uv sync --locked -q && exec uv run --no-sync python -m "$@"',
        "sh",
        "tools.licence",
        ...args,
        "--out",
        outInContainer,
      ],
      { env, stdio },
    );
    return;
  }
  execFileSync("uv", ["run", "python", "-m", "tools.licence", ...args, "--out", outPath], {
    cwd: path.join(REPO, "backend"),
    stdio,
  });
}

/**
 * Issues a pooled licence signed with the committed dev key, writes it under e2e/.auth/ and
 * returns its path. Defaults: tenant A, `notices_claims` and `pmo`, 5 seats, running now for a
 * year.
 */
export function issueDevLicence(opts: LicenceOptions = {}): string {
  mkdirSync(AUTH_DIR, { recursive: true });
  const file = path.join(AUTH_DIR, `${randomUUID()}.bina-licence`);
  const args = [
    "issue",
    "--private-key",
    DEV_PRIVATE_KEY,
    "--key-id",
    DEV_KEY_ID,
    "--tenant",
    opts.tenant ?? TENANT_A,
    "--customer",
    "E2E Contracting",
    "--edition",
    "saas",
    "--mode",
    "pooled",
    "--modules",
    opts.modules ?? DEFAULT_MODULES,
    "--seats",
    String(opts.seats ?? 5),
    "--starts",
    dayOffset(opts.startsInDays ?? -1),
    "--ends",
    dayOffset(opts.endsInDays ?? 365),
    "--grace-days",
    String(opts.graceDays ?? 30),
    "--licence-id",
    randomUUID(),
  ];
  if (opts.issuedAt) args.push("--issued-at", opts.issuedAt);
  try {
    runTool(args, file);
  } catch (err) {
    const stderr = (err as { stderr?: Buffer }).stderr?.toString().trim();
    throw new Error(`The licence tool failed: ${stderr || "see the error above"}`);
  }
  return file;
}

// --- The Licence & seats screen ----------------------------------------------------------

/** Chooses a licence file on the open Licence & seats screen (the file input is hidden). */
export async function chooseLicenceFile(page: Page, file: string): Promise<void> {
  await page.getByTestId("licence-file").setInputFiles(file);
}

/** The seat switch of the person whose name starts with `name`, on the Licence & seats screen. */
export function seatSwitch(page: Page, name: string): Locator {
  return page.getByRole("switch", { name: new RegExp(`^Seat for ${name}`) });
}
