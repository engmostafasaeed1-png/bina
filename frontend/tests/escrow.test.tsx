import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import EscrowPage from "@/app/[locale]/(portal)/projects/[id]/escrow/page";
import ProjectDeadlinesPage from "@/app/[locale]/(portal)/projects/[id]/deadlines/page";
import { DrawDetail } from "@/components/escrow/DrawDetail";
import { EscrowSetup } from "@/components/escrow/EscrowSetup";
import { Launchpad } from "@/components/home/Launchpad";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { getAccessToken } from "@/lib/auth";
import type { Entitlements } from "@/lib/entitlements";
import {
  escrowApi,
  type DrawView,
  type EscrowView,
  type StageView,
  type WarningView,
} from "@/lib/escrow-api";
import { formatDual } from "@/lib/hijri";
import { buildProjectTools } from "@/lib/nav";
import { noticesApi } from "@/lib/notices-api";
import type { ContractRole, PmoProjectView } from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/escrow",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

/** A thenable React reads synchronously, so the page does not suspend. */
const thenable = <T,>(value: T) =>
  Object.assign(Promise.resolve(value), { status: "fulfilled", value });

/** An unsigned JWT carrying Keycloak realm roles; the UI only reads the payload. */
function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}
const signedInAs = (...roles: string[]) =>
  vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles(...roles));

function wrap(
  ui: React.ReactElement,
  {
    query = "",
    locale = "en",
    ent = entitlements(),
  }: { query?: string; locale?: "en" | "ar"; ent?: Entitlements } = {},
) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<Suspense fallback={null}>{ui}</Suspense>, ent)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const project = (role: ContractRole, id = "p1"): PmoProjectView => ({
  id,
  name: "Al-Rimal Residences",
  code: "AR",
  contract_role: role,
  created_at: "2026-01-01T00:00:00Z",
});

const inProject = (role: ContractRole, ui: React.ReactElement) => (
  <PmoProjectContext.Provider value={{ project: project(role), setProject: () => {}, error: null }}>
    {ui}
  </PmoProjectContext.Provider>
);

const noEscrow = entitlements({}, { offplan_escrow: { licensed: false, readable: false } });

const stage = (over: Partial<StageView> = {}): StageView => ({
  id: "s1",
  position: 0,
  name: "Foundations",
  wbs_code: null,
  threshold_pct: "10.00",
  release_kind: "cumulative_share",
  release_share_pct: "10.00",
  release_amount: null,
  ...over,
});

const warning = (over: Partial<WarningView> = {}): WarningView => ({
  code: "draw_ready",
  severity: "warn",
  stage_id: "s2",
  draw_id: null,
  figures: {},
  ...over,
});

const view = (over: Partial<EscrowView> = {}): EscrowView => ({
  account: {
    id: "a1",
    regime: "sa_wafi",
    licence_number: "WAFI-0417",
    licence_date: null,
    bank_name: "Demo Bank",
    account_last4: "4417",
    currency: "SAR",
    sellable_value: null,
    scope_wbs: [],
    waiting_days: 30,
    sales_ahead_points: "20.00",
    tolerance_pct: "0.50",
    tolerance_min: "10000.0000",
  },
  stages: [
    stage(),
    stage({
      id: "s2",
      position: 1,
      name: "Structure 50%",
      threshold_pct: "35.00",
      release_share_pct: "40.00",
    }),
  ],
  expected: {
    source: "schedule",
    update_id: "u6",
    data_date: "2027-03-31",
    total: { wbs_code: null, name: "", expected_pct: "41.20", activities: 120 },
    nodes: [
      { wbs_code: "AR.T1", name: "Tower 1", expected_pct: "44.00", activities: 60 },
      { wbs_code: "AR.T2", name: "Tower 2", expected_pct: "38.40", activities: 60 },
    ],
    missing_codes: [],
    ambiguous_codes: [],
  },
  certificates: [
    {
      id: "c1",
      issued_on: "2027-03-20",
      issued_by: "Consultant Co.",
      wbs_code: null,
      certified_pct: "36.00",
      file_id: null,
      created_at: "2027-03-20T08:00:00Z",
    },
  ],
  warnings: [],
  money: null,
  ...over,
});

const draw = (over: Partial<DrawView> = {}): DrawView => ({
  id: "d1",
  stage_id: "s2",
  stage_name: "Structure 50%",
  status: "submitted",
  requested_amount: "300000.0000",
  suggested_amount: "300000.0000",
  amount_paid: null,
  expected_pct: "41.20",
  created_at: "2027-03-21T08:00:00Z",
  submitted_at: "2027-03-22T08:00:00Z",
  collected_to_date: "1000000.0000",
  collected_as_of: "2027-03-20",
  schedule_update_id: "u6",
  decision_note: null,
  approved_at: null,
  rejected_at: null,
  paid_at: null,
  certificate_ids: ["c1"],
  evidence: [],
  suggestion_explained: {
    en: "40% of SAR 1,000,000 collected, less SAR 100,000 released before",
    ar: "40% من 1,000,000 ريال محصّلة، مطروحًا منها 100,000 ريال أُفرج عنها سابقًا",
  },
  report_text_en: null,
  report_text_ar: null,
  report_source: null,
  ...over,
});

beforeEach(() => {
  signedInAs("project_user");
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listContracts").mockResolvedValue([]);
});
afterEach(() => vi.restoreAllMocks());

describe("escrow visibility", () => {
  const t = (k: string) => k;

  it("escrow tab hidden on contractor project", async () => {
    const keys = (role: ContractRole | undefined) =>
      buildProjectTools(t, "p1", undefined, entitlements(), role).map((i) => i.key);
    expect(keys("employer")).toContain("escrow");
    expect(keys("contractor")).not.toContain("escrow");
    expect(keys("employer_agent")).not.toContain("escrow");
    expect(keys(undefined)).not.toContain("escrow");

    const get = vi.spyOn(escrowApi, "getEscrow").mockResolvedValue(view());
    wrap(inProject("contractor", <EscrowPage params={thenable({ id: "p1" })} />), {
      query: "tab=draws",
    });
    expect(await screen.findByText(en.escrow.notForProject)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: en.escrow.tabs.label })).toBeNull();
    expect(get).not.toHaveBeenCalled();
  });

  it("escrow tool hidden without licence", async () => {
    expect(
      buildProjectTools(t, "p1", undefined, noEscrow, "employer").map((i) => i.key),
    ).not.toContain("escrow");

    const get = vi.spyOn(escrowApi, "getEscrow").mockResolvedValue(view());
    const { unmount } = wrap(
      inProject("employer", <EscrowPage params={thenable({ id: "p1" })} />),
      { ent: noEscrow },
    );
    expect(await screen.findByText(en.escrow.notForProject)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: en.escrow.tabs.label })).toBeNull();
    expect(get).not.toHaveBeenCalled();
    unmount();

    // The launchpad tile is locked without the licence, and its functions are employer only
    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p1"]));
    const tile = () => screen.getByTestId("module-escrow");
    const lp = wrap(<Launchpad ent={noEscrow} projects={[project("employer")]} />, {
      ent: noEscrow,
    });
    await screen.findByTestId("module-escrow");
    expect(within(tile()).getByText(en.home.locked)).toBeInTheDocument();
    lp.unmount();

    const drawLinks = () =>
      screen
        .queryAllByRole("link")
        .filter((a) => a.getAttribute("href")?.includes("escrow?tab=draws"));
    const c = wrap(<Launchpad ent={entitlements()} projects={[project("contractor")]} />);
    await userEvent.click(await screen.findByTestId("module-escrow"));
    await screen.findByTestId("module-functions");
    expect(drawLinks()).toHaveLength(0);
    c.unmount();
    wrap(<Launchpad ent={entitlements()} projects={[project("employer")]} />);
    await userEvent.click(await screen.findByTestId("module-escrow"));
    await screen.findByRole("link", { name: en.home.functions.escrow.draws });
    expect(drawLinks()).toHaveLength(1);
    expect(drawLinks()[0]).toHaveAttribute("href", "/projects/p1/escrow?tab=draws");
  });
});

describe("escrow overview", () => {
  it("overview shows expected source label and warnings with links", async () => {
    vi.spyOn(escrowApi, "listDraws").mockResolvedValue([]);
    const get = vi.spyOn(escrowApi, "getEscrow").mockResolvedValue(
      view({
        warnings: [
          warning({ figures: { threshold_pct: "35.00", certified_pct: "36.00" } }),
          warning({
            code: "certificate_needed",
            severity: "info",
            figures: { threshold_pct: "35.00", expected_pct: "41.20" },
          }),
          warning({ code: "certificate_missing", severity: "alert", draw_id: "d7" }),
          warning({
            code: "draw_waiting",
            draw_id: "d8",
            figures: { days: "41", waiting_days: "30" },
          }),
          warning({ code: "something_new", severity: "info", stage_id: null }),
        ],
      }),
    );
    wrap(inProject("employer", <EscrowPage params={thenable({ id: "p1" })} />));
    const tabs = await screen.findByRole("navigation", { name: en.escrow.tabs.label });
    expect(
      within(tabs)
        .getAllByRole("link")
        .map((a) => a.getAttribute("href")),
    ).toEqual([
      "/projects/p1/escrow?tab=overview",
      "/projects/p1/escrow?tab=draws",
      "/projects/p1/escrow?tab=setup",
    ]);
    expect(get).toHaveBeenCalledWith("p1");
    const strip = await screen.findByRole("region", { name: en.escrow.overview.summaryLabel });
    expect(
      within(strip).getByText(
        en.escrow.overview.fromSchedule.replace("{date}", formatDual("2027-03-31", "en")),
      ),
    ).toBeInTheDocument();
    expect(within(strip).getByText("41.2%")).toBeInTheDocument();
    expect(within(strip).getByText("36%")).toBeInTheDocument();

    const list = screen.getByRole("list", { name: en.escrow.overview.warningsTitle });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(5);
    expect(items[0]).toHaveTextContent("Structure 50%");
    expect(
      within(items[0]).getByRole("link", { name: en.escrow.warnings.prepareDraw }),
    ).toHaveAttribute("href", "/projects/p1/escrow?tab=draws&new=s2");
    expect(within(items[1]).getByRole("link")).toHaveAttribute(
      "href",
      "/projects/p1/escrow?tab=setup#certificates",
    );
    expect(within(items[2]).getByRole("link")).toHaveAttribute(
      "href",
      "/projects/p1/escrow?tab=draws&draw=d7",
    );
    expect(within(items[3]).getByRole("link")).toHaveAttribute(
      "href",
      "/projects/p1/escrow?tab=draws&draw=d8",
    );
    expect(items[3]).toHaveTextContent("41");
    // a code this screen does not know yet is shown in general words, without a crash
    expect(items[4]).toHaveTextContent(en.escrow.warnings.other.replace("{code}", "something_new"));
  });

  it("the expected label says entered by hand or no schedule, never 0%", async () => {
    vi.spyOn(escrowApi, "listDraws").mockResolvedValue([]);
    for (const [source, label] of [
      ["manual", en.escrow.overview.byHand],
      ["none", en.escrow.overview.noSchedule],
    ] as const) {
      vi.spyOn(escrowApi, "getEscrow").mockResolvedValue(
        view({
          expected: {
            ...view().expected,
            source,
            data_date: null,
            update_id: null,
            total: { wbs_code: null, name: "", expected_pct: null, activities: 0 },
          },
        }),
      );
      const { unmount } = wrap(
        inProject("employer", <EscrowPage params={thenable({ id: "p1" })} />),
      );
      const strip = await screen.findByRole("region", { name: en.escrow.overview.summaryLabel });
      expect(within(strip).getByText(label)).toBeInTheDocument();
      expect(within(strip).queryByText("0%")).toBeNull();
      expect(within(strip).getByText(en.escrow.overview.notAvailable)).toBeInTheDocument();
      unmount();
    }
  });

  it("deadlines shows escrow warnings link", async () => {
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    const get = vi
      .spyOn(escrowApi, "getEscrow")
      .mockResolvedValue(view({ warnings: [warning(), warning({ code: "certificate_needed" })] }));
    const first = wrap(
      inProject("employer", <ProjectDeadlinesPage params={thenable({ id: "p1" })} />),
    );
    const link = await screen.findByRole("link", { name: "Escrow: 2 warnings" });
    expect(link).toHaveAttribute("href", "/projects/p1/escrow?tab=overview");
    expect(get).toHaveBeenCalledWith("p1");
    first.unmount();

    // Arabic
    const ara = wrap(
      inProject("employer", <ProjectDeadlinesPage params={thenable({ id: "p1" })} />),
      {
        locale: "ar",
      },
    );
    const arLink = await screen.findByTestId("escrow-warnings-link");
    expect(arLink).toHaveAttribute("href", "/projects/p1/escrow?tab=overview");
    expect(arLink).toHaveTextContent("حساب الضمان: تنبيهان"); // the Arabic dual
    ara.unmount();

    // none on a contractor project, nor without warnings
    get.mockClear();
    const c = wrap(
      inProject("contractor", <ProjectDeadlinesPage params={thenable({ id: "p1" })} />),
    );
    await screen.findByText(en.deadlines.empty);
    expect(get).not.toHaveBeenCalled();
    expect(screen.queryByTestId("escrow-warnings-link")).toBeNull();
    c.unmount();

    get.mockResolvedValue(view({ warnings: [] }));
    wrap(inProject("employer", <ProjectDeadlinesPage params={thenable({ id: "p1" })} />));
    await waitFor(() => expect(get).toHaveBeenCalled());
    await screen.findByText(en.deadlines.empty);
    expect(screen.queryByTestId("escrow-warnings-link")).toBeNull();
  });
});

describe("draw detail", () => {
  it("draw detail shows suggestion explanation and only allowed status buttons", async () => {
    const actions = en.escrow.draw.actions.to;
    vi.spyOn(escrowApi, "getDraw").mockResolvedValue(draw());
    const patch = vi
      .spyOn(escrowApi, "updateDraw")
      .mockResolvedValue(draw({ status: "approved", approved_at: "2027-03-25T08:00:00Z" }));

    // a reader sees the explanation and the pack, and no status button
    const first = wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} />);
    expect(await screen.findByText(draw().suggestion_explained.en)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.escrow.draw.actions.pack })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 20));
    for (const label of Object.values(actions)) {
      expect(screen.queryByRole("button", { name: label })).toBeNull();
    }
    first.unmount();

    // Arabic: the Arabic explanation
    const second = wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} />, {
      locale: "ar",
    });
    expect(await screen.findByText(draw().suggestion_explained.ar)).toBeInTheDocument();
    second.unmount();

    // a contracts manager on a submitted draw: approve and reject only
    signedInAs("contracts_manager");
    wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} />);
    expect(await screen.findByRole("button", { name: actions.approved })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: actions.rejected })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: actions.submitted })).toBeNull();
    expect(screen.queryByRole("button", { name: actions.paid })).toBeNull();
    expect(screen.queryByRole("button", { name: en.escrow.draw.actions.copy })).toBeNull();
    // the report is read-only once the draw left draft, and AI is offered only on a draft
    expect(screen.queryByRole("button", { name: en.escrow.draw.report.writeAi })).toBeNull();
    expect(screen.getByText("Consultant Co.", { exact: false })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: actions.approved }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("d1", { status: "approved" }));
    // approved: only "Mark paid", which needs the amount paid
    const paid = await screen.findByRole("button", { name: actions.paid });
    expect(screen.queryByRole("button", { name: actions.approved })).toBeNull();
    expect(paid).toBeDisabled();
  });

  it("a rejected draw offers only the copy to a new draft", async () => {
    signedInAs("admin");
    vi.spyOn(escrowApi, "getDraw").mockResolvedValue(
      draw({ status: "rejected", rejected_at: "2027-03-26T08:00:00Z" }),
    );
    const copy = vi
      .spyOn(escrowApi, "copyDraw")
      .mockResolvedValue(draw({ id: "d2", status: "draft" }));
    const onOpen = vi.fn();
    wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} onOpenDraw={onOpen} />);
    const button = await screen.findByRole("button", { name: en.escrow.draw.actions.copy });
    for (const label of Object.values(en.escrow.draw.actions.to)) {
      expect(screen.queryByRole("button", { name: label })).toBeNull();
    }
    await userEvent.click(button);
    await waitFor(() => expect(copy).toHaveBeenCalledWith("d1"));
    expect(onOpen).toHaveBeenCalledWith("d2");
  });

  it("a draft draw's report is editable and can be written with AI", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escrowApi, "getDraw").mockResolvedValue(
      draw({
        status: "draft",
        submitted_at: null,
        report_text_en: "Template text",
        report_source: "template",
      }),
    );
    const patch = vi
      .spyOn(escrowApi, "updateDraw")
      .mockResolvedValue(
        draw({ status: "draft", report_text_en: "Edited", report_source: "template" }),
      );
    const ai = vi.spyOn(escrowApi, "requestReport").mockResolvedValue({ job_id: "j1" });
    wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} />);
    const english = await screen.findByLabelText(en.escrow.draw.report.en);
    expect(english).toHaveValue("Template text");
    expect(
      screen.getByRole("button", { name: en.escrow.draw.actions.to.submitted }),
    ).toBeInTheDocument();
    await userEvent.clear(english);
    await userEvent.type(english, "Edited");
    await userEvent.click(screen.getByRole("button", { name: en.escrow.draw.report.save }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("d1", { report_text_en: "Edited" }));
    await userEvent.click(screen.getByRole("button", { name: en.escrow.draw.report.writeAi }));
    await waitFor(() => expect(ai).toHaveBeenCalledWith("d1"));
    expect(await screen.findByText(en.escrow.draw.report.aiWriting)).toBeInTheDocument();
  });

  it("leaving the draw while the report is asked for starts no polling", async () => {
    signedInAs("contracts_manager");
    const read = vi.spyOn(escrowApi, "getDraw").mockResolvedValue(
      draw({
        status: "draft",
        submitted_at: null,
        report_text_en: "T",
        report_source: "template",
      }),
    );
    let answer: (v: { job_id: string }) => void = () => {};
    vi.spyOn(escrowApi, "requestReport").mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const { unmount } = wrap(<DrawDetail projectId="p1" drawId="d1" escrow={view()} />);
    await userEvent.click(
      await screen.findByRole("button", { name: en.escrow.draw.report.writeAi }),
    );
    expect(read).toHaveBeenCalledTimes(1);
    unmount();
    vi.useFakeTimers();
    try {
      await act(async () => answer({ job_id: "j1" }));
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(10_000);
      expect(read).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("escrow setup", () => {
  it("setup refuses more than 4 digits for the account", async () => {
    signedInAs("contracts_manager");
    const save = vi.spyOn(escrowApi, "saveAccount").mockResolvedValue(view());
    wrap(
      <EscrowSetup
        projectId="p1"
        escrow={view({ account: null, stages: [] })}
        onSaved={() => {}}
      />,
    );
    await userEvent.type(await screen.findByLabelText(en.escrow.setup.account.licence), "WAFI-1");
    await userEvent.type(screen.getByLabelText(en.escrow.setup.account.bank), "Demo Bank");
    const last4 = screen.getByLabelText(en.escrow.setup.account.last4);
    await userEvent.type(last4, "SA0380000000608010167519");
    expect(await screen.findByText(en.escrow.setup.account.last4Invalid)).toBeInTheDocument();
    expect(last4).toHaveAttribute("aria-invalid", "true");
    await userEvent.click(screen.getByRole("button", { name: en.escrow.setup.account.save }));
    expect(save).not.toHaveBeenCalled();

    await userEvent.clear(last4);
    await userEvent.type(last4, "4417");
    expect(screen.queryByText(en.escrow.setup.account.last4Invalid)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: en.escrow.setup.account.save }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toBe("p1");
    expect(save.mock.calls[0][1]).toMatchObject({
      licence_number: "WAFI-1",
      bank_name: "Demo Bank",
      account_last4: "4417",
      regime: "sa_wafi",
      currency: "SAR",
    });
  });

  it("the waiting-days field says when its value is wrong", async () => {
    signedInAs("contracts_manager");
    const save = vi.spyOn(escrowApi, "saveAccount").mockResolvedValue(view());
    wrap(<EscrowSetup projectId="p1" escrow={view()} onSaved={() => {}} />);
    const waiting = await screen.findByLabelText(en.escrow.setup.account.waiting);
    expect(screen.queryByText(en.escrow.setup.account.waitingInvalid)).toBeNull();
    await userEvent.clear(waiting);
    await userEvent.type(waiting, "400");
    expect(await screen.findByText(en.escrow.setup.account.waitingInvalid)).toBeInTheDocument();
    expect(waiting).toHaveAttribute("aria-invalid", "true");
    await userEvent.click(screen.getByRole("button", { name: en.escrow.setup.account.save }));
    expect(save).not.toHaveBeenCalled();
  });

  it("a reader sees the setup without any control to change it", async () => {
    wrap(<EscrowSetup projectId="p1" escrow={view()} onSaved={() => {}} />);
    expect(await screen.findByText(en.escrow.setup.readOnly)).toBeInTheDocument();
    expect(screen.getByText("•••• 4417")).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("button", { name: en.escrow.setup.account.save })).toBeNull();
    expect(screen.queryByRole("button", { name: en.escrow.setup.stages.save })).toBeNull();
    expect(screen.queryByRole("button", { name: en.escrow.setup.certificates.add })).toBeNull();
  });

  it("stage editor shows cumulative total", async () => {
    signedInAs("contracts_manager");
    const save = vi.spyOn(escrowApi, "saveStages").mockResolvedValue(view());
    wrap(<EscrowSetup projectId="p1" escrow={view()} onSaved={() => {}} />);
    // the licence gives each stage's own share: the editor adds them up
    await userEvent.click(
      await screen.findByRole("radio", { name: en.escrow.setup.stages.modePerStage }),
    );
    const shares = screen.getAllByLabelText(en.escrow.setup.stages.stageShare);
    expect(shares.map((s) => (s as HTMLInputElement).value)).toEqual(["10", "30"]);
    const totals = () => screen.getAllByTestId("stage-cumulative").map((c) => c.textContent);
    expect(totals()).toEqual(["10%", "40%"]);

    await userEvent.click(screen.getByRole("button", { name: en.escrow.setup.stages.add }));
    const names = screen.getAllByLabelText(en.escrow.setup.stages.name);
    await userEvent.type(names[2], "Roof");
    await userEvent.type(screen.getAllByLabelText(en.escrow.setup.stages.threshold)[2], "70");
    await userEvent.type(screen.getAllByLabelText(en.escrow.setup.stages.stageShare)[2], "25");
    expect(totals()).toEqual(["10%", "40%", "65%"]);
    await userEvent.clear(screen.getAllByLabelText(en.escrow.setup.stages.stageShare)[1]);
    await userEvent.type(screen.getAllByLabelText(en.escrow.setup.stages.stageShare)[1], "20");
    expect(totals()).toEqual(["10%", "30%", "55%"]);

    await userEvent.click(screen.getByRole("button", { name: en.escrow.setup.stages.save }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    const sent = save.mock.calls[0][1];
    expect(sent.map((s) => [s.id ?? null, s.name, s.release_share_pct])).toEqual([
      ["s1", "Foundations", "10"],
      ["s2", "Structure 50%", "30"],
      [null, "Roof", "55"],
    ]);
  });
});

describe("escrow words", () => {
  it("escrow words exist in both languages", () => {
    const keys = (value: unknown, prefix = ""): string[] =>
      value !== null && typeof value === "object"
        ? Object.entries(value).flatMap(([k, v]) => keys(v, `${prefix}${k}.`))
        : [prefix];
    expect(keys(ar.escrow).sort()).toEqual(keys(en.escrow).sort());
    expect(keys(en.escrow).length).toBeGreaterThan(50);
    expect(keys(ar.home.functions.escrow).sort()).toEqual(keys(en.home.functions.escrow).sort());
    expect(keys(ar.guide.escrow).sort()).toEqual(keys(en.guide.escrow).sort());
    expect(ar.nav.tools.escrow).toBeTruthy();
    expect(ar.home.modules.escrow.name).toBeTruthy();
    expect(en.escrow.notForProject).toBe("Escrow is for developer projects");
  });
});
