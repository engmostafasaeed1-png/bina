import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import DocumentsPage from "@/app/[locale]/(portal)/documents/page";
import ModulesGate from "@/app/[locale]/(portal)/modules/ModulesGate";
import RegisterPage from "@/app/[locale]/(portal)/contracts/[id]/register/page";
import ClockPage from "@/app/[locale]/(portal)/notices/[id]/page";
import { EntitlementsProvider, useEntitlements } from "@/components/licence/EntitlementsProvider";
import { ProjectsProvider } from "@/components/shell/useProjects";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { api } from "@/lib/api";
import { pmoApi } from "@/lib/pmo-api";
import { getAccessToken } from "@/lib/auth";
import {
  canMarkSent,
  canWrite,
  canWriteCore,
  isReadable,
  MODULE_KEYS,
} from "@/lib/entitlements";
import { clearCache } from "@/lib/cache";
import { JOB_ROLES, jobRoleKeys, loadRole } from "@/lib/launchpad";
import {
  noticesApi,
  type ClockDetail,
  type ContractView,
  type DutyView,
  type RegisterView,
} from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));
vi.mock("@/app/[locale]/(portal)/notices/page", () => ({
  default: () => <p>deadlines-page</p>,
}));

function wrap(ui: React.ReactElement, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ui}
    </NextIntlClientProvider>,
  );
}

function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}
const signedInAs = (...roles: string[]) =>
  vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles(...roles));

const thenable = <T,>(value: T) =>
  Object.assign(Promise.resolve(value), { status: "fulfilled", value });

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("entitlement helpers", () => {
  it("MODULE_KEYS contains price_escalation", () => {
    expect(MODULE_KEYS).toContain("price_escalation");
  });

  it("canWrite needs a licensed module, no read-only and no missing seat", () => {
    expect(canWrite(entitlements(), "notices_claims")).toBe(true);
    expect(canWrite(entitlements({ read_only: true }), "notices_claims")).toBe(false);
    expect(
      canWrite(entitlements({}, { notices_claims: { needs_seat: true } }), "notices_claims"),
    ).toBe(false);
    expect(
      canWrite(entitlements({}, { notices_claims: { licensed: false } }), "notices_claims"),
    ).toBe(false);
    expect(canWrite(null, "notices_claims")).toBe(false);
  });

  it("canWriteCore is false only while read-only or before the data loads", () => {
    expect(canWriteCore(entitlements({ status: "none" }))).toBe(true);
    expect(canWriteCore(entitlements({ read_only: true }))).toBe(false);
    expect(canWriteCore(null)).toBe(false);
  });

  it("isReadable follows the readable flag", () => {
    const dropped = entitlements({}, { notices_claims: { licensed: false, readable: true } });
    expect(isReadable(dropped, "notices_claims")).toBe(true);
    expect(isReadable(entitlements({}, { pmo: { readable: false } }), "pmo")).toBe(false);
  });

  it("canMarkSent needs the seat only: read-only and a dropped module do not matter", () => {
    expect(canMarkSent(entitlements({ read_only: true }))).toBe(true);
    const dropped = entitlements({}, { notices_claims: { licensed: false, readable: true } });
    expect(canMarkSent(dropped)).toBe(true);
    const seatless = entitlements({}, { notices_claims: { seated: false, needs_seat: true } });
    expect(canMarkSent(seatless)).toBe(false);
    expect(
      canMarkSent(entitlements({ status: "none" }, { notices_claims: { seated: false } })),
    ).toBe(false);
    expect(canMarkSent(null)).toBe(false);
  });
});

describe("entitlements provider", () => {
  function Probe() {
    const { data, error, refresh } = useEntitlements();
    return (
      <div>
        <span data-testid="status">{data ? data.status : error ? "error" : "loading"}</span>
        <button type="button" onClick={() => void refresh()}>
          refresh
        </button>
      </div>
    );
  }
  const body = (status: string) => ({ ...entitlements({ status: "active" }), status });

  it("fetches once per page load and again on refresh()", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(body("active"))))
      .mockResolvedValueOnce(new Response(JSON.stringify(body("grace"))));
    vi.stubGlobal("fetch", fetchMock);
    wrap(
      <EntitlementsProvider>
        <Probe />
      </EntitlementsProvider>,
    );
    expect(screen.getByTestId("status")).toHaveTextContent("loading");
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("active"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/me/entitlements");
    await userEvent.click(screen.getByRole("button", { name: "refresh" }));
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("grace"));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("keeps the last data and reports the error when a call fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 500 })));
    wrap(
      <EntitlementsProvider>
        <Probe />
      </EntitlementsProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("error"));
  });
});

describe("seat notice", () => {
  it("shows the sentence at the top of a module page only when a seat is needed", () => {
    const seatless = entitlements({}, { notices_claims: { seated: false, needs_seat: true } });
    const { unmount } = wrap(withEntitlements(<SeatNotice module="notices_claims" />, seatless));
    expect(screen.getByRole("status")).toHaveTextContent("Ask your admin for a seat");
    unmount();
    wrap(withEntitlements(<SeatNotice module="notices_claims" />));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("has an Arabic sentence", () => {
    const seatless = entitlements({}, { notices_claims: { seated: false, needs_seat: true } });
    wrap(withEntitlements(<SeatNotice module="notices_claims" />, seatless), "ar");
    expect(screen.getByRole("status")).toHaveTextContent(ar.licence.seatNotice);
  });
});

const duty: DutyView = {
  id: "d1",
  register_id: "r1",
  version: 1,
  clause_ref: "20.2.1",
  title: "Notice of claim",
  kind: "notice_to_send",
  trigger_text: "Aware of the event",
  period_value: 28,
  period_unit: "calendar_days",
  month_calendar: null,
  awareness_rule: null,
  from_party: "Contractor",
  to_party: "Engineer",
  consequence: null,
  source_role: "general_conditions",
  standard_only: false,
  standard_label: null,
  checklist_key: null,
  checklist_note: null,
  citations: [],
  legal_note: null,
  follow_on_refs: [],
  status: "proposed",
  decided_by: null,
  decided_at: null,
  reject_reason: null,
  label: null,
} as unknown as DutyView;

const contract = {
  id: "c1",
  project_id: "p1",
  title: "Main works",
  form: "fidic_2017_red",
  governing_language: "en",
  governing_law: "SA",
  is_main: true,
  documents: [],
  has_general_conditions: true,
} as ContractView;

const registerView = {
  contract_id: "c1",
  register: {
    id: "r1",
    version: 1,
    status: "ready",
    error_code: null,
    gc_missing: false,
    uncited_count: 0,
    invalid_count: 0,
    model: "fake",
    created_at: "2026-11-20T10:00:00Z",
  },
  duties: [duty],
  previous_confirmed: [],
  unmatched_checklist: [],
  checklist_available: false,
  checklist_message: null,
  checklists_verified: true,
} as unknown as RegisterView;

function renderRegister(ent = entitlements()) {
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(registerView);
  vi.spyOn(noticesApi, "listDocuments").mockResolvedValue([]);
  return wrap(
    withEntitlements(
      <Suspense fallback={null}>
        <RegisterPage params={thenable({ id: "c1" })} />
      </Suspense>,
      ent,
    ),
  );
}

describe("write buttons follow the seat", () => {
  it("seat notice and hidden confirm button without seat", async () => {
    signedInAs("contracts_manager");
    const seatless = entitlements({}, { notices_claims: { seated: false, needs_seat: true } });
    const view = renderRegister(seatless);
    await screen.findByText("Notice of claim");
    expect(screen.getByText(/Ask your admin for a seat/)).toBeVisible();
    expect(screen.queryByRole("button", { name: en.register.confirm })).toBeNull();
    expect(screen.queryByRole("button", { name: en.register.read })).toBeNull();
    expect(screen.queryByRole("button", { name: en.register.reread })).toBeNull();
    view.unmount();
    renderRegister();
    expect(await screen.findByRole("button", { name: en.register.confirm })).toBeVisible();
    expect(screen.queryByText(/Ask your admin for a seat/)).toBeNull();
  });

  it("a viewer has no write button even though the licence allows writing", async () => {
    signedInAs("viewer");
    renderRegister();
    await screen.findByText("Notice of claim");
    expect(screen.queryByRole("button", { name: en.register.confirm })).toBeNull();
  });

  it("read-only hides confirm for a contracts manager", async () => {
    signedInAs("contracts_manager");
    renderRegister(entitlements({ status: "read_only", read_only: true }));
    await screen.findByText("Notice of claim");
    expect(screen.queryByRole("button", { name: en.register.confirm })).toBeNull();
  });
});

describe("contract documents follow Core, not the notices seat", () => {
  const attach = () => screen.queryByRole("button", { name: en.register.documents.attach });

  it("a contracts manager without a notices seat can still attach documents", async () => {
    signedInAs("contracts_manager");
    renderRegister(entitlements({}, { notices_claims: { seated: false, needs_seat: true } }));
    await screen.findByText("Notice of claim");
    expect(attach()).toBeVisible();
  });

  it("attaching stays open after notices was dropped", async () => {
    signedInAs("contracts_manager");
    renderRegister(entitlements({}, { notices_claims: { licensed: false, readable: true } }));
    await screen.findByText("Notice of claim");
    expect(attach()).toBeVisible();
  });

  it("read-only hides attach", async () => {
    signedInAs("contracts_manager");
    renderRegister(entitlements({ status: "read_only", read_only: true }));
    await screen.findByText("Notice of claim");
    expect(attach()).toBeNull();
  });
});

const clock = (over: Partial<ClockDetail> = {}) =>
  ({
    id: "k1",
    contract_id: "c1",
    duty_id: "d1",
    clause_ref: "20.2.1",
    title: "Notice of claim",
    kind: "notice_to_send",
    event_id: null,
    parent_clock_id: null,
    status: "running",
    start_date: "2027-03-03",
    start_reason: "Event date",
    due_date: "2027-03-30",
    owner_user_id: "kc-ali",
    days_left: 20,
    urgency: "later",
    due_dual_en: "30 Mar 2027",
    due_dual_ar: "30 مارس 2027م",
    explanation_en: "x",
    explanation_ar: "x",
    falls_on_non_working_day: false,
    sent_on: null,
    signed_copy_document_id: null,
    withdraw_reason: null,
    created_by: "kc-ali",
    created_at: "2027-03-04T09:00:00Z",
    steps: [],
    history: [],
    timezone: "Asia/Riyadh",
    ...over,
  }) as ClockDetail;

function renderClock(ent = entitlements()) {
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(registerView);
  vi.spyOn(noticesApi, "listEvents").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listDrafts").mockResolvedValue([]);
  vi.spyOn(noticesApi, "getClock").mockResolvedValue(clock());
  return wrap(
    withEntitlements(
      <Suspense fallback={null}>
        <ClockPage params={thenable({ id: "k1" })} />
      </Suspense>,
      ent,
    ),
  );
}

describe("mark sent", () => {
  const markSent = () => screen.findByRole("button", { name: en.clock.actions.markSent });

  it("mark sent visible when read-only", async () => {
    signedInAs("contracts_manager");
    renderClock(entitlements({ status: "read_only", read_only: true }));
    const button = await markSent();
    await waitFor(() => expect(button).toBeEnabled()); // enabled once the contract loads
    // Every other action is a write and stays hidden.
    expect(screen.queryByRole("button", { name: en.clock.actions.editStart })).toBeNull();
    expect(screen.queryByRole("button", { name: en.clock.actions.withdraw })).toBeNull();
  });

  it("mark sent stays when notices was dropped but the seat is kept", async () => {
    signedInAs("contracts_manager");
    renderClock(entitlements({}, { notices_claims: { licensed: false, readable: true } }));
    expect(await markSent()).toBeVisible();
    expect(screen.queryByRole("button", { name: en.clock.actions.withdraw })).toBeNull();
  });

  it("mark sent is hidden without a seat, and the seat notice shows", async () => {
    signedInAs("contracts_manager");
    renderClock(entitlements({}, { notices_claims: { seated: false, needs_seat: true } }));
    await screen.findByText(/Ask your admin for a seat/);
    expect(screen.queryByRole("button", { name: en.clock.actions.markSent })).toBeNull();
  });

  it("a viewer never sees mark sent", async () => {
    signedInAs("viewer");
    renderClock();
    await screen.findByText(en.clock.readOnly);
    expect(screen.queryByRole("button", { name: en.clock.actions.markSent })).toBeNull();
  });

  it("a full licence shows every action", async () => {
    signedInAs("contracts_manager");
    renderClock();
    expect(await markSent()).toBeVisible();
    expect(screen.getByRole("button", { name: en.clock.actions.withdraw })).toBeVisible();
  });
});

describe("home", () => {
  const project = {
    id: "p-1",
    name: "Main tower",
    code: "MT",
    contract_role: "contractor",
    created_at: "2026-01-01T00:00:00Z",
  };

  /** All modules (the launchpad) with the company's project list (one project unless told otherwise). */
  function renderHome(ent: ReturnType<typeof entitlements>, projects = [project]) {
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue(projects as never);
    return wrap(
      withEntitlements(
        <ProjectsProvider>
          <ModulesGate />
        </ProjectsProvider>,
        ent,
      ),
    );
  }

  afterEach(() => window.localStorage.removeItem("manara.home.role"));

  const tile = (key: string) => screen.getByTestId(`module-${key}`);
  const panel = () => within(screen.getByTestId("module-functions"));

  it("home shows upload card for admin without licence, above the launchpad", async () => {
    renderHome(
      entitlements(
        { status: "none", is_admin: true },
        { notices_claims: { licensed: false, readable: false } },
      ),
    );
    expect(await screen.findByRole("link", { name: en.licence.home.upload })).toHaveAttribute(
      "href",
      "/admin/licence",
    );
    expect(screen.getByTestId("launchpad")).toBeInTheDocument();
    expect(tile("admin")).toBeInTheDocument();
  });

  it("shows the modules with one h1; a module not licensed is locked and has no functions", async () => {
    renderHome(
      entitlements({ status: "none" }, { notices_claims: { licensed: false, readable: false } }),
    );
    await screen.findByTestId("launchpad");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.home.title);
    expect(screen.queryByRole("link", { name: en.licence.home.upload })).toBeNull();
    // Admin modules only for admins.
    expect(screen.queryByTestId("module-admin")).toBeNull();

    fireEvent.click(tile("contract"));
    expect(tile("contract")).toHaveAttribute("aria-pressed", "true");
    expect(within(tile("contract")).getByText(en.home.locked)).toBeInTheDocument();
    expect(panel().getByText(en.home.lockedBody)).toBeInTheDocument();
    expect(panel().queryByRole("link")).toBeNull();
  });

  it("on a narrow screen a tile click brings its functions into view and focus", async () => {
    const scrolled = vi.fn();
    const origScroll = HTMLElement.prototype.scrollIntoView;
    const origMatch = window.matchMedia;
    HTMLElement.prototype.scrollIntoView = scrolled;
    window.matchMedia = ((q: string) => ({ matches: false, media: q })) as typeof window.matchMedia;
    try {
      renderHome(entitlements());
      await screen.findByTestId("launchpad");
      fireEvent.click(tile("cost"));
      await waitFor(() => expect(scrolled).toHaveBeenCalled());
      expect(screen.getByTestId("module-functions")).toHaveFocus();
      expect(screen.getByTestId("module-functions")).toHaveTextContent(en.home.modules.cost.name);
    } finally {
      HTMLElement.prototype.scrollIntoView = origScroll;
      window.matchMedia = origMatch;
    }
  });

  it("on a wide screen a tile click leaves the page where it is", async () => {
    const scrolled = vi.fn();
    const origScroll = HTMLElement.prototype.scrollIntoView;
    const origMatch = window.matchMedia;
    HTMLElement.prototype.scrollIntoView = scrolled;
    window.matchMedia = ((q: string) => ({ matches: true, media: q })) as typeof window.matchMedia;
    try {
      renderHome(entitlements());
      await screen.findByTestId("launchpad");
      fireEvent.click(tile("cost"));
      await new Promise((r) => requestAnimationFrame(() => r(null)));
      expect(scrolled).not.toHaveBeenCalled();
      expect(screen.getByTestId("module-functions")).toHaveTextContent(en.home.modules.cost.name);
    } finally {
      HTMLElement.prototype.scrollIntoView = origScroll;
      window.matchMedia = origMatch;
    }
  });

  it("lists a module's main functions, those of one project on the project opened last", async () => {
    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p-2"]));
    renderHome(entitlements(), [project, { ...project, id: "p-2", name: "Villas" }]);
    await screen.findByTestId("launchpad");

    fireEvent.click(tile("contract"));
    expect(
      panel().getByRole("link", { name: en.home.functions.contract.deadlines }),
    ).toHaveAttribute("href", "/notices");
    expect(panel().getByRole("link", { name: en.home.functions.contract.letters })).toHaveAttribute(
      "href",
      "/projects/p-2/contract?tab=letters",
    );

    fireEvent.change(panel().getByLabelText(en.home.project), { target: { value: "p-1" } });
    expect(
      panel().getByRole("link", { name: en.home.functions.contract.register }),
    ).toHaveAttribute("href", "/projects/p-1/contract?tab=register");
    window.localStorage.removeItem("manara.recentProjects");
  });

  it("without a project, a project's functions are shown but not links", async () => {
    renderHome(entitlements(), []);
    await screen.findByTestId("launchpad");
    fireEvent.click(tile("schedule"));
    expect(panel().queryByRole("link")).toBeNull();
    expect(panel().getByText(en.home.functions.schedule.updates)).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    expect(panel().getByText(en.home.noProject)).toBeInTheDocument();
  });

  it("a job role brings its modules first, marked, and is remembered", async () => {
    renderHome(entitlements());
    await screen.findByTestId("launchpad");
    fireEvent.click(screen.getByRole("radio", { name: en.home.roles.costManager }));

    const order = screen.getAllByTestId(/^module-/).map((el) => el.dataset.testid);
    expect(order.slice(0, 3)).toEqual([
      "module-cost",
      "module-changeRecords",
      "module-integrations",
    ]);
    expect(within(tile("cost")).getByText(en.home.forRole)).toBeInTheDocument();
    expect(within(tile("portfolio")).queryByText(en.home.forRole)).toBeNull();
    // The role's first module is the one whose functions are shown.
    expect(screen.getByTestId("module-functions")).toHaveTextContent(en.home.modules.cost.name);
    expect(window.localStorage.getItem("manara.home.role")).toBe("costManager");

    fireEvent.click(screen.getByRole("radio", { name: en.home.roles.all }));
    expect(window.localStorage.getItem("manara.home.role")).toBeNull();
    expect(screen.getAllByTestId(/^module-/)[0]).toHaveAttribute("data-testid", "module-portfolio");
  });

  it("opens with the role picked before", async () => {
    window.localStorage.setItem("manara.home.role", "planningManager");
    renderHome(entitlements());
    await screen.findByTestId("launchpad");
    await waitFor(() =>
      expect(screen.getByRole("radio", { name: en.home.roles.planningManager })).toHaveAttribute(
        "aria-checked",
        "true",
      ),
    );
    expect(screen.getAllByTestId(/^module-/)[0]).toHaveAttribute("data-testid", "module-schedule");
  });

  it("the home roles are the developer roles, and an old saved role falls back to all modules", async () => {
    expect(jobRoleKeys([project])).toEqual([
      "developmentDirector",
      "projectDirector",
      "contractsClaims",
      "costManager",
      "planningManager",
      "documentController",
      "admin",
    ]);
    window.localStorage.setItem("manara.home.role", "planner");
    expect(loadRole()).toBeNull();
    renderHome(entitlements());
    await screen.findByTestId("launchpad");
    for (const radio of screen.getAllByRole("radio")) {
      expect(radio).toHaveAttribute(
        "aria-checked",
        radio.textContent === en.home.roles.all ? "true" : "false",
      );
    }
    expect(screen.getAllByTestId(/^module-/)[0]).toHaveAttribute("data-testid", "module-portfolio");
  });

  const SUPERVISION = [
    "residentEngineer",
    "contractsEngineer",
    "planningEngineer",
    "quantitySurveyor",
  ];
  const supervised = { ...project, id: "p-2", contract_role: "employer_agent" };

  it("the supervision roles show only when a project is supervised", async () => {
    const { unmount } = renderHome(entitlements(), [
      project,
      { ...project, id: "p-3", contract_role: "employer" },
    ]);
    await screen.findByTestId("launchpad");
    expect(screen.getAllByRole("radio")).toHaveLength(8); // all modules + the 7 developer roles
    for (const k of SUPERVISION) {
      expect(
        screen.queryByRole("radio", { name: en.home.roles[k as keyof typeof en.home.roles] }),
      ).toBeNull();
    }
    unmount();
    clearCache(); // the shell keeps the project list for 30 seconds

    renderHome(entitlements(), [project, supervised]);
    await screen.findByTestId("launchpad");
    await waitFor(() => expect(screen.getAllByRole("radio")).toHaveLength(12));
    fireEvent.click(screen.getByRole("radio", { name: en.home.roles.quantitySurveyor }));
    expect(
      screen
        .getAllByTestId(/^module-/)
        .slice(0, 3)
        .map((el) => el.dataset.testid),
    ).toEqual(["module-cost", "module-changeRecords", "module-contract"]);
    expect(window.localStorage.getItem("manara.home.role")).toBe("quantitySurveyor");
  });

  it("the supervision roles' modules are the Engineer's, and a saved one is ignored without a supervised project", async () => {
    expect(JOB_ROLES.residentEngineer).toEqual([
      "schedule",
      "documents",
      "correspondence",
      "contract",
    ]);
    expect(JOB_ROLES.contractsEngineer).toEqual([
      "contract",
      "correspondence",
      "changeRecords",
      "documents",
    ]);
    expect(JOB_ROLES.planningEngineer).toEqual(["schedule", "integrations", "projects"]);
    expect(JOB_ROLES.quantitySurveyor).toEqual(["cost", "changeRecords", "contract"]);
    window.localStorage.setItem("manara.home.role", "residentEngineer");
    expect(loadRole()).toBe("residentEngineer");
    renderHome(entitlements());
    await screen.findByTestId("launchpad");
    expect(screen.getByRole("radio", { name: en.home.roles.all })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(screen.getAllByTestId(/^module-/)[0]).toHaveAttribute("data-testid", "module-portfolio");
  });

  it("the home roles have the same keys in both languages", () => {
    expect(Object.keys(ar.home.roles).sort()).toEqual(Object.keys(en.home.roles).sort());
    expect(Object.keys(en.home.roles)).toEqual(["all", ...Object.keys(JOB_ROLES)]);
    for (const k of SUPERVISION) {
      expect(ar.home.roles[k as keyof typeof ar.home.roles]).toMatch(/[؀-ۿ]/);
    }
  });

  it("shows nothing until the entitlements load", () => {
    wrap(
      <EntitlementsProvider initial={null}>
        <ModulesGate />
      </EntitlementsProvider>,
    );
    expect(screen.queryByTestId("launchpad")).toBeNull();
  });
});

describe("localised licence codes", () => {
  it("has a sentence for every licence code in both languages", () => {
    for (const messages of [en, ar]) {
      for (const code of ["module_not_licensed", "no_seat", "licence_expired_read_only"]) {
        expect((messages.documents.errors.codes as Record<string, string>)[code]).toBeTruthy();
      }
    }
  });
});

describe("core upload button", () => {
  const upload = () => screen.queryByText(en.documents.upload);
  function renderDocuments(ent = entitlements()) {
    vi.spyOn(api, "listDocuments").mockResolvedValue([]);
    return wrap(withEntitlements(<DocumentsPage />, ent));
  }

  it("a viewer sees no Upload", async () => {
    signedInAs("viewer");
    renderDocuments();
    await screen.findByText(en.documents.title);
    await waitFor(() => expect(upload()).toBeNull());
  });

  it("a contracts manager sees no Upload while read-only", async () => {
    signedInAs("contracts_manager");
    renderDocuments(entitlements({ status: "read_only", read_only: true }));
    await screen.findByText(en.documents.title);
    await waitFor(() => expect(upload()).toBeNull());
  });

  it("a project user with an active licence sees Upload", async () => {
    signedInAs("project_user");
    renderDocuments();
    await waitFor(() => expect(upload()).not.toBeNull());
  });
});

describe("home when the entitlements fail", () => {
  it("shows the launchpad, not a blank page", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 500 })));
    wrap(
      <EntitlementsProvider>
        <ModulesGate />
      </EntitlementsProvider>,
    );
    expect(await screen.findByTestId("launchpad")).toBeVisible();
    // Unknown licence: the licensed modules show locked, Core ones open.
    expect(within(screen.getByTestId("module-schedule")).getByText(en.home.locked)).toBeVisible();
    expect(within(screen.getByTestId("module-projects")).queryByText(en.home.locked)).toBeNull();
  });
});
