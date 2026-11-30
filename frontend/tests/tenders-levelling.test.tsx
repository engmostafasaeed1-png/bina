import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import {
  mergeRuns,
  POLL_FAILURE_LIMIT,
  RUN_POLL_MS,
  tendersApi,
  worstFlag,
  type BidderView,
  type Flag,
  type FindingView,
  type LevellingItem,
  type LevellingView,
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

/** An access token whose payload gives the contracts manager role (the editor of tenders). */
const TOKEN = `x.${btoa(JSON.stringify({ realm_access: { roles: ["contracts_manager"] } }))}.y`;
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => TOKEN),
  signIn: vi.fn(async () => {}),
}));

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

const flag = (over: Partial<Flag> = {}): Flag => ({
  finding_id: `f-${Math.random()}`,
  kind: "outlier_bidders",
  severity: "medium",
  source: "rule",
  status: "open",
  ...over,
});

const item = (over: Partial<LevellingItem> = {}): LevellingItem => ({
  id: "i1",
  seq: 1,
  ref: "1.1",
  section: "Earthworks",
  description: "Excavation",
  unit: "m3",
  quantity: "100",
  rates: {
    A: { rate: "10.00", amount: "1000.00", corrected_amount: "1000.00", note: null },
    B: { rate: "25.00", amount: "2400.00", corrected_amount: "2500.00", note: null },
  },
  median: "17.50",
  benchmark: { rate: "12.00", source: "market", as_of: "2026-10-01", library_item_id: "L1" },
  flags: {},
  plugs: {},
  ...over,
});

const levelling = (over: Partial<LevellingView> = {}): LevellingView => ({
  tender_id: "t1",
  currency: "SAR",
  commercial_weight: "70",
  rank_basis: "corrected",
  bids: [
    { bid_id: "A", bidder_id: "bA", name: "Alpha Co", technical_score: "60" },
    { bid_id: "B", bidder_id: "bB", name: "Beta Co", technical_score: "90" },
  ],
  items: [item()],
  totals: {
    A: { stated: "1000.00", computed: "1000.00", corrected: "1000.00", normalised: "1000.00" },
    B: { stated: "2400.00", computed: "2400.00", corrected: "2500.00", normalised: "2500.00" },
  },
  sections: [
    {
      section: "Earthworks",
      first_seq: 1,
      median: "1750.00",
      totals: { A: "1000.00", B: "2500.00" },
      index: { A: "0.5714", B: "1.4286" },
    },
  ],
  scores: {
    A: {
      commercial: "100",
      technical: "60",
      overall: "88",
      rank: 2,
      commercial_corrected: "100",
      commercial_normalised: "100",
    },
    B: {
      commercial: "40",
      technical: "90",
      overall: "55",
      rank: 1,
      commercial_corrected: "40",
      commercial_normalised: "40",
    },
  },
  bid_flags: {},
  ranking_checks: {},
  open_findings: 0,
  ...over,
});

/** Alpha Co flagged unbalanced: second now, first if priced at the median section totals. */
const unbalancedTable = (changed = true) =>
  levelling({
    bid_flags: { A: [flag({ finding_id: "fu", kind: "unbalanced" })] },
    ranking_checks: {
      A: {
        finding_id: "fu",
        bidder_id: "bA",
        rank_now: 2,
        rank_at_median: changed ? 1 : 2,
        changed,
        total_now: "1000.0000",
        total_at_median: changed ? "900.5000" : "1250.5000",
      },
    },
  });

const run = (over: Partial<RunView> = {}): RunView => ({
  id: "r1",
  tender_id: "t1",
  bid_id: null,
  kind: "tender_recommendation",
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
  boq_item_id: "i1",
  kind: "outlier_bidders",
  severity: "high",
  source: "rule",
  title: "Beta Co: rate for item 1.1 is 43% above the bidders' median",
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

function mockApi(view: TenderView = tender(), table: LevellingView = levelling()) {
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(view);
  vi.spyOn(tendersApi, "getBoq").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listDocuments").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listFindings").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
  vi.spyOn(tendersApi, "getLevelling").mockResolvedValue(table);
  vi.spyOn(tendersApi, "getRecommendation").mockResolvedValue({ run: null, draft: null });
  vi.spyOn(tendersApi, "listPlugs").mockResolvedValue([]);
}

const cells = async () => {
  const rows = await screen.findAllByTestId("levelling-row");
  return within(rows[0]).getAllByTestId("rate-cell");
};

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("levelling", () => {
  it("cells take the tone of their worst flag", async () => {
    mockApi(
      tender(),
      levelling({
        items: [
          item({
            flags: {
              A: [flag({ severity: "low" }), flag({ severity: "medium", kind: "arithmetic" })],
              // A dismissed finding no longer colours the cell.
              B: [flag({ severity: "high", status: "dismissed" }), flag({ severity: "low" })],
            },
          }),
          item({
            id: "i2",
            seq: 2,
            ref: "1.2",
            flags: { B: [flag({ severity: "medium" }), flag({ severity: "high" })] },
          }),
        ],
      }),
    );
    wrap("tab=levelling");
    const [a, b] = await cells();
    expect(a).toHaveAttribute("data-flag", "medium");
    expect(a.className).toContain("bg-tint-amber");
    expect(a.className).toContain("text-on-amber");
    expect(b).toHaveAttribute("data-flag", "low");
    expect(b.className).toContain("bg-tint-grey");
    const second = within(screen.getAllByTestId("levelling-row")[1]).getAllByTestId("rate-cell");
    expect(second[1]).toHaveAttribute("data-flag", "high");
    expect(second[1].className).toContain("bg-tint-red");
    expect(second[1].className).toContain("text-on-red");
    // The tooltip gives the figures and the flags.
    expect(b.getAttribute("title")).toContain("25");
    expect(b.getAttribute("title")).toContain(`${en.tenders.levelling.tip.median}: 17.5`);
    expect(b.getAttribute("title")).toContain(`${en.tenders.levelling.tip.corrected}: 2,500`);
    expect(a.getAttribute("title")).toContain(en.tenders.kinds.arithmetic);
    // Totals rows: stated and corrected.
    expect(screen.getAllByTestId("total-corrected")[1]).toHaveTextContent("2,500");
    expect(screen.getAllByTestId("total-stated")[1]).toHaveTextContent("2,400");
    expect(screen.getByTestId("chart-totals")).toBeVisible();
    expect(screen.getByTestId("chart-sections")).toBeVisible();
    expect(screen.getByTestId("chart-findings")).toBeVisible();
  });

  it("ai estimates are labelled and never coloured as flags", async () => {
    const estimate = {
      rate: "30.00",
      source: "ai_estimate" as const,
      as_of: null,
      library_item_id: "L9",
    };
    mockApi(
      tender(),
      levelling({
        items: [
          item({
            benchmark: estimate,
            flags: { A: [flag({ kind: "outlier_benchmark", severity: "high" })] },
          }),
        ],
      }),
    );
    wrap("tab=levelling");
    const [a] = await cells();
    expect(a).not.toHaveAttribute("data-flag");
    expect(a.className).not.toMatch(/bg-tint-/);
    const bench = screen.getByTestId("benchmark-cell");
    expect(bench.className).not.toMatch(/bg-tint-/);
    expect(within(bench).getByTestId("benchmark-source")).toHaveTextContent(
      "AI estimate — not a market price",
    );
    expect(worstFlag([flag({ kind: "outlier_benchmark" })], "ai_estimate")).toBeNull();
  });

  it("ai_estimate shows the fixed label in both languages", async () => {
    expect(en.tenders.benchmark.ai_estimate).toBe("AI estimate — not a market price");
    expect(ar.tenders.benchmark.ai_estimate).toBe("تقدير الذكاء الاصطناعي — ليس سعر سوق");
    mockApi(
      tender(),
      levelling({
        items: [
          item({
            benchmark: {
              rate: "30.00",
              source: "ai_estimate",
              as_of: null,
              library_item_id: "L9",
            },
          }),
        ],
      }),
    );
    wrap("tab=levelling", "ar");
    expect(await screen.findByTestId("benchmark-source")).toHaveTextContent(
      "تقدير الذكاء الاصطناعي — ليس سعر سوق",
    );
  });

  it("the unbalanced flag's tooltip gives the ranking check", async () => {
    mockApi(tender(), unbalancedTable());
    wrap("tab=levelling");
    const flagged = await screen.findByTestId("bid-flag");
    expect(flagged).toHaveTextContent(en.tenders.kinds.unbalanced);
    expect(flagged.getAttribute("title")).toContain(
      "Ranking would change: Alpha Co moves from #2 to #1 if priced at median section rates",
    );
    expect(flagged.getAttribute("title")).toContain("900.5");
  });

  it("run rules replaces the table with the new run", async () => {
    mockApi();
    const runRules = vi
      .spyOn(tendersApi, "runLevelling")
      .mockResolvedValue(levelling({ open_findings: 3 }));
    wrap("tab=levelling");
    // The button is there (disabled) before the table loads: click once it can run.
    const button = await screen.findByRole("button", { name: en.tenders.levelling.run });
    await vi.waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByText("Open findings: 3")).toBeVisible();
    expect(runRules).toHaveBeenCalledWith("t1");
  });
});

describe("findings", () => {
  it("an unbalanced finding shows its ranking check as of the run", async () => {
    mockApi();
    vi.spyOn(tendersApi, "listFindings").mockResolvedValue([
      finding({
        kind: "unbalanced",
        severity: "medium",
        bid_id: "A",
        boq_item_id: null,
        title: "Alpha Co: bid looks front loaded",
        figures: {
          pattern: "front_loaded",
          rerank: {
            bidder_id: "bA",
            rank_now: 2,
            rank_at_median: 1,
            changed: true,
            total_now: "1000.0000",
            total_at_median: "900.5000",
          },
        },
      }),
    ]);
    wrap("tab=findings");
    expect(await screen.findByTestId("figure-rerank")).toHaveTextContent(
      "Would move from #2 to #1 at median section rates (total now 1,000, at median 900.5)",
    );
  });

  it("a rule finding's title is built in the reader's language, never the stored one", async () => {
    mockApi();
    vi.spyOn(tendersApi, "getBoq").mockResolvedValue([
      {
        id: "i1",
        seq: 1,
        ref: "1.1",
        section: "A",
        description: "Concrete",
        unit: "m3",
        quantity: "10",
        library_item_id: null,
      },
    ]);
    vi.spyOn(tendersApi, "listFindings").mockResolvedValue([
      finding(),
      finding({
        id: "f2",
        kind: "arithmetic",
        severity: "high",
        title: "Beta Co: negative price on item 1.1",
        figures: { quantity: "10", rate: "-5", amount: "-50" },
      }),
      finding({
        id: "f3",
        kind: "outlier_benchmark",
        title: "Beta Co: rate for item 1.1 is 30% below the market benchmark",
        figures: { rate: "7", benchmark: "10", deviation_pct: "-30", source: "market" },
      }),
      finding({
        id: "f4",
        kind: "unbalanced",
        severity: "medium",
        boq_item_id: null,
        title: "Beta Co: bid looks back loaded",
        figures: { pattern: "back_loaded" },
      }),
    ]);
    wrap("tab=findings", "ar");
    const titles = async () =>
      (await screen.findAllByTestId("finding-title")).map((p) => p.textContent);
    await vi.waitFor(async () => expect((await titles())[0]).toContain("1.1"));
    const shown = await titles();
    expect(shown).toEqual(
      expect.arrayContaining([
        "Beta Co: سعر سالب في البند 1.1",
        "Beta Co: سعر البند 1.1 أقل من السعر المرجعي (السوق) بنسبة 30٪",
        "Beta Co: يبدو العطاء غير متوازن (تحميل على النهاية)",
      ]),
    );
    expect(shown.find((t) => t?.includes("وسيط المقاولين"))).toContain("أعلى");
    expect(shown.join(" ")).not.toMatch(/rate for item|negative price|looks back loaded/);
  });

  it("dismissing a finding updates its row", async () => {
    mockApi();
    vi.spyOn(tendersApi, "listFindings").mockResolvedValue([
      finding(),
      finding({
        id: "f2",
        bid_id: null,
        boq_item_id: null,
        kind: "gap",
        source: "ai",
        severity: "medium",
        title: "No delay damages rate",
        figures: null,
        citations: [
          {
            document_id: "d1",
            document_title: "Conditions",
            start_page: 4,
            end_page: 4,
            cited_text: "Delay damages shall apply.",
          },
        ],
      }),
    ]);
    const decide = vi
      .spyOn(tendersApi, "decideFinding")
      .mockResolvedValue(
        finding({ status: "dismissed", decided_by: "u1", decided_at: "2026-11-30T09:00:00Z" }),
      );
    wrap("tab=findings");
    const rows = await screen.findAllByTestId("finding-row");
    const row = rows.find((r) => r.textContent?.includes("42.86% above"))!;
    // A rule finding shows its figures; an AI finding its citations.
    expect(within(row).getByTestId("figures")).toHaveTextContent("42.86%");
    const ai = rows.find((r) => r.textContent?.includes("No delay damages rate"))!;
    expect(within(ai).getByText(en.tenders.findings.aiLabel)).toBeVisible();
    expect(within(ai).getByRole("list", { name: en.ask.sources })).toBeVisible();

    fireEvent.click(await within(row).findByRole("button", { name: en.tenders.findings.dismiss }));
    expect(decide).toHaveBeenCalledWith("f1", "dismissed");
    expect(
      await within(row).findByRole("button", { name: en.tenders.findings.reopen }),
    ).toBeVisible();
    expect(row).toHaveTextContent(en.tenders.findingStatus.dismissed);
    expect(within(row).queryByRole("button", { name: en.tenders.findings.dismiss })).toBeNull();
  });
});

describe("recommendation", () => {
  it("ranking follows the scores and award asks to confirm", async () => {
    mockApi();
    const update = vi
      .spyOn(tendersApi, "updateTender")
      .mockResolvedValue(tender({ status: "awarded", awarded_bidder_id: "bB" }));
    wrap("tab=recommendation");
    const ranking = await screen.findByTestId("ranking");
    const names = within(ranking)
      .getAllByTestId("ranking-row")
      .map((r) => within(r).getByRole("rowheader").textContent);
    // Rank 1 (Beta Co) first, as the API ranked them.
    expect(names).toEqual(["Beta Co", "Alpha Co"]);

    fireEvent.click(await screen.findByRole("button", { name: en.tenders.recommendation.award }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Award this tender to Beta Co? This can't be undone.");
    expect(update).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Award to Beta Co" }));
    expect(update).toHaveBeenCalledWith("t1", { status: "awarded", awarded_bidder_id: "bB" });

    expect(await screen.findByTestId("awarded")).toHaveTextContent("Awarded to Beta Co");
    expect(screen.queryByRole("button", { name: en.tenders.recommendation.award })).toBeNull();
    expect(screen.queryByRole("button", { name: en.tenders.recommendation.draft })).toBeNull();
    expect(screen.queryByLabelText(en.tenders.recommendation.weight)).toBeNull();
  });

  it("the recommendation shows when unbalanced pricing would change the ranking", async () => {
    mockApi(tender(), unbalancedTable());
    wrap("tab=recommendation");
    const check = await screen.findByTestId("ranking-check");
    expect(check).toHaveTextContent(en.tenders.rankingCheck.heading);
    expect(check).toHaveTextContent(
      "Ranking would change: Alpha Co moves from #2 to #1 if priced at median section rates",
    );
    expect(check).toHaveTextContent("1,000");
    expect(check).toHaveTextContent("900.5");
    expect(check).not.toHaveTextContent("Ranking holds");
  });

  it("the ranking check says the ranking holds, in Arabic too", async () => {
    mockApi(tender(), unbalancedTable(false));
    const english = wrap("tab=recommendation");
    const check = await screen.findByTestId("ranking-check");
    expect(check).toHaveTextContent("Ranking holds");
    expect(check).not.toHaveTextContent("Ranking would change");
    expect(check).toHaveTextContent("1,250.5");
    english.unmount();

    mockApi(tender(), unbalancedTable());
    wrap("tab=recommendation", "ar");
    expect(await screen.findByTestId("ranking-check")).toHaveTextContent(
      "سيتغير الترتيب: ينتقل Alpha Co من المرتبة 2 إلى المرتبة 1 إذا سُعّر بالأسعار الوسيطة للأقسام",
    );
  });

  it("no ranking check without a bid flagged unbalanced", async () => {
    mockApi();
    wrap("tab=recommendation");
    await screen.findByTestId("ranking");
    expect(screen.queryByTestId("ranking-check")).toBeNull();
  });

  it("saves the weight and scores, then reads the new ranking", async () => {
    mockApi();
    const update = vi.spyOn(tendersApi, "updateTender").mockResolvedValue(tender());
    const bidderUpdate = vi
      .spyOn(tendersApi, "updateBidder")
      .mockResolvedValue(bidder("bA", "Alpha Co", "A"));
    wrap("tab=recommendation");
    const weight = await screen.findByLabelText(en.tenders.recommendation.weight);
    fireEvent.change(weight, { target: { value: "60" } });
    fireEvent.change(screen.getByLabelText("Technical score for Alpha Co"), {
      target: { value: "75" },
    });
    fireEvent.click(screen.getByRole("button", { name: en.tenders.recommendation.save }));
    await screen.findByRole("button", { name: en.tenders.recommendation.save });
    await vi.waitFor(() => expect(tendersApi.getLevelling).toHaveBeenCalledTimes(2));
    expect(update).toHaveBeenCalledWith("t1", { commercial_weight: "60" });
    expect(bidderUpdate).toHaveBeenCalledWith("bA", { technical_score: "75" });
    expect(bidderUpdate).toHaveBeenCalledTimes(1);

    fireEvent.change(weight, { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: en.tenders.recommendation.save }));
    expect(await screen.findByText(en.tenders.recommendation.range)).toBeVisible();
  });

  it("drafts the recommendation, polls the run, and shows both languages", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockApi();
    const runs = vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "runRecommendation").mockResolvedValue(run());
    const rec = vi.spyOn(tendersApi, "getRecommendation");
    wrap("tab=recommendation");

    fireEvent.click(await screen.findByRole("button", { name: en.tenders.recommendation.draft }));
    expect(await screen.findByText(en.tenders.recommendation.queued)).toBeVisible();

    runs.mockResolvedValue([run({ status: "done", finished_at: "2026-11-30T08:02:00Z" })]);
    rec.mockResolvedValue({
      run: run({ status: "done" }),
      draft: {
        run_id: "r1",
        en: "We recommend Beta Co.",
        ar: "نوصي بترسية المناقصة على بيتا.",
        model: "scripted",
        provider: "scripted",
        drafted_at: "2026-11-30T08:02:00Z",
        figures: {},
      },
    });
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    const text = await screen.findByTestId("draft-text");
    expect(text).toHaveTextContent("We recommend Beta Co.");
    expect(text).toHaveAttribute("dir", "ltr");
    fireEvent.click(screen.getByRole("button", { name: en.tenders.recommendation.showArabic }));
    expect(screen.getByTestId("draft-text")).toHaveTextContent("نوصي بترسية المناقصة على بيتا.");
    expect(screen.getByTestId("draft-text")).toHaveAttribute("dir", "rtl");
  });

  it("polling stops on unmount", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockApi();
    const runs = vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([run({ status: "running" })]);
    const view = wrap("tab=recommendation");
    expect(await screen.findByText(en.tenders.recommendation.running)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    const seen = runs.mock.calls.length;
    expect(seen).toBeGreaterThan(1);
    view.unmount();
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS * 5));
    expect(runs.mock.calls.length).toBe(seen);
  });

  it("after five failed polls it stops and says so", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockApi();
    const runs = vi
      .spyOn(tendersApi, "listAiRuns")
      .mockResolvedValueOnce([run({ status: "running" })])
      .mockRejectedValue(new Error("offline"));
    wrap("tab=recommendation");
    expect(await screen.findByText(en.tenders.recommendation.running)).toBeVisible();
    for (let i = 0; i < POLL_FAILURE_LIMIT; i += 1) {
      await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    }
    expect(await screen.findByText(en.tenders.recommendation.stalled)).toBeVisible();
    const seen = runs.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS * 3));
    expect(runs.mock.calls.length).toBe(seen);

    runs.mockResolvedValue([run({ status: "running" })]);
    fireEvent.click(screen.getByRole("button", { name: en.tenders.recommendation.checkAgain }));
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(runs.mock.calls.length).toBeGreaterThan(seen);
    expect(screen.queryByText(en.tenders.recommendation.stalled)).toBeNull();
  });
});

describe("bid analysis", () => {
  it("analyse bid queues the run and shows it going", async () => {
    mockApi();
    const analyse = vi
      .spyOn(tendersApi, "analyseBid")
      .mockResolvedValue(run({ kind: "bid_analysis", bid_id: "A", id: "r2" }));
    wrap("tab=bids");
    const rows = await screen.findAllByTestId("bid-analysis");
    fireEvent.click(
      await within(rows[0]).findByRole("button", { name: en.tenders.analysis.analyse }),
    );
    expect(analyse).toHaveBeenCalledWith("A");
    expect(await within(rows[0]).findByText(en.tenders.analysis.queued)).toBeVisible();
    expect(
      within(rows[0]).getByRole("button", { name: en.tenders.analysis.analyse }),
    ).toBeDisabled();
    expect(within(rows[1]).getByText(en.tenders.analysis.never)).toBeVisible();
  });
});

describe("runs", () => {
  it("a newer run is kept over an older read", () => {
    const started = run({ id: "r2", created_at: "2026-11-30T09:00:00Z" });
    expect(mergeRuns([started], [run({ id: "r1", status: "done" })])).toEqual([started]);
    expect(
      mergeRuns([started], [run({ id: "r2", status: "done", created_at: started.created_at })])[0]
        .status,
    ).toBe("done");
  });
});
