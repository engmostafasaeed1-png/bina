import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import RateLibraryPage from "@/app/[locale]/(portal)/admin/rate-library/page";
import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import { safeHref } from "@/components/tenders/WebSignals";
import {
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  tendersApi,
  type AiEstimate,
  type BidderView,
  type ClarificationView,
  type FindingView,
  type LevellingView,
  type MarketRunView,
  type MarketSignalView,
  type RunView,
  type TenderView,
} from "@/lib/tenders-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/tenders/t1",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

/** The signed-in user's roles: the contracts manager (an editor of tenders) unless a test says. */
const who = vi.hoisted(() => ({ roles: ["contracts_manager"] as string[] }));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(
    async () => `x.${btoa(JSON.stringify({ realm_access: { roles: who.roles } }))}.y`,
  ),
  signIn: vi.fn(async () => {}),
}));

const D = en.tenders.deep;

function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(query: string, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(
          <Suspense fallback={null}>
            <TenderPage params={params({ id: "p1", tenderId: "t1" })} />
          </Suspense>,
        )}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

function wrapLibrary() {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SearchParamsContext.Provider value={new URLSearchParams("") as never}>
        {withEntitlements(
          <Suspense fallback={null}>
            <RateLibraryPage />
          </Suspense>,
        )}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const bidder = (id: string, name: string, bidId: string): BidderView => ({
  id,
  tender_id: "t1",
  name,
  technical_score: null,
  created_at: "2026-11-21T08:00:00Z",
  bid: {
    id: bidId,
    submitted_on: null,
    source_filename: `${name}.xlsx`,
    stated_total: "1000.00",
    currency: "SAR",
    letter_document_id: "doc-letter",
    created_at: "2026-11-21T08:00:00Z",
  },
});

const tender = (over: Partial<TenderView> = {}): TenderView => ({
  id: "t1",
  project_id: "p1",
  title: "Main works tender",
  status: "evaluating",
  currency: "SAR",
  commercial_weight: "70",
  rank_basis: "corrected",
  awarded_bidder_id: null,
  submission_deadline: null,
  created_by: "u1",
  created_at: "2026-11-20T08:00:00Z",
  updated_at: "2026-11-20T08:00:00Z",
  item_count: 1,
  documents: [],
  bidders: [bidder("bA", "Alpha Co", "A"), bidder("bB", "Beta Co", "B")],
  ...over,
});

const levelling = (): LevellingView => ({
  tender_id: "t1",
  currency: "SAR",
  commercial_weight: "70",
  rank_basis: "corrected",
  bids: [
    { bid_id: "A", bidder_id: "bA", name: "Alpha Co", technical_score: "60" },
    { bid_id: "B", bidder_id: "bB", name: "Beta Co", technical_score: "90" },
  ],
  items: [],
  totals: {},
  sections: [],
  scores: {},
  bid_flags: {},
  ranking_checks: {},
  open_findings: 0,
});

const run = (over: Partial<RunView> = {}): RunView => ({
  id: "r1",
  tender_id: "t1",
  bid_id: null,
  kind: "bid_risk_check",
  status: "queued",
  error_code: null,
  model: null,
  provider: null,
  uncited_count: 0,
  invalid_count: 0,
  unverified_count: 0,
  requested_by: "u1",
  created_at: "2026-11-30T08:00:00Z",
  finished_at: null,
  ...over,
});

const finding = (over: Partial<FindingView> = {}): FindingView => ({
  id: "f1",
  tender_id: "t1",
  bid_id: "B",
  boq_item_id: null,
  kind: "outlier_bidders",
  severity: "high",
  source: "rule",
  title: "Beta Co: rate is 43% above the bidders' median",
  detail: null,
  figures: { rate: "25.00", median: "17.50", deviation_pct: "42.86", n_rates: 3 },
  citations: [],
  status: "open",
  decided_by: null,
  decided_at: null,
  created_at: "2026-11-30T08:01:00Z",
  ai_note: null,
  ai_note_citations: null,
  ai_note_at: null,
  ...over,
});

/** Every kind priced: the tender's kinds always, the bid kinds with a bid. */
const estimate = (bidId?: string): AiEstimate => {
  const kind = (usd: string) => ({ input_tokens: 1, output_tokens: 1, usd, model: "m" });
  const kinds: AiEstimate["kinds"] = {
    tender_check: kind("1.2345"),
    outlier_explain: kind("0.3000"),
    tender_question: kind("0.1000"),
    tender_recommendation: kind("0.2000"),
    market_signals: kind("0.5000"),
  };
  if (bidId) {
    kinds.bid_analysis = kind("0.4012");
    kinds.bid_risk_check = kind("0.8000");
    kinds.bid_clarifications = kind("0.0600");
  }
  return { kinds, label: "estimate" };
};

const clarifications = (over: Partial<ClarificationView> = {}): ClarificationView => ({
  run: null,
  draft: null,
  ...over,
});

function mockApi(view: TenderView = tender()) {
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(view);
  vi.spyOn(tendersApi, "getBoq").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listDocuments").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listFindings").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
  vi.spyOn(tendersApi, "getLevelling").mockResolvedValue(levelling());
  vi.spyOn(tendersApi, "getRecommendation").mockResolvedValue({ run: null, draft: null });
  vi.spyOn(tendersApi, "listPlugs").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listThreads").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([]);
  vi.spyOn(tendersApi, "getClarifications").mockResolvedValue(clarifications());
  vi.spyOn(tendersApi, "getAiEstimate").mockImplementation(async (_t, bidId) => estimate(bidId));
}

afterEach(() => {
  who.roles = ["contracts_manager"];
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("risk check", () => {
  it("queues the run, shows it going, then the findings the checking pass dropped", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockApi();
    const runs = vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    const check = vi
      .spyOn(tendersApi, "riskCheck")
      .mockResolvedValue(run({ bid_id: "A", id: "r2" }));
    wrap("tab=bids");

    const rows = await screen.findAllByTestId("bid-analysis");
    const risk = within(rows[0]).getByTestId("risk-action");
    fireEvent.click(await within(risk).findByRole("button", { name: D.risk.run }));
    expect(check).toHaveBeenCalledWith("A");
    expect(await within(risk).findByText(D.risk.queued)).toBeVisible();
    expect(within(risk).getByRole("button", { name: D.risk.run })).toBeDisabled();
    expect(
      within(within(rows[1]).getByTestId("risk-action")).getByText(D.risk.never),
    ).toBeVisible();

    runs.mockResolvedValue([
      run({
        bid_id: "A",
        id: "r2",
        status: "done",
        unverified_count: 2,
        finished_at: "2026-11-30T08:02:00Z",
      }),
    ]);
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(await within(risk).findByText(D.risk.done)).toBeVisible();
    expect(within(risk).getByTestId("unverified")).toHaveTextContent(
      "2 findings dropped by the checking pass",
    );
  });

  it("a failed risk check says why, in the reader's language", async () => {
    mockApi();
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([
      run({ bid_id: "A", status: "failed", error_code: "no_contract_documents" }),
    ]);
    wrap("tab=bids", "ar");
    const rows = await screen.findAllByTestId("bid-analysis");
    expect(
      await within(within(rows[0]).getByTestId("risk-action")).findByText(
        ar.tenders.failed.no_contract_documents,
      ),
    ).toBeVisible();
  });

  it("the bid analysis and the check show the dropped count too", async () => {
    mockApi();
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([
      run({ kind: "bid_analysis", bid_id: "B", status: "done", unverified_count: 1 }),
    ]);
    wrap("tab=bids");
    const rows = await screen.findAllByTestId("bid-analysis");
    const analysis = within(rows[1]).getByTestId("analysis-action");
    expect(await within(analysis).findByTestId("unverified")).toHaveTextContent(
      "1 finding dropped by the checking pass",
    );
  });
});

describe("clarifications", () => {
  const draft = {
    run_id: "rc",
    en: "1. Confirm the dewatering is included.",
    ar: "١. أكدوا أن نزح المياه مشمول.",
    model: "claude-opus-5-5",
    drafted_at: "2026-11-30T08:05:00Z",
  };

  it("queues a draft for the bid", async () => {
    mockApi();
    const start = vi
      .spyOn(tendersApi, "runClarifications")
      .mockResolvedValue(run({ kind: "bid_clarifications", bid_id: "B", id: "r9" }));
    wrap("tab=bids");
    const rows = await screen.findAllByTestId("bid-analysis");
    const action = within(rows[1]).getByTestId("clarifications-action");
    fireEvent.click(await within(action).findByRole("button", { name: D.clarifications.run }));
    expect(start).toHaveBeenCalledWith("B");
    expect(await within(action).findByText(D.clarifications.queued)).toBeVisible();
  });

  it("shows the draft in English or Arabic, and copies the shown one", async () => {
    mockApi();
    vi.spyOn(tendersApi, "getClarifications").mockImplementation(async (bidId) =>
      bidId === "A"
        ? clarifications({
            draft,
            run: run({ kind: "bid_clarifications", bid_id: "A", status: "done", id: "rc" }),
          })
        : clarifications(),
    );
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    wrap("tab=bids");

    const box = await screen.findByTestId("clarifications");
    const text = within(box).getByTestId("clarifications-text");
    expect(text).toHaveTextContent(draft.en);
    expect(text).toHaveAttribute("lang", "en");
    expect(text).toHaveAttribute("dir", "ltr");
    expect(box).toHaveTextContent("claude-opus-5-5");

    fireEvent.click(within(box).getByRole("button", { name: D.clarifications.showArabic }));
    expect(within(box).getByTestId("clarifications-text")).toHaveTextContent(draft.ar);
    expect(within(box).getByTestId("clarifications-text")).toHaveAttribute("dir", "rtl");

    fireEvent.click(within(box).getByRole("button", { name: D.clarifications.copy }));
    expect(await within(box).findByText(D.clarifications.copied)).toBeVisible();
    expect(writeText).toHaveBeenCalledWith(draft.ar);
    // Only bid A has a draft.
    expect(screen.getAllByTestId("clarifications")).toHaveLength(1);
  });

  it("a finished draft is read once on opening the tab", async () => {
    mockApi();
    const done = run({ kind: "bid_clarifications", bid_id: "A", status: "done", id: "rc" });
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([done]);
    const get = vi
      .spyOn(tendersApi, "getClarifications")
      .mockImplementation(async (bidId) =>
        bidId === "A" ? clarifications({ draft, run: done }) : clarifications(),
      );
    wrap("tab=bids");
    await screen.findByTestId("clarifications");
    await new Promise((r) => setTimeout(r, 20));
    expect(get.mock.calls.filter(([bidId]) => bidId === "A")).toHaveLength(1);
  });

  it("says to copy by hand where the clipboard is not available", async () => {
    mockApi();
    vi.spyOn(tendersApi, "getClarifications").mockResolvedValue(clarifications({ draft }));
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    wrap("tab=bids");
    const [box] = await screen.findAllByTestId("clarifications");
    fireEvent.click(within(box).getByRole("button", { name: D.clarifications.copy }));
    expect(await within(box).findByText(D.clarifications.copyUnavailable)).toBeVisible();
  });
});

describe("outlier notes", () => {
  it("explain outliers adds the AI note, labelled, with its citations, under the finding", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockApi();
    const runs = vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    const list = vi.spyOn(tendersApi, "listFindings").mockResolvedValue([finding()]);
    const explain = vi
      .spyOn(tendersApi, "explainOutliers")
      .mockResolvedValue(run({ kind: "outlier_explain", id: "ro" }));
    wrap("tab=findings");

    await screen.findByTestId("finding-row");
    expect(screen.queryByTestId("ai-note")).toBeNull();
    const card = screen.getByTestId("explain-outliers");
    fireEvent.click(within(card).getByRole("button", { name: D.outliers.run }));
    expect(explain).toHaveBeenCalledWith("t1");
    expect(await within(card).findByText(D.outliers.queued)).toBeVisible();

    runs.mockResolvedValue([
      run({
        kind: "outlier_explain",
        id: "ro",
        status: "done",
        finished_at: "2026-11-30T08:03:00Z",
      }),
    ]);
    list.mockResolvedValue([
      finding({
        ai_note: "The specification asks for sulphate-resisting cement in this item.",
        ai_note_at: "2026-11-30T08:03:00Z",
        ai_note_citations: [
          {
            document_id: "spec",
            document_title: "Specification Vol 2",
            start_page: 14,
            end_page: 14,
            cited_text: "sulphate-resisting cement",
          },
        ],
      }),
    ]);
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));

    const note = await screen.findByTestId("ai-note");
    expect(note).toHaveTextContent(D.outliers.noteLabel);
    expect(note).toHaveTextContent("sulphate-resisting cement in this item");
    expect(note).toHaveTextContent("p. 14"); // its citation
    // The rule's figures are still there, beside the note.
    expect(within(screen.getByTestId("finding-row")).getByTestId("figures")).toBeVisible();
  });

  it("the levelling tab offers it too", async () => {
    mockApi();
    wrap("tab=levelling");
    const card = await screen.findByTestId("explain-outliers");
    expect(within(card).getByRole("button", { name: D.outliers.run })).toBeEnabled();
  });
});

describe("exposure findings", () => {
  it("the kind filter shows only exposures", async () => {
    mockApi();
    vi.spyOn(tendersApi, "listFindings").mockResolvedValue([
      finding(),
      finding({
        id: "f2",
        kind: "exposure",
        source: "ai",
        title: "Dewatering excluded, but the contract puts it on the contractor",
        figures: null,
      }),
    ]);
    wrap("tab=findings&kind=exposure");
    const rows = await screen.findAllByTestId("finding-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("Dewatering excluded");
    expect(rows[0]).toHaveTextContent(en.tenders.kinds.exposure);
    expect(screen.getByRole("option", { name: en.tenders.kinds.exposure })).toBeInTheDocument();
  });
});

describe("web price signals", () => {
  const signal = (over: Partial<MarketSignalView> = {}): MarketSignalView => ({
    id: "s1",
    material: "Rebar (12 mm)",
    price_text: "SAR 2,650 per tonne",
    url: "https://example.com/rebar",
    title: "Steel prices this week",
    cited_text: "2,650",
    retrieved_at: "2026-11-29T10:00:00Z",
    run_id: "m1",
    source: "web source",
    ...over,
  });
  const marketRun = (over: Partial<MarketRunView> = {}): MarketRunView => ({
    id: "m1",
    status: "done",
    error_code: null,
    materials: ["Rebar (12 mm)"],
    model: "m",
    provider: "anthropic",
    uncited_count: 0,
    invalid_count: 0,
    requested_by: "u1",
    created_at: "2026-11-29T09:59:00Z",
    finished_at: "2026-11-29T10:00:00Z",
    ...over,
  });

  it("lists each price with its link, date and label, and an editor refreshes them", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listMarketSignals").mockResolvedValue({
      signals: [
        signal(),
        signal({ id: "s2", material: "Cement", url: "javascript:alert(1)", title: "Bad link" }),
      ],
      run: marketRun(),
    });
    const refresh = vi.spyOn(tendersApi, "refreshMarketSignals").mockResolvedValue(
      marketRun({
        id: "m2",
        status: "queued",
        finished_at: null,
        created_at: "2026-11-30T09:00:00Z",
      }),
    );
    wrapLibrary();

    const section = await screen.findByTestId("web-signals");
    const rows = await within(section).findAllByTestId("signal-row");
    expect(rows).toHaveLength(2);
    const link = within(rows[0]).getByRole("link", { name: "Steel prices this week" });
    expect(link).toHaveAttribute("href", "https://example.com/rebar");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(rows[0]).toHaveTextContent("SAR 2,650 per tonne");
    expect(within(rows[0]).getByText(D.web.label)).toBeVisible();
    // The day it was read, in both calendars.
    const time = within(rows[0]).getByText(/29 Nov 2026 \(\d+ .+ 14\d\d\)/);
    expect(time.tagName).toBe("TIME");
    // Only a web page is a link.
    expect(within(rows[1]).queryByRole("link")).toBeNull();
    expect(rows[1]).toHaveTextContent("Bad link");

    fireEvent.click(within(section).getByRole("button", { name: D.web.refresh }));
    await waitFor(() => expect(refresh).toHaveBeenCalledWith(undefined));
    expect(await within(section).findByText(D.web.queued)).toBeVisible();
    expect(within(section).getByRole("button", { name: D.web.refresh })).toBeDisabled();
  });

  it("a provider that can't search the web says so", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listMarketSignals").mockResolvedValue({
      signals: [],
      run: marketRun({ status: "failed", error_code: "not_supported" }),
    });
    wrapLibrary();
    const section = await screen.findByTestId("web-signals");
    expect(await within(section).findByText(en.tenders.failed.not_supported)).toBeVisible();
    expect(within(section).getByText(D.web.none)).toBeVisible();
  });

  it("links only to http(s) pages", () => {
    expect(safeHref("https://example.com/a")).toBe("https://example.com/a");
    expect(safeHref("http://example.com/")).toBe("http://example.com/");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,hi")).toBeNull();
    expect(safeHref("not a url")).toBeNull();
  });
});

describe("estimates", () => {
  it("each AI button on the bids tab shows its cost", async () => {
    mockApi();
    wrap("tab=bids");
    const rows = await screen.findAllByTestId("bid-analysis");
    const row = rows[0];
    await waitFor(() => expect(within(row).getAllByTestId("estimate")).toHaveLength(3));
    expect(
      within(within(row).getByTestId("analysis-action")).getByTestId("estimate"),
    ).toHaveTextContent("≈ $0.40");
    expect(
      within(within(row).getByTestId("risk-action")).getByTestId("estimate"),
    ).toHaveTextContent("≈ $0.80");
    expect(
      within(within(row).getByTestId("clarifications-action")).getByTestId("estimate"),
    ).toHaveTextContent("≈ $0.06");
  });

  it("the check, explain outliers and recommendation buttons show theirs", async () => {
    mockApi();
    const view = wrap("tab=documents");
    expect(await screen.findByTestId("estimate")).toHaveTextContent("≈ $1.23");
    view.unmount();

    wrap("tab=findings");
    const card = await screen.findByTestId("explain-outliers");
    expect(await within(card).findByTestId("estimate")).toHaveTextContent("≈ $0.30");
  });

  it("the recommendation draft shows its cost", async () => {
    mockApi();
    wrap("tab=recommendation");
    expect(await screen.findByTestId("estimate")).toHaveTextContent("≈ $0.20");
  });

  it("the web refresh shows its cost, with no tender named", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listMarketSignals").mockResolvedValue({ signals: [], run: null });
    const est = vi.spyOn(tendersApi, "getAiEstimate");
    const market = vi.spyOn(tendersApi, "getMarketSignalsEstimate").mockResolvedValue({
      kinds: { market_signals: estimate().kinds.market_signals },
      label: "estimate",
    });
    wrapLibrary();
    const section = await screen.findByTestId("web-signals");
    expect(within(section).getByRole("button", { name: D.web.refresh })).toBeVisible();
    expect(await within(section).findByTestId("estimate")).toHaveTextContent("≈ $0.50");
    expect(market).toHaveBeenCalledTimes(1);
    expect(est).not.toHaveBeenCalled();
  });

  it("a reader sees no AI buttons, so no estimate is read", async () => {
    who.roles = ["viewer"];
    mockApi();
    const est = vi.spyOn(tendersApi, "getAiEstimate");
    const market = vi.spyOn(tendersApi, "getMarketSignalsEstimate");
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listMarketSignals").mockResolvedValue({ signals: [], run: null });
    const bids = wrap("tab=bids");
    await screen.findAllByTestId("bid-analysis");
    bids.unmount();
    const findings = wrap("tab=findings");
    await screen.findByTestId("explain-outliers");
    findings.unmount();
    wrapLibrary();
    await screen.findByTestId("web-signals");
    await new Promise((r) => setTimeout(r, 0));
    expect(est).not.toHaveBeenCalled();
    expect(market).not.toHaveBeenCalled();
  });
});

describe("a decided tender", () => {
  const awarded = () => tender({ status: "awarded", awarded_bidder_id: "bA" });

  it("offers no risk check, clarifications or explanation, but keeps a draft readable", async () => {
    mockApi(awarded());
    vi.spyOn(tendersApi, "getClarifications").mockResolvedValue(
      clarifications({
        draft: {
          run_id: "rc",
          en: "Questions",
          ar: "أسئلة",
          model: null,
          drafted_at: null,
        },
      }),
    );
    const view = wrap("tab=bids");
    const rows = await screen.findAllByTestId("bid-analysis");
    expect(within(rows[0]).queryByRole("button", { name: D.risk.run })).toBeNull();
    expect(within(rows[0]).queryByRole("button", { name: D.clarifications.run })).toBeNull();
    expect((await screen.findAllByTestId("clarifications-text"))[0]).toHaveTextContent("Questions");
    view.unmount();

    const est = vi.spyOn(tendersApi, "getAiEstimate").mockClear();
    const findings = wrap("tab=findings");
    const card = await screen.findByTestId("explain-outliers");
    expect(within(card).queryByRole("button", { name: D.outliers.run })).toBeNull();
    await new Promise((r) => setTimeout(r, 0));
    expect(est).not.toHaveBeenCalled(); // the hidden button's cost is not read
    findings.unmount();

    const levelling = wrap("tab=levelling");
    const card2 = await screen.findByTestId("explain-outliers");
    expect(within(card2).queryByRole("button", { name: D.outliers.run })).toBeNull();
    levelling.unmount();
  });

  it("the agent still takes messages", async () => {
    mockApi(awarded());
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([]);
    wrap("tab=agent");
    expect(await screen.findByRole("button", { name: en.tenders.agent.send })).toBeInTheDocument();
  });
});

describe("the new words", () => {
  it("every run failure code has its sentence in both languages", () => {
    for (const code of RUN_FAILURE_CODES) {
      expect(en.tenders.failed, code).toHaveProperty(code);
      expect(ar.tenders.failed, code).toHaveProperty(code);
    }
    for (const code of [
      "not_supported",
      "draft_rejected",
      "verify_failed",
      "no_contract_documents",
      "no_outliers",
    ]) {
      expect(RUN_FAILURE_CODES as readonly string[]).toContain(code);
    }
  });

  it("no_text_layer now blames the provider, not the scan", () => {
    expect(en.tenders.failed.no_text_layer).toMatch(/can't read scanned pages/);
    expect(en.tenders.errors.no_text_layer).toMatch(/can't read scanned pages/);
  });
});
