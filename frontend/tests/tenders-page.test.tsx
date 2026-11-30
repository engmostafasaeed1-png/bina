import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import TendersPage from "@/app/[locale]/(portal)/projects/[id]/tenders/page";
import { resetGuideCache } from "@/lib/guide-state";
import { launchModules } from "@/lib/launchpad";
import { buildProjectTools, toolShown } from "@/lib/nav";
import {
  RUN_POLL_MS,
  tendersApi,
  type BidderView,
  type FindingView,
  type RunView,
  type TenderSummary,
  type TenderView,
} from "@/lib/tenders-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/tenders",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

/** An access token whose payload gives the contracts manager role (the editor of tenders). */
const TOKEN = `x.${btoa(JSON.stringify({ realm_access: { roles: ["contracts_manager"] } }))}.y`;
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => TOKEN),
  signIn: vi.fn(async () => {}),
}));

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(ui: React.ReactElement, query = "", locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<Suspense fallback={null}>{ui}</Suspense>)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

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
  item_count: 0,
  documents: [],
  bidders: [],
  ...over,
});

const bidder = (over: Partial<BidderView> = {}): BidderView => ({
  id: "b1",
  tender_id: "t1",
  name: "Al-Bina Co",
  technical_score: null,
  created_at: "2026-11-21T08:00:00Z",
  bid: null,
  ...over,
});

const run = (over: Partial<RunView> = {}): RunView => ({
  id: "r1",
  tender_id: "t1",
  bid_id: null,
  kind: "tender_check",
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
  bid_id: null,
  boq_item_id: null,
  kind: "gap",
  severity: "high",
  source: "ai",
  title: "No liquidated damages rate",
  detail: "The conditions name delay damages but give no rate.",
  figures: null,
  citations: [
    {
      document_id: "d1",
      document_title: "Specification",
      start_page: 4,
      end_page: 4,
      cited_text: "Delay damages shall apply.",
    },
  ],
  status: "open",
  decided_by: null,
  decided_at: null,
  created_at: "2026-11-30T08:01:00Z",
  ai_note: null,
  ai_note_citations: null,
  ai_note_at: null,
  ...over,
});

function mockTender(view: TenderView) {
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(view);
  vi.spyOn(tendersApi, "getBoq").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listDocuments").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listFindings").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
  vi.spyOn(tendersApi, "getLevelling").mockResolvedValue({
    tender_id: view.id,
    currency: view.currency,
    commercial_weight: view.commercial_weight,
    rank_basis: view.rank_basis,
    bids: [],
    items: [],
    totals: {},
    sections: [],
    scores: {},
    bid_flags: {},
    ranking_checks: {},
    open_findings: 0,
  });
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("tenders in the menu and on Home", () => {
  it("the tenders tool appears only with the tender module", () => {
    const t = (key: string) => key;
    const keys = (ent: Parameters<typeof buildProjectTools>[3]) =>
      buildProjectTools(t, "p1", undefined, ent).map((i) => i.key);
    const off = entitlements({}, { tender_analysis: { licensed: false, readable: false } });

    expect(keys(entitlements())).toContain("tenders");
    expect(toolShown("tenders", entitlements())).toBe(true);
    expect(keys(off)).not.toContain("tenders");
    expect(toolShown("tenders", off)).toBe(false);
    expect(keys(null)).not.toContain("tenders");
    // Dropped from the licence but its data kept readable: still shown.
    expect(
      keys(entitlements({}, { tender_analysis: { licensed: false, readable: true } })),
    ).toContain("tenders");

    const tile = (ent: Parameters<typeof launchModules>[0]) =>
      launchModules(ent).find((m) => m.module.key === "tenders");
    expect(tile(entitlements())?.access).toBe("open");
    expect(tile(off)?.access).toBe("locked");
    expect(tile(entitlements())?.module.functions.map((f) => f.key)).toEqual([
      "all",
      "findings",
      "library",
    ]);
  });
});

describe("the tenders list", () => {
  it("lists the tenders with status cards, and a row opens the tender", async () => {
    const rows: TenderSummary[] = [
      {
        id: "t1",
        project_id: "p1",
        title: "Main works tender",
        status: "evaluating",
        currency: "SAR",
        bidder_count: 3,
        item_count: 120,
        created_at: "2026-11-20T08:00:00Z",
        updated_at: "2026-11-20T08:00:00Z",
      },
      {
        id: "t2",
        project_id: "p1",
        title: "MEP package",
        status: "draft",
        currency: "SAR",
        bidder_count: 0,
        item_count: 0,
        created_at: "2026-11-25T08:00:00Z",
        updated_at: "2026-11-25T08:00:00Z",
      },
    ];
    vi.spyOn(tendersApi, "listTenders").mockResolvedValue(rows);
    wrap(<TendersPage params={params({ id: "p1" })} />, "tab=findings");

    const table = await screen.findByRole("table", { name: en.tenders.list.caption });
    const link = within(table).getByRole("link", { name: "Main works tender" });
    // The launchpad's "findings to review" opens each tender on its Findings tab.
    expect(link).toHaveAttribute("href", "/projects/p1/tenders/t1?tab=findings");
    const cards = screen.getByRole("region", { name: en.tenders.list.summaryLabel });
    expect(
      within(cards).getByRole("button", { name: new RegExp(en.tenders.status.evaluating) }),
    ).toHaveTextContent("1");
    expect(screen.getByRole("heading", { name: en.tenders.create.heading })).toBeVisible();
  });
});

describe("the tenders pitch", () => {
  const POINTS = [
    "Check your tender package before you issue it",
    "Arabic and English bills of quantities",
  ];

  it("the empty list and the screen guide lead with the pre-issue check and the bilingual BOQ", async () => {
    // A first visit: the guide is open (the test setup folds every guide).
    window.localStorage.removeItem("manara.guides.folded");
    resetGuideCache();
    vi.spyOn(tendersApi, "listTenders").mockResolvedValue([]);
    wrap(<TendersPage params={params({ id: "p1" })} />);

    const empty = await screen.findByTestId("tenders-empty");
    const points = within(empty).getAllByRole("listitem");
    expect(points.map((p) => within(p).getByRole("heading").textContent)).toEqual(POINTS);
    expect(points[0]).toHaveTextContent(en.tenders.list.pitch.checkBody);
    expect(points[1]).toHaveTextContent(en.tenders.list.pitch.bilingualBody);
    expect(empty).toHaveTextContent(en.tenders.list.emptyBody);

    const guide = screen.getByRole("region", { name: en.guide.heading });
    const steps = guide.querySelectorAll("ol > li");
    expect(steps[0]).toHaveTextContent(POINTS[0]);
    expect(steps[1]).toHaveTextContent(POINTS[1]);
  });

  it("speaks Arabic", async () => {
    vi.spyOn(tendersApi, "listTenders").mockResolvedValue([]);
    wrap(<TendersPage params={params({ id: "p1" })} />, "", "ar");
    const empty = await screen.findByTestId("tenders-empty");
    const headings = within(empty)
      .getAllByRole("heading", { level: 3 })
      .map((h) => h.textContent);
    expect(headings).toEqual([ar.tenders.list.pitch.check, ar.tenders.list.pitch.bilingual]);
    expect(ar.guide.tenders.s1).toBe(ar.tenders.list.pitch.check);
    expect(ar.guide.tenders.s2).toBe(ar.tenders.list.pitch.bilingual);
  });
});

describe("the tender page", () => {
  it("has the seven tabs", async () => {
    mockTender(tender());
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=levelling");
    const nav = await screen.findByRole("navigation", { name: en.tenders.page.tabsLabel });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((a) => a.getAttribute("href")),
    ).toEqual(
      ["documents", "boq", "bids", "levelling", "findings", "recommendation", "assistant"].map(
        (k) => `/projects/p1/tenders/t1?tab=${k}`,
      ),
    );
    expect(
      await screen.findByRole("heading", { name: en.tenders.levelling.heading }),
    ).toBeVisible();
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual([
      "Main works tender",
    ]);
  });

  it("the BOQ import report shows skipped rows", async () => {
    mockTender(tender());
    const importBoq = vi.spyOn(tendersApi, "importBoq").mockResolvedValue({
      imported: 2,
      sections: ["Earthworks"],
      skipped: 3,
      header_row: 4,
      warnings: [{ code: "quantity_not_number", row: 9, text: "(English fallback)" }],
    });
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=boq");

    const input = await screen.findByLabelText(en.tenders.boq.file);
    const file = new File(["Item,Description"], "boq.csv", { type: "text/csv" });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: en.tenders.boq.upload }));

    const report = await screen.findByRole("region", { name: en.tenders.boq.reportHeading });
    expect(importBoq).toHaveBeenCalledWith("t1", file);
    expect(report).toHaveTextContent("3 rows skipped");
    expect(report).toHaveTextContent("2 items imported");
    expect(report).toHaveTextContent("Earthworks");
    expect(report).toHaveTextContent("Row 9: the quantity is not a number.");
  });

  it("a bid import lists unmatched rows", async () => {
    mockTender(tender({ item_count: 5, bidders: [bidder()] }));
    const importBid = vi.spyOn(tendersApi, "importBid").mockResolvedValue({
      bid_id: "bid1",
      matched: 4,
      matched_by_ref: 3,
      matched_by_description: 1,
      unpriced_items: 1,
      unmatched_rows: [
        {
          row: 12,
          ref: "9.9",
          description: "Extra scaffolding",
          rate: "10.00",
          amount: "100.00",
          reason: "no_match",
        },
      ],
      stated_total: "1500.00",
      skipped: 0,
      warnings: [],
    });
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=bids");

    const input = await screen.findByLabelText(en.tenders.bids.file);
    const file = new File(["Item,Description,Rate"], "priced.csv", { type: "text/csv" });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: en.tenders.bids.upload }));

    const unmatched = await screen.findByRole("table", { name: en.tenders.bids.unmatchedCaption });
    expect(importBid).toHaveBeenCalledWith("b1", file, {
      letterDocumentId: null,
      submittedOn: null,
    });
    const row = within(unmatched).getByText("Extra scaffolding").closest("tr")!;
    expect(row).toHaveTextContent("12");
    expect(row).toHaveTextContent("9.9");
    expect(row).toHaveTextContent(en.tenders.bids.reasons.no_match);
    expect(screen.getByText(/4 rows matched/)).toBeVisible();
  });

  it("run check shows queued then findings", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockTender(
      tender({ documents: [{ document_id: "d1", title: "Specification", role: "specification" }] }),
    );
    const runs = vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    const findings = vi.spyOn(tendersApi, "listFindings").mockResolvedValue([]);
    const check = vi.spyOn(tendersApi, "runCheck").mockResolvedValue(run());
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=documents");

    expect(await screen.findByText(en.tenders.check.never)).toBeVisible();
    fireEvent.click(await screen.findByRole("button", { name: en.tenders.check.run }));
    expect(await screen.findByText(en.tenders.check.queued)).toBeVisible();
    expect(check).toHaveBeenCalledWith("t1");
    expect(screen.getByRole("button", { name: en.tenders.check.run })).toBeDisabled();

    runs.mockResolvedValue([run({ status: "done", finished_at: "2026-11-30T08:02:00Z" })]);
    findings.mockResolvedValue([finding()]);
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));

    expect(await screen.findByText("No liquidated damages rate")).toBeVisible();
    expect(screen.queryByText(en.tenders.check.queued)).toBeNull();
    expect(screen.getByText(en.tenders.kinds.gap)).toBeVisible();
    expect(screen.getByRole("button", { name: en.tenders.check.run })).toBeEnabled();
  });
});

describe("the tenders words", () => {
  const leaves = (o: object, prefix = ""): [string, string][] =>
    Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" && v !== null
        ? leaves(v as object, `${prefix}${k}.`)
        : [[`${prefix}${k}`, String(v)] as [string, string]],
    );

  it("tenders words exist in both languages", () => {
    const enKeys = leaves(en.tenders)
      .map(([k]) => k)
      .sort();
    const arKeys = leaves(ar.tenders)
      .map(([k]) => k)
      .sort();
    expect(arKeys).toEqual(enKeys);
    expect(enKeys.length).toBeGreaterThan(50);
    // Real Arabic, not English left in place.
    for (const [key, text] of leaves(ar.tenders)) {
      expect(text, key).toMatch(/[؀-ۿ]/);
    }
    expect(ar.nav.tools.tenders).toMatch(/[؀-ۿ]/);
    expect(en.nav.tools.tenders).toBe("Tenders");
    for (const locale of [en, ar]) {
      expect(locale.home.modules.tenders.name).toBeTruthy();
      expect(Object.keys(locale.home.functions.tenders).sort()).toEqual([
        "all",
        "findings",
        "library",
      ]);
    }
  });
});
