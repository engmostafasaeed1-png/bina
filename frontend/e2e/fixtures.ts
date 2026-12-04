import { randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import {
  test as base,
  expect,
  type Browser,
  type BrowserContext,
  type Page,
} from "@playwright/test";

import { rootEnv } from "./env";
import { SESSION_FILE } from "./paths";

/**
 * Every screen's guide ("How this screen helps you") starts folded, so the specs see the screens
 * as a returning user does; a spec that tests the guide sets its own value first.
 */
export async function foldGuides(context: BrowserContext): Promise<void> {
  await context.addInitScript(() => {
    try {
      if (localStorage.getItem("manara.guides.folded") === null) {
        localStorage.setItem("manara.guides.folded", "all");
      }
    } catch {
      // storage blocked: the guides show, as for a first visit
    }
  });
}

/** `test` whose pages start signed in: restores the OIDC user saved by auth.setup.ts. */
export const test = base.extend({
  context: async ({ context }, provide) => {
    await foldGuides(context);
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

// --- Test users --------------------------------------------------------------------------

/** The realm's tenant-A test users (keycloak/realm-bina.json) and their .env password keys. */
export const USERS = {
  ali: { email: "ali@tenant-a.test", password: "ALI_PASSWORD" }, // contracts_manager + admin
  pat: { email: "pat@tenant-a.test", password: "PAT_PASSWORD" }, // project_user
  vic: { email: "vic@tenant-a.test", password: "VIC_PASSWORD" }, // viewer
} as const;
export type UserKey = keyof typeof USERS;

/** A user's dev-only password from the repo-root .env (or E2E_<KEY>). Never logged. */
function passwordOf(who: UserKey): string {
  const key = USERS[who].password;
  const password = process.env[`E2E_${key}`] || rootEnv(key);
  if (password) return password;
  throw new Error(`Set ${key} in the repo-root .env to sign in as ${USERS[who].email}`);
}

/**
 * A new browser context signed in as `who` through Keycloak (no saved session), on `landing`.
 * Each user has their own context, so their sessionStorage tokens never mix.
 */
export async function signInAs(browser: Browser, who: UserKey, landing = "/en/notices") {
  // An empty storage state: no Keycloak SSO cookie from auth.setup.ts signs in someone else.
  const context = await browser.newContext({
    baseURL: "http://localhost:3000",
    storageState: { cookies: [], origins: [] },
  });
  await foldGuides(context);
  const page = await context.newPage();
  await page.goto(landing); // the portal guard redirects to Keycloak
  await page.waitForURL(/\/realms\/bina\//);
  await page.locator("#username").fill(USERS[who].email);
  await page.locator("#password").fill(passwordOf(who));
  await page.locator("#kc-login").click();
  await page.waitForURL(
    (url) => url.origin === "http://localhost:3000" && url.pathname === landing,
  );
  return { context, page };
}

// --- The API, called as the page's signed-in user -------------------------------------------

/** The page's current access token (the portal keeps its OIDC user in sessionStorage). */
async function accessToken(page: Page): Promise<string> {
  const token = await page.evaluate(() => {
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i);
      if (key?.startsWith("oidc.user:")) {
        return (JSON.parse(sessionStorage.getItem(key) ?? "{}") as { access_token?: string })
          .access_token;
      }
    }
    return undefined;
  });
  if (!token) throw new Error("The page has no signed-in user");
  return token;
}

export type PdfFile = { name: string; mimeType: string; buffer: Buffer };

export type Api = {
  get<T>(url: string): Promise<T>;
  post<T>(url: string, body?: unknown): Promise<T>;
  put<T>(url: string, body: unknown): Promise<T>;
  upload<T>(url: string, fields: Record<string, string | PdfFile>): Promise<T>;
};

/** The backend API (through the portal's /api proxy) with the page user's token. */
export function apiAs(page: Page): Api {
  async function call<T>(
    method: "GET" | "POST" | "PUT",
    url: string,
    options: { data?: unknown; multipart?: Record<string, string | PdfFile> } = {},
  ): Promise<T> {
    const response = await page.request.fetch(`/api${url}`, {
      method,
      headers: { Authorization: `Bearer ${await accessToken(page)}` },
      ...options,
    });
    if (!response.ok()) {
      throw new Error(`${method} ${url} failed: ${response.status()} ${await response.text()}`);
    }
    return (await response.json()) as T;
  }
  return {
    get: (url) => call("GET", url),
    post: (url, body) => call("POST", url, body === undefined ? {} : { data: body }),
    put: (url, body) => call("PUT", url, { data: body }),
    upload: (url, fields) => call("POST", url, { multipart: fields }),
  };
}

// --- The synthetic notices set ------------------------------------------------------------

/** Built by `notices_harness.py pdfs` (git ignored); see e2e/notices_harness.py. */
export const NOTICES_DIR = path.resolve(__dirname, ".notices");

/** What the scripted reading returns (written by the harness alongside the PDFs). */
export type NoticesScript = {
  letter_title: string;
  what: string;
  event_date: string;
  trigger_20_2_1: string;
  /** The developer's set: the Contractor's Notice of Claim (SBC-0231) and its two events. */
  employer: {
    letter_title: string;
    their_what: string;
    our_what: string;
    /** From the awareness date the letter states to the letter's date (14 + 9 days). */
    aware_before_letter_days: number;
  };
};

export function noticesScript(): NoticesScript {
  const file = path.join(NOTICES_DIR, "script.json");
  if (!existsSync(file)) {
    throw new Error(
      `${file} is missing: from backend/, run ` +
        "`uv run python ../frontend/e2e/notices_harness.py pdfs` (CI and backend-in-docker.sh do)",
    );
  }
  return JSON.parse(readFileSync(file, "utf8")) as NoticesScript;
}

/** A PDF with a trailing comment, so every run uploads new bytes (no duplicate 409). */
export function uniquePdf(file: string, name: string): PdfFile {
  const original = readFileSync(path.isAbsolute(file) ? file : path.join(NOTICES_DIR, file));
  const buffer = Buffer.concat([original, Buffer.from(`\n%% e2e ${randomUUID()}\n`)]);
  return { name: `${name}.pdf`, mimeType: "application/pdf", buffer };
}

type Duty = {
  id: string;
  clause_ref: string;
  status: "proposed" | "confirmed" | "rejected";
  period_value: number | null;
  period_unit: "calendar_days" | "working_days" | "months" | null;
  month_calendar: "hijri" | "gregorian" | null;
};
type RegisterView = { register: { status: string } | null; duties: Duty[] };

export type SeededContract = { projectId: string; contractId: string; title: string };

/** The contract PDFs `notices_harness.py pdfs` writes: the contractor's, or the developer's. */
const CONTRACT_FILES = {
  contractor: { pc: "pc.pdf", gc: "gc.pdf" },
  employer: { pc: "pc_employer.pdf", gc: "gc_employer.pdf" },
} as const;

/**
 * As `api`'s user (a contracts manager): a new project and its main contract (FIDIC 2017 Red,
 * English, Saudi law) with the synthetic Particular and General Conditions attached: the
 * contractor's set, or with `set: "employer"` the developer's. The project is always created as
 * the contractor's (`contract_role: "contractor"`); a spec that needs the developer's side
 * switches the role itself.
 */
export async function seedNoticesContract(
  api: Api,
  set: keyof typeof CONTRACT_FILES = "contractor",
): Promise<SeededContract> {
  const files = CONTRACT_FILES[set];
  const tag = randomUUID().slice(0, 8);
  const project = await api.post<{ id: string }>("/projects", {
    name: `Riyadh Clinic Extension ${tag}`,
    code: `E2E-${tag}`,
    // New projects default to the developer's side; these specs read as the contractor.
    contract_role: "contractor",
  });
  const title = `Riyadh Clinic main contract ${tag}`;
  const contract = await api.post<{ id: string }>(`/projects/${project.id}/contracts`, {
    title,
    form: "fidic_2017_red",
    governing_language: "en",
    governing_law: "SA",
  });
  const documents = [
    [files.pc, `Particular Conditions ${tag}`, "particular_conditions"],
    [files.gc, `General Conditions ${tag}`, "general_conditions"],
  ] as const;
  for (const [file, docTitle, role] of documents) {
    const doc = await api.upload<{ id: string }>("/documents", {
      file: uniquePdf(file, docTitle),
      title: docTitle,
      kind: "contract",
    });
    await api.put(`/contracts/${contract.id}/documents/${doc.id}`, { role });
  }
  return { projectId: project.id, contractId: contract.id, title };
}

/** The contract's register once read (polls while the worker reads it). */
export async function readRegister(api: Api, contractId: string): Promise<RegisterView> {
  let view: RegisterView | undefined;
  await expect
    .poll(
      async () => {
        view = await api.get<RegisterView>(`/contracts/${contractId}/register`);
        return view.register?.status;
      },
      { timeout: 90_000, intervals: [1_000, 2_000] },
    )
    .toBe("ready");
  return view!;
}

/**
 * Confirms, as `api`'s user, every proposed duty that has a period, with the period read (a
 * months period with the calendar the reading suggested). Duties without one stay proposed.
 */
export async function confirmRegister(api: Api, contractId: string): Promise<Duty[]> {
  const { duties } = await readRegister(api, contractId);
  const confirmed: Duty[] = [];
  for (const d of duties) {
    if (d.status !== "proposed" || d.period_value === null || d.period_unit === null) continue;
    confirmed.push(
      await api.post<Duty>(`/duties/${d.id}/confirm`, {
        period_value: d.period_value,
        period_unit: d.period_unit,
        month_calendar: d.period_unit === "months" ? (d.month_calendar ?? "gregorian") : null,
      }),
    );
  }
  return confirmed;
}

// --- Mailpit -------------------------------------------------------------------------------

export const MAILPIT_URL =
  process.env.E2E_MAILPIT_URL || rootEnv("BINA_MAILPIT_URL") || "http://localhost:8025";

export type MailpitMessage = {
  ID: string;
  Subject: string;
  To: { Name: string; Address: string }[];
  Text: string;
  HTML: string;
};

async function mailpit<T>(url: string): Promise<T> {
  const response = await fetch(`${MAILPIT_URL}/api/v1${url}`);
  if (!response.ok) throw new Error(`Mailpit ${url} failed: ${response.status}`);
  return (await response.json()) as T;
}

/**
 * The newest message whose subject passes `subject` and whose full message passes `match`,
 * polling Mailpit's message list (/api/v1/messages) and reading candidates in full.
 */
export async function waitForEmail(
  subject: (s: string) => boolean,
  match: (m: MailpitMessage) => boolean,
  timeout = 90_000,
): Promise<MailpitMessage> {
  let found: MailpitMessage | undefined;
  await expect
    .poll(
      async () => {
        const list = await mailpit<{ messages: { ID: string; Subject: string }[] }>(
          "/messages?limit=100",
        );
        for (const summary of list.messages ?? []) {
          if (!subject(summary.Subject)) continue;
          const message = await mailpit<MailpitMessage>(`/message/${summary.ID}`);
          if (match(message)) {
            found = message;
            return true;
          }
        }
        return false;
      },
      { timeout, intervals: [2_000] },
    )
    .toBe(true);
  return found!;
}

// --- The synthetic PMO set ----------------------------------------------------------------

/** Built by `pmo_fixtures.py` (git ignored); see e2e/pmo_fixtures.py. */
export const PMO_DIR = path.resolve(__dirname, ".pmo");

/** The files the PMO spec uploads and what the screens must show (pmo_fixtures.py writes it). */
export type PmoManifest = {
  files: Record<
    "update1" | "update2" | "register" | "attachments" | "unifier" | "cji3" | "fusion",
    string
  >;
  main: { own_organisation: string; erp_system: string };
  developer: { erp_system: string };
  finish_change_days: number;
  renamed_header: string;
  bp_type: string;
  mail: {
    number: string;
    subject: string;
    in_reply_to: string;
    in_reply_to_subject: string;
    attachment: string;
  };
  mail_count: number;
  ai_pair: [string, string];
};

export function pmoManifest(): PmoManifest {
  const file = path.join(PMO_DIR, "pmo.json");
  if (!existsSync(file)) {
    throw new Error(
      `${file} is missing: from backend/, run ` +
        "`uv run python ../frontend/e2e/pmo_fixtures.py` (CI and backend-in-docker.sh do)",
    );
  }
  return JSON.parse(readFileSync(file, "utf8")) as PmoManifest;
}

/** A file of the PMO set, for `setInputFiles`; `replace` swaps text in it (a CSV's header). */
export function pmoFile(name: string, replace: Record<string, string> = {}): PdfFile {
  let buffer = readFileSync(path.join(PMO_DIR, name));
  const entries = Object.entries(replace);
  if (entries.length > 0) {
    let text = buffer.toString("utf8");
    for (const [from, to] of entries) text = text.split(from).join(to);
    buffer = Buffer.from(text, "utf8");
  }
  return { name, mimeType: "application/octet-stream", buffer };
}
