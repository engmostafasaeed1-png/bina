import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import EscalationPage from "@/app/[locale]/(portal)/projects/[id]/escalation/page";
import { Launchpad } from "@/components/home/Launchpad";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import type { Entitlements } from "@/lib/entitlements";
import {
  escalationApi,
  moneyText,
  type ContractView,
  type EscalationView,
  type PeriodResult,
  type SeriesView,
  type SuggestionData,
} from "@/lib/escalation-api";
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
  usePathname: () => "/projects/p1/escalation",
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

const project = (role: ContractRole): PmoProjectView => ({
  id: "p1",
  name: "Al-Rimal Residences",
  code: "AR",
  contract_role: role,
  created_at: "2026-01-01T00:00:00Z",
});

const page = (role: ContractRole = "employer") => (
  <PmoProjectContext.Provider value={{ project: project(role), setProject: () => {}, error: null }}>
    <EscalationPage params={thenable({ id: "p1" })} />
  </PmoProjectContext.Provider>
);

const noEscalation = entitlements({}, { price_escalation: { licensed: false, readable: false } });
const T = en.escalation;

const contract = (over: Partial<ContractView> = {}): ContractView => ({
  id: "c1",
  currency: "SAR",
  contract_value: "10000000.0000",
  completion_date: "2027-03-03",
  tender_date: "2025-01-15",
  base_month: "2024-12-01",
  lag_months: 0,
  fixed_portion: "0.3000",
  threshold_pct: null,
  threshold_mode: null,
  cap_pct: null,
  pmo_party: null,
  periods: [],
  ...over,
});

const period = (over: Partial<PeriodResult> = {}): PeriodResult => ({
  month: "2027-01-01",
  index_month: "2027-01-01",
  amount: "100000.0000",
  pn: "1.060000",
  factor: "0.06",
  adjustment: "6000.00",
  cumulative: "6000.00",
  provisional: false,
  capped: false,
  revision: null,
  missing: [],
  index_values: {},
  ...over,
});

const view = (over: Partial<EscalationView> = {}): EscalationView => ({
  contract: contract(),
  items: [
    {
      series_id: "s1",
      name_en: "Steel rebar",
      name_ar: "حديد التسليح",
      weight: "0.6500",
      label: null,
      base_value: "130.000000",
    },
  ],
  results: {
    periods: [period()],
    cumulative: "6000.00",
    cap_amount: null,
    cap_used_pct: null,
    forecast: {
      remaining_value: "9900000.0000",
      months: 2,
      monthly_amount: "4950000.0000",
      pn: "1.060000",
      adjustment: "297000.00",
      provisional: false,
      exposure: "303000.00",
    },
    latest_pn: "1.060000",
    ratios: [
      {
        series_id: "s1",
        points: [
          ["2024-12-01", "1.000000"],
          ["2027-01-01", "1.060000"],
        ],
      },
    ],
  },
  warnings: [],
  wording: "exposure",
  pmo_available: false,
  claims_link: null,
  suggestion: null,
  ...over,
});

const series = (over: Partial<SeriesView> = {}): SeriesView => ({
  id: "s1",
  name_en: "Steel rebar",
  name_ar: "حديد التسليح",
  country: "SA",
  source: "GASTAT",
  unit: "index points",
  catalogue_key: null,
  latest_month: "2027-01-01",
  latest_value: "138.000000",
  latest_status: "provisional",
  ...over,
});

beforeEach(() => {
  signedInAs("project_user");
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listContracts").mockResolvedValue([]);
  vi.spyOn(escalationApi, "listSeries").mockResolvedValue([series()]);
});
afterEach(() => vi.restoreAllMocks());

describe("escalation visibility", () => {
  const t = (k: string) => k;

  it("escalation tool hidden without licence", async () => {
    expect(
      buildProjectTools(t, "p1", undefined, entitlements(), "contractor").map((i) => i.key),
    ).toContain("escalation");
    expect(
      buildProjectTools(t, "p1", undefined, noEscalation, "employer").map((i) => i.key),
    ).not.toContain("escalation");

    const get = vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    const { unmount } = wrap(page(), { ent: noEscalation });
    expect(await screen.findByText(T.notLicensed)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: T.tabs.label })).toBeNull();
    expect(get).not.toHaveBeenCalled();
    unmount();

    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p1"]));
    wrap(<Launchpad ent={noEscalation} projects={[project("employer")]} />, {
      ent: noEscalation,
    });
    const tile = await screen.findByTestId("module-escalation");
    expect(within(tile).getByText(en.home.locked)).toBeInTheDocument();
  });

  it("the tool has the tabs Results, Setup and Indices, Results by default", async () => {
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    wrap(page());
    const tabs = within(await screen.findByRole("navigation", { name: T.tabs.label })).getAllByRole(
      "link",
    );
    expect(tabs.map((l) => l.textContent)).toEqual(["Results", "Setup", "Indices"]);
    expect(tabs.map((l) => l.getAttribute("href"))).toEqual([
      "/projects/p1/escalation?tab=results",
      "/projects/p1/escalation?tab=setup",
      "/projects/p1/escalation?tab=indices",
    ]);
    expect(tabs[0]).toHaveAttribute("aria-current", "page");
  });

  it("before setup, results point to the setup tab", async () => {
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(
      view({ contract: null, items: [], results: null }),
    );
    wrap(page());
    expect(await screen.findByText(T.results.noSetup)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: T.results.openSetup })).toHaveAttribute(
      "href",
      "/projects/p1/escalation?tab=setup",
    );
  });
});

describe("escalation results", () => {
  it("results shows warnings with claim link only when provided", async () => {
    const warning = {
      code: "threshold_crossed",
      severity: "warn" as const,
      month: "2027-01-01",
      figures: { pn: "1.060000", move_pct: "6.00", threshold_pct: "5.00" },
    };
    const get = vi
      .spyOn(escalationApi, "getEscalation")
      .mockResolvedValue(view({ warnings: [warning], claims_link: "deadlines" }));
    const first = wrap(page());
    const item = await screen.findByTestId("escalation-warning");
    expect(item).toHaveTextContent("1.060000");
    expect(item).toHaveTextContent("6%");
    expect(within(item).getByRole("link", { name: T.results.warnings.startClaim })).toHaveAttribute(
      "href",
      "/projects/p1/deadlines",
    );
    first.unmount();

    get.mockResolvedValue(view({ warnings: [warning], claims_link: null }));
    wrap(page());
    expect(await screen.findByTestId("escalation-warning")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: T.results.warnings.startClaim })).toBeNull();
  });

  it("results shows not available for missing pn", async () => {
    const results = view().results!;
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(
      view({
        results: {
          ...results,
          periods: [
            period(),
            period({
              month: "2027-02-01",
              pn: null,
              factor: null,
              adjustment: null,
              missing: ["s1"],
            }),
          ],
        },
      }),
    );
    wrap(page());
    const row = await screen.findByTestId("period-2027-02");
    expect(within(row).getAllByText(T.results.notAvailable)).toHaveLength(2);
    expect(within(row).queryByText(/^SAR\s?0\.00$/)).toBeNull();
    const ok = screen.getByTestId("period-2027-01");
    expect(within(ok).queryByText(T.results.notAvailable)).toBeNull();
    expect(ok).toHaveTextContent("1.060000");
  });

  it("periods table shows provisional, capped and revision badges", async () => {
    const results = view().results!;
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(
      view({
        results: {
          ...results,
          periods: [
            period({
              month: "2027-03-01",
              provisional: true,
              capped: true,
              revision: "-10000.00",
            }),
            period({ month: "2027-04-01", revision: "10000.00" }),
          ],
        },
      }),
    );
    wrap(page());
    const row = await screen.findByTestId("period-2027-03");
    expect(within(row).getByText(T.results.badges.provisional)).toBeInTheDocument();
    expect(within(row).getByText(T.results.badges.capped)).toBeInTheDocument();
    expect(within(row).getByText(/Revision .*10,000\.00/)).toHaveTextContent("-SAR 10,000.00");
    expect(within(screen.getByTestId("period-2027-04")).getByText(/Revision \+/)).toBeVisible();
  });

  it("wording follows role", async () => {
    const get = vi
      .spyOn(escalationApi, "getEscalation")
      .mockResolvedValue(view({ wording: "claimable" }));
    const first = wrap(page("contractor"));
    const strip = await screen.findByRole("region", { name: T.results.summaryLabel });
    expect(within(strip).getByText(T.results.wording.claimable)).toBeInTheDocument();
    expect(within(strip).queryByText(T.results.wording.exposure)).toBeNull();
    first.unmount();

    get.mockResolvedValue(view({ wording: "exposure" }));
    wrap(page("employer"));
    const strip2 = await screen.findByRole("region", { name: T.results.summaryLabel });
    expect(within(strip2).getByText(T.results.wording.exposure)).toBeInTheDocument();
    expect(within(strip2).getByText(/303,000\.00/)).toBeInTheDocument();
  });

  it("fill from PMO hidden without pmo and asks to confirm before saving", async () => {
    signedInAs("contracts_manager");
    const get = vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    const first = wrap(page());
    expect(await screen.findByRole("button", { name: T.periods.add })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: T.periods.fillPmo })).toBeNull();
    first.unmount();

    get.mockResolvedValue(view({ pmo_available: true }));
    const proposal = vi.spyOn(escalationApi, "getPmoPeriods").mockResolvedValue({
      rows: [
        { month: "2027-01-01", amount: "120000.0000", source: "pmo", note: null },
        { month: "2027-02-01", amount: "80000.0000", source: "pmo", note: null },
      ],
      skipped_other_currency: 3,
      skipped_negative_months: ["2027-03-01"],
    });
    const save = vi.spyOn(escalationApi, "savePeriods").mockResolvedValue(view());
    wrap(page());
    await userEvent.click(await screen.findByRole("button", { name: T.periods.fillPmo }));
    const box = await screen.findByTestId("pmo-proposal");
    expect(proposal).toHaveBeenCalledWith("p1");
    expect(box).toHaveTextContent("3 cost lines in a currency other than SAR were left out.");
    expect(box).toHaveTextContent(/Mar 27/);
    expect(box).toHaveTextContent(/120,000\.00/);
    expect(save).not.toHaveBeenCalled();

    await userEvent.click(within(box).getByRole("button", { name: T.periods.proposal.confirm }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toEqual([
      { month: "2027-01-01", amount: "120000", source: "pmo", note: null },
      { month: "2027-02-01", amount: "80000", source: "pmo", note: null },
    ]);
  });

  it("confirming the PMO months with an unfinished row marks the row and saves nothing", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view({ pmo_available: true }));
    vi.spyOn(escalationApi, "getPmoPeriods").mockResolvedValue({
      rows: [{ month: "2030-01-01", amount: "120000.0000", source: "pmo", note: null }],
      skipped_other_currency: 0,
      skipped_negative_months: [],
    });
    const save = vi.spyOn(escalationApi, "savePeriods").mockResolvedValue(view());
    wrap(page());
    await userEvent.click(await screen.findByRole("button", { name: T.periods.add }));
    await userEvent.click(screen.getByRole("button", { name: T.periods.fillPmo }));
    const box = await screen.findByTestId("pmo-proposal");

    await userEvent.click(within(box).getByRole("button", { name: T.periods.proposal.confirm }));

    expect(await screen.findByText(T.periods.amountInvalid)).toBeInTheDocument();
    expect(screen.getByTestId("pmo-proposal")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
  });
});

describe("escalation setup", () => {
  it("setup blocks save unless weights sum to 1.0000", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    const save = vi.spyOn(escalationApi, "saveContract").mockResolvedValue(view());
    wrap(page(), { query: "tab=setup" });

    const sum = await screen.findByTestId("weights-sum");
    expect(sum).toHaveTextContent("0.3000 + Σ 0.6500 = 0.9500");
    expect(sum).toHaveClass("text-on-amber");
    const button = await screen.findByRole("button", { name: T.setup.save });
    expect(button).toBeDisabled();
    expect(screen.getByText(T.setup.formula.sumMustBeOne)).toBeInTheDocument();

    const weight = screen.getByLabelText(T.setup.formula.weight);
    await userEvent.clear(weight);
    await userEvent.type(weight, "0.7");
    expect(screen.getByTestId("weights-sum")).toHaveTextContent("0.3000 + Σ 0.7000 = 1.0000");
    expect(screen.getByTestId("weights-sum")).toHaveClass("text-on-green");
    expect(button).toBeEnabled();

    await userEvent.click(button);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toMatchObject({
      currency: "SAR",
      contract_value: "10000000",
      fixed_portion: "0.3",
      items: [{ series_id: "s1", weight: "0.7", label: null }],
      lag_months: 0,
      threshold_pct: null,
      threshold_mode: null,
      cap_pct: null,
    });
  });

  it("setup shows Hijri beside the completion date", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    wrap(page(), { query: "tab=setup" });
    const completion = await screen.findByLabelText(T.setup.contract.completion);
    expect(completion).toHaveValue("2027-03-03");
    expect(screen.getByText(formatDual("2027-03-03", "en"))).toBeInTheDocument();
    expect(screen.getByText(formatDual("2025-01-15", "en"))).toBeInTheDocument();
    // the base month (a Gregorian month) is shown with the Hijri date of its first day
    expect(
      screen.getByText(new RegExp(formatDual("2024-12-01", "en").replace(/[()]/g, "\\$&"))),
    ).toBeInTheDocument();
  });

  it("setup shows the contract value with thousands separators beside the field", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    wrap(page(), { query: "tab=setup" });
    const field = await screen.findByLabelText(T.setup.contract.value);
    const shown = moneyText((field as HTMLInputElement).value, "SAR", "en");
    expect(shown).toMatch(/\d,\d{3}/);
    const hintId = field.getAttribute("aria-describedby")?.split(" ")[0] ?? "";
    expect(document.getElementById(hintId)?.textContent).toBe(shown);
  });

  it("the base month follows the tender date until it is changed by hand", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(
      view({ contract: null, items: [], results: null }),
    );
    wrap(page(), { query: "tab=setup" });
    const tender = await screen.findByLabelText(T.setup.contract.tender);
    const base = screen.getByLabelText(T.setup.contract.baseMonth);
    await userEvent.type(tender, "2025-01-15");
    expect(base).toHaveValue("2024-12");
    fireEvent.change(base, { target: { value: "2024-11" } });
    await userEvent.clear(tender);
    await userEvent.type(tender, "2025-06-30");
    expect(base).toHaveValue("2024-11");
  });

  it("suggestion apply fills the form without saving", async () => {
    signedInAs("contracts_manager");
    const suggestion: SuggestionData = {
      fixed_portion: "0.4000",
      items: [{ description: "Reinforcing steel", weight: "0.6000" }],
      base_date_rule: "28 days before the tender closing date",
      lag_months: 2,
      threshold_pct: "5.00",
      threshold_mode: "full",
      cap_pct: "10.00",
      weights_sum: "1.0000",
    };
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(
      view({ suggestion: { status: "ready", suggestion, suggested_at: "2026-12-06T08:00:00Z" } }),
    );
    const save = vi.spyOn(escalationApi, "saveContract").mockResolvedValue(view());
    wrap(page(), { query: "tab=setup" });

    const box = await screen.findByTestId("suggestion");
    expect(within(box).getByText("Reinforcing steel")).toBeInTheDocument();
    await userEvent.click(within(box).getByRole("button", { name: T.suggest.apply }));

    expect(screen.getByLabelText(T.setup.formula.fixed)).toHaveValue("0.4");
    expect(screen.getByLabelText(T.setup.limits.threshold)).toHaveValue("5");
    expect(screen.getByLabelText(T.setup.limits.mode)).toHaveValue("full");
    expect(screen.getByLabelText(T.setup.limits.cap)).toHaveValue("10");
    expect(screen.getByLabelText(T.setup.contract.lag)).toHaveValue(2);
    expect(save).not.toHaveBeenCalled();
  });

  it("the suggest button asks the API with the clause text", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    const ask = vi.spyOn(escalationApi, "requestSuggestion").mockResolvedValue({ job_id: "j1" });
    wrap(page(), { query: "tab=setup" });
    const clause = await screen.findByLabelText(T.suggest.clause);
    const button = screen.getByRole("button", { name: T.suggest.ask });
    expect(button).toBeDisabled();
    await userEvent.type(clause, "Adjust by index.");
    expect(screen.getByTestId("clause-count")).toHaveTextContent("16 / 20000");
    await userEvent.click(button);
    await waitFor(() => expect(ask).toHaveBeenCalledWith("p1", "Adjust by index."));
    expect(await screen.findByText(T.suggest.pending)).toBeInTheDocument();
  });
});

describe("escalation indices", () => {
  it("indices csv errors listed", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    vi.spyOn(escalationApi, "getValues").mockResolvedValue([
      {
        month: "2026-12-01",
        value: "139.200000",
        status: "final",
        provisional_value: "138.000000",
        note: null,
      },
    ]);
    const upload = vi.spyOn(escalationApi, "uploadValuesCsv").mockRejectedValue(
      new ApiError(
        422,
        "The file has rows that cannot be read; nothing was saved.",
        "csv_invalid",
        undefined,
        undefined,
        {
          rows: [
            { row: 3, error: "bad_month" },
            { row: 3, error: "bad_value" },
            { row: 7, error: "future_code" },
            { row: 0, error: "empty_file" },
          ],
        },
      ),
    );
    wrap(page(), { query: "tab=indices" });

    // the library row: name, country, latest value and its status
    const row = await screen.findByTestId("series-s1");
    expect(row).toHaveTextContent("Steel rebar");
    expect(row).toHaveTextContent("Saudi Arabia");
    expect(row).toHaveTextContent("138.000000");
    expect(within(row).getByText(en.escalation.indices.status.provisional)).toBeInTheDocument();

    await userEvent.click(within(row).getByRole("button", { name: "Steel rebar" }));
    // a final value shows the provisional figure it replaced
    expect(await screen.findByText("(was 138.000000 provisional)")).toBeInTheDocument();

    const file = new File(["month,value\nbad,1"], "values.csv", { type: "text/csv" });
    await userEvent.upload(screen.getByLabelText(T.indices.values.csv), file);
    await waitFor(() => expect(upload).toHaveBeenCalledWith("s1", file));
    const list = await screen.findByTestId("csv-errors");
    expect(within(list).getAllByText("Row 3")).toHaveLength(2);
    expect(within(list).getByText(T.csv.errors.bad_month)).toBeInTheDocument();
    expect(within(list).getByText(T.csv.errors.bad_value)).toBeInTheDocument();
    expect(within(list).getByText("Row 7")).toBeInTheDocument();
    // a code the screen does not know yet still reads as a sentence, with the code in it
    expect(within(list).getByText("This row cannot be read (future_code).")).toBeInTheDocument();
    // a file-level error has no row number
    expect(within(list).getByText(T.csv.errors.empty_file)).toBeInTheDocument();
    expect(within(list).queryByText("Row 0")).not.toBeInTheDocument();
    expect(screen.getByText(T.errors.csv_invalid)).toBeInTheDocument();
  });

  it("the catalogue says to verify the official source and adds a series without values", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(escalationApi, "getEscalation").mockResolvedValue(view());
    vi.spyOn(escalationApi, "getCatalogue").mockResolvedValue([
      {
        key: "sa_gastat_cement",
        name_en: "Cement price index (Saudi Arabia)",
        name_ar: "الرقم القياسي لأسعار الإسمنت (السعودية)",
        country: "SA",
        source: "GASTAT",
        unit: "index points",
        verify_source: true,
      },
    ]);
    const save = vi.spyOn(escalationApi, "saveSeries").mockResolvedValue(series({ id: "s2" }));
    wrap(page(), { query: "tab=indices" });
    await userEvent.click(await screen.findByRole("button", { name: T.indices.catalogue.show }));
    const entry = await screen.findByTestId("catalogue-entry");
    expect(entry).toHaveTextContent(T.indices.catalogue.verify);
    await userEvent.click(within(entry).getByRole("button", { name: T.indices.catalogue.add }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toMatchObject({
      name_en: "Cement price index (Saudi Arabia)",
      catalogue_key: "sa_gastat_cement",
    });
  });
});

describe("escalation words", () => {
  it("escalation words exist in both languages", () => {
    const keys = (value: unknown, prefix = ""): string[] =>
      value !== null && typeof value === "object"
        ? Object.entries(value).flatMap(([k, v]) => keys(v, `${prefix}${k}.`))
        : [prefix];
    expect(keys(ar.escalation).sort()).toEqual(keys(en.escalation).sort());
    expect(keys(en.escalation).length).toBeGreaterThan(100);
    expect(keys(ar.home.functions.escalation).sort()).toEqual(
      keys(en.home.functions.escalation).sort(),
    );
    expect(keys(ar.guide.escalation).sort()).toEqual(keys(en.guide.escalation).sort());
    expect(ar.nav.tools.escalation).toBeTruthy();
    expect(ar.home.modules.escalation.name).toBeTruthy();
    expect(ar.licence.admin.modules.price_escalation).toBeTruthy();
    expect(en.nav.tools.escalation).toBe("Price escalation");
  });

  it("every CSV row error code has a sentence in both languages", () => {
    for (const code of [
      "empty_file",
      "bad_encoding",
      "too_many_rows",
      "bad_month",
      "bad_value",
      "bad_status",
      "duplicate_month",
      "bad_note",
      "bad_row",
      "unknown",
    ]) {
      expect(en.escalation.csv.errors).toHaveProperty(code);
      expect(ar.escalation.csv.errors).toHaveProperty(code);
    }
  });

  it("every error code of the API has a sentence", () => {
    for (const code of [
      "weights_not_one",
      "csv_invalid",
      "already_final",
      "series_in_use",
      "setup_required",
      "clause_too_long",
      "file_too_large",
    ]) {
      expect(en.escalation.errors).toHaveProperty(code);
      expect(ar.escalation.errors).toHaveProperty(code);
    }
  });
});
