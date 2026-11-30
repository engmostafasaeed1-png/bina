import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import {
  tendersApi,
  type LevellingItem,
  type LevellingView,
  type PlugCell,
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

const token = (role: string) => `x.${btoa(JSON.stringify({ realm_access: { roles: [role] } }))}.y`;
/** The signed-in user's role: the contracts manager edits tenders, a viewer only reads. */
const auth = vi.hoisted(() => ({ role: "contracts_manager" }));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => token(auth.role)),
  signIn: vi.fn(async () => {}),
}));

const L = en.tenders.levelling;
const R = en.tenders.recommendation;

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
  bidders: [],
  ...over,
});

const plugCell = (over: Partial<PlugCell> = {}): PlugCell => ({
  id: "p1",
  rate: "17.5",
  basis: "median",
  note: null,
  amount: "1750",
  created_by: "user-1",
  created_at: "2026-11-30T09:00:00Z",
  ...over,
});

/** Beta Co left item 1.1 unpriced: a missing rate. */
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
    B: { rate: null, amount: null, corrected_amount: null, note: null },
  },
  median: "17.50",
  benchmark: { rate: "12.00", source: "market", as_of: "2026-10-01", library_item_id: "L1" },
  flags: {},
  plugs: {},
  ...over,
});

const score = (commercial: string, rank: number, normalised = commercial) => ({
  commercial,
  technical: null,
  overall: null,
  rank,
  commercial_corrected: commercial,
  commercial_normalised: normalised,
});

const levelling = (over: Partial<LevellingView> = {}): LevellingView => ({
  tender_id: "t1",
  currency: "SAR",
  commercial_weight: "70",
  rank_basis: "corrected",
  bids: [
    { bid_id: "A", bidder_id: "bA", name: "Alpha Co", technical_score: null },
    { bid_id: "B", bidder_id: "bB", name: "Beta Co", technical_score: null },
  ],
  items: [item()],
  totals: {
    A: { stated: null, computed: "1000.00", corrected: "1000.00", normalised: "1000.00" },
    B: { stated: null, computed: null, corrected: "800.00", normalised: "800.00" },
  },
  sections: [],
  scores: { A: score("80", 2), B: score("100", 1) },
  bid_flags: {},
  ranking_checks: {},
  open_findings: 1,
  ...over,
});

/** The table once Beta Co's missing rate is plugged from the median (17.5 x 100). */
const plugged = levelling({
  items: [item({ plugs: { B: plugCell() } })],
  totals: {
    A: { stated: null, computed: "1000.00", corrected: "1000.00", normalised: "1000.00" },
    B: { stated: null, computed: null, corrected: "800.00", normalised: "2550.00" },
  },
  scores: { A: score("80", 2, "100"), B: score("100", 1, "39.22") },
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

const betaCell = async () => {
  const [row] = await screen.findAllByTestId("levelling-row");
  return within(row).getAllByTestId("rate-cell")[1];
};

afterEach(() => {
  auth.role = "contracts_manager";
  vi.restoreAllMocks();
});

describe("plugging a missing rate", () => {
  it("an older answer never replaces a newer one", async () => {
    mockApi(tender(), plugged);
    // "Run rules" answers late, after the plug removal that was asked for later.
    let answerRun: (view: LevellingView) => void = () => {};
    vi.spyOn(tendersApi, "runLevelling").mockReturnValue(
      new Promise<LevellingView>((resolve) => {
        answerRun = resolve;
      }),
    );
    vi.spyOn(tendersApi, "removePlug").mockResolvedValue(levelling({ open_findings: 5 }));
    wrap("tab=levelling");
    const run = await screen.findByRole("button", { name: L.run });
    await vi.waitFor(() => expect(run).toBeEnabled());
    fireEvent.click(run);
    fireEvent.click(
      await screen.findByRole("button", { name: "Remove the plug on Beta Co's rate for item 1.1" }),
    );
    expect(await screen.findByText("Open findings: 5")).toBeVisible();

    await act(async () => answerRun(levelling({ open_findings: 3 })));
    expect(screen.getByText("Open findings: 5")).toBeVisible();
    expect(screen.queryByText("Open findings: 3")).toBeNull();
  });

  it("plugs a cell from the median and removes the plug", async () => {
    mockApi();
    const add = vi.spyOn(tendersApi, "addPlug").mockResolvedValue(plugged);
    const remove = vi.spyOn(tendersApi, "removePlug").mockResolvedValue(levelling());
    wrap("tab=levelling");

    // Only the missing cell offers a plug.
    const plug = await screen.findByRole("button", {
      name: "Plug the missing rate of Beta Co for item 1.1",
    });
    expect(screen.getAllByRole("button", { name: /Plug the missing rate/ })).toHaveLength(1);
    fireEvent.click(plug);
    const form = screen.getByTestId("plug-form");
    // The median is chosen first; the server works out its rate (none is sent).
    expect(within(form).getByLabelText(/Bidders' median/)).toBeChecked();
    fireEvent.click(within(form).getByRole("button", { name: L.plug.save }));
    expect(add).toHaveBeenCalledWith("t1", { bid_id: "B", boq_item_id: "i1", basis: "median" });

    // The plug shows in italics, marked plugged, never as the bid's own rate.
    const shown = await screen.findByTestId("plugged-rate");
    expect(shown).toHaveTextContent("17.5");
    expect(shown).toHaveTextContent("plugged · Bidders' median");
    expect(shown.querySelector(".italic")).toHaveTextContent("17.5");
    const cell = await betaCell();
    expect(cell).toHaveAttribute("data-plugged", "median");
    expect(cell.getAttribute("title")).toContain("Plugged rate (Bidders' median), not the bid's");
    expect(cell.getAttribute("title")).toContain(`${L.tip.rate}: ${L.tip.none}`);
    expect(screen.queryByTestId("plug-form")).toBeNull();

    fireEvent.click(
      screen.getByRole("button", { name: "Remove the plug on Beta Co's rate for item 1.1" }),
    );
    expect(remove).toHaveBeenCalledWith("p1");
    await vi.waitFor(() => expect(screen.queryByTestId("plugged-rate")).toBeNull());
    expect(await betaCell()).not.toHaveAttribute("data-plugged");
  });

  it("a typed rate needs a note", async () => {
    mockApi();
    const add = vi.spyOn(tendersApi, "addPlug").mockResolvedValue(
      levelling({
        items: [item({ plugs: { B: plugCell({ basis: "manual", rate: "20", note: "Quote" }) } })],
      }),
    );
    wrap("tab=levelling");
    fireEvent.click(await screen.findByRole("button", { name: /Plug the missing rate/ }));
    const form = screen.getByTestId("plug-form");
    fireEvent.click(within(form).getByLabelText(/Typed rate/));
    fireEvent.change(within(form).getByLabelText(L.plug.rate), { target: { value: "20" } });
    fireEvent.click(within(form).getByRole("button", { name: L.plug.save }));
    expect(within(form).getByRole("alert")).toHaveTextContent(L.plug.invalid);
    expect(add).not.toHaveBeenCalled();

    fireEvent.change(within(form).getByLabelText(L.plug.note), {
      target: { value: "Supplier quote" },
    });
    fireEvent.click(within(form).getByRole("button", { name: L.plug.save }));
    expect(add).toHaveBeenCalledWith("t1", {
      bid_id: "B",
      boq_item_id: "i1",
      basis: "manual",
      rate: "20",
      note: "Supplier quote",
    });
    expect((await betaCell()).getAttribute("title")).toContain(`${L.tip.plugNote}: Quote`);
  });

  it("shows the normalised total row beside the corrected total", async () => {
    mockApi(tender(), plugged);
    wrap("tab=levelling");
    const normalised = await screen.findAllByTestId("total-normalised");
    expect(normalised[1]).toHaveTextContent("2,550");
    expect(screen.getAllByTestId("total-corrected")[1]).toHaveTextContent("800");
    expect(screen.getByRole("rowheader", { name: /Normalised total/ })).toBeVisible();
  });

  it("a non-editor sees the plug but no plug or remove action", async () => {
    auth.role = "viewer";
    mockApi(tender(), plugged);
    wrap("tab=levelling");
    expect(await screen.findByTestId("plugged-rate")).toBeVisible();
    expect(screen.queryByRole("button", { name: /Plug the missing rate/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove the plug/ })).toBeNull();
    expect(screen.queryByText(L.plug.action)).toBeNull();
    expect(screen.queryByText(L.plug.remove)).toBeNull();
  });
});

describe("plug history and decided tenders", () => {
  it("lists who plugged and removed what, with both calendars, for every reader", async () => {
    auth.role = "viewer";
    mockApi(tender(), plugged);
    const { noticesApi } = await import("@/lib/notices-api");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([
      { user_id: "user-2", name: "Huda Al-Harbi", email: "huda@example.com", roles: [] },
    ]);
    const list = vi.spyOn(tendersApi, "listPlugs").mockResolvedValue([
      {
        id: "p0",
        tender_id: "t1",
        bid_id: "B",
        boq_item_id: "i1",
        rate: "20",
        basis: "manual",
        note: "Supplier quote",
        created_by: "user-1",
        created_at: "2026-11-29T09:00:00Z",
        removed_at: "2026-11-30T08:00:00Z",
        removed_by: "system",
      },
      {
        id: "p1",
        tender_id: "t1",
        bid_id: "B",
        boq_item_id: "i1",
        rate: "17.5",
        basis: "median",
        note: null,
        created_by: "user-2",
        created_at: "2026-11-30T09:00:00Z",
        removed_at: null,
        removed_by: null,
      },
    ]);
    wrap("tab=levelling");
    const entries = await screen.findAllByTestId("plug-history-entry");
    expect(list).toHaveBeenCalledWith("t1");
    // Newest first; people by their directory name, never an id or email.
    await waitFor(() =>
      expect(entries[0]).toHaveTextContent(
        "Huda Al-Harbi plugged Beta Co's rate for item 1.1 at 17.5 (Bidders' median)",
      ),
    );
    expect(entries[0]).not.toHaveTextContent("Removed by");
    // Not in the directory: a colleague, not the id.
    expect(entries[1]).toHaveTextContent(
      `${L.history.someone} plugged Beta Co's rate for item 1.1 at 20`,
    );
    const history = screen.getByTestId("plug-history").textContent ?? "";
    expect(history).not.toMatch(/user-1|user-2|@example\.com/);
    expect(entries[1]).toHaveTextContent("Supplier quote");
    expect(entries[1]).toHaveTextContent(`Removed by ${L.history.system}`);
    // Gregorian with the Hijri date beside it.
    expect(entries[1].textContent).toMatch(/2026/);
    expect(entries[1].textContent).toMatch(/14\d\d/);
  });

  it("says when nothing was plugged", async () => {
    mockApi();
    wrap("tab=levelling");
    expect(await screen.findByText(L.history.empty)).toBeVisible();
  });

  it("an awarded tender offers no plug, remove or run action", async () => {
    mockApi(tender({ status: "awarded", awarded_bidder_id: "bA" }), plugged);
    wrap("tab=levelling");
    expect(await screen.findByTestId("plugged-rate")).toBeVisible();
    // Still an editor, but a decided tender's levelling is final.
    expect(screen.queryByRole("button", { name: L.run })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove the plug/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Plug the missing rate/ })).toBeNull();
  });
});

describe("the missing-rate finding", () => {
  it("stays, and shows the plug in its figures", async () => {
    mockApi(tender(), plugged);
    vi.spyOn(tendersApi, "listFindings").mockResolvedValue([
      {
        id: "f1",
        tender_id: "t1",
        bid_id: "B",
        boq_item_id: "i1",
        kind: "missing_rate",
        severity: "medium",
        source: "rule",
        title: "Beta Co: no rate for item 1.1",
        detail: null,
        figures: {
          quantity: "100",
          unit: "m3",
          note: null,
          plugged: { rate: "17.5", basis: "median" },
        },
        citations: [],
        status: "open",
        decided_by: null,
        decided_at: null,
        created_at: "2026-11-30T08:01:00Z",
        ai_note: null,
        ai_note_citations: null,
        ai_note_at: null,
      },
    ]);
    wrap("tab=findings");
    const shown = await screen.findByTestId("figure-plugged");
    expect(shown).toHaveTextContent("17.5 (Bidders' median)");
    expect(
      within(screen.getByTestId("figures")).getByText(en.tenders.figures.labels.plugged),
    ).toBeVisible();
  });
});

describe("rank basis", () => {
  it("an editor switches the ranking to the normalised total", async () => {
    mockApi(tender(), plugged);
    const update = vi
      .spyOn(tendersApi, "updateTender")
      .mockResolvedValue(tender({ rank_basis: "normalised" }));
    wrap("tab=recommendation");
    const ranking = await screen.findByTestId("ranking");
    const names = () =>
      within(ranking)
        .getAllByTestId("ranking-row")
        .map((r) => within(r).getByRole("rowheader").textContent);
    expect(names()).toEqual(["Beta Co", "Alpha Co"]);
    // Both totals, each with its own commercial score.
    const [beta] = within(ranking).getAllByTestId("ranking-normalised");
    expect(beta).toHaveTextContent("2,550");
    expect(beta).toHaveTextContent("Commercial score: 39.22");

    const corrected = screen.getByLabelText(R.basis.corrected);
    expect(corrected).toBeChecked();
    vi.mocked(tendersApi.getLevelling).mockResolvedValue({
      ...plugged,
      rank_basis: "normalised",
      scores: {
        A: { ...score("80", 1, "100"), commercial: "100" },
        B: { ...score("100", 2, "39.22"), commercial: "39.22" },
      },
    });
    fireEvent.click(screen.getByLabelText(R.basis.normalised));
    expect(update).toHaveBeenCalledWith("t1", { rank_basis: "normalised" });
    await vi.waitFor(() => expect(names()).toEqual(["Alpha Co", "Beta Co"]));
    expect(screen.getByLabelText(R.basis.normalised)).toBeChecked();
  });

  it("a reader sees the basis but cannot change it", async () => {
    auth.role = "viewer";
    mockApi(tender({ rank_basis: "normalised" }), { ...plugged, rank_basis: "normalised" });
    wrap("tab=recommendation");
    expect(await screen.findByTestId("rank-basis")).toHaveTextContent(
      "Ranked on: Normalised total (with plugs)",
    );
    expect(screen.queryByLabelText(R.basis.corrected)).toBeNull();
  });

  it("the plug and basis copy exist in English and Arabic", () => {
    const keys = (o: object, prefix = ""): string[] =>
      Object.entries(o).flatMap(([k, v]) =>
        v && typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
      );
    for (const part of ["plugBasis", "levelling", "recommendation", "errors"] as const) {
      expect(keys(ar.tenders[part])).toEqual(keys(en.tenders[part]));
    }
    expect(ar.tenders.levelling.plug.marker).toContain("{basis}");
  });
});
