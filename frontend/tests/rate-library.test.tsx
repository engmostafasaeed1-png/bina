import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import RateLibraryPage from "@/app/[locale]/(portal)/admin/rate-library/page";
import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import {
  TENDER_ERROR_CODES,
  tendersApi,
  type LibraryItemView,
  type MatchProposal,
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
  usePathname: () => "/admin/rate-library",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

/** The signed-in user's roles, read from the access token (an editor unless a test says not). */
const who = vi.hoisted(() => ({ roles: ["contracts_manager"] as string[] }));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(
    async () => `x.${btoa(JSON.stringify({ realm_access: { roles: who.roles } }))}.y`,
  ),
  signIn: vi.fn(async () => {}),
}));

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(ui: React.ReactElement, query = "", ent = entitlements()) {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<Suspense fallback={null}>{ui}</Suspense>, ent)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const entry = (over: Partial<LibraryItemView> = {}): LibraryItemView => ({
  id: "l1",
  code: "C-01",
  description: "Reinforced concrete for foundations",
  unit: "m3",
  rate: "480.0000",
  currency: "SAR",
  source: "market",
  source_ref: "Market Q4.xlsx",
  as_of: "2026-10-01",
  region: "Riyadh",
  created_at: "2026-11-20T08:00:00Z",
  ...over,
});

const LIBRARY: LibraryItemView[] = [
  entry(),
  entry({
    id: "l2",
    code: "H-07",
    description: "Blockwork 200 mm",
    source: "history",
    source_ref: "Main works · 2026-09-01",
  }),
  entry({
    id: "l3",
    code: null,
    description: "Excavation in rock",
    rate: "42.5000",
    source: "ai_estimate",
    source_ref: "AI estimate · Bidder A",
    as_of: "2026-11-01",
    region: null,
  }),
];

/** The table row whose cells contain `text`. */
function row(text: string): HTMLElement {
  const cell = screen.getByText(text);
  const tr = cell.closest("tr");
  if (!tr) throw new Error(`no row for ${text}`);
  return tr;
}

beforeEach(() => {
  who.roles = ["contracts_manager"];
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the rate library", () => {
  it("upload shows counts", async () => {
    const list = vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    const upload = vi.spyOn(tendersApi, "uploadMarketRates").mockResolvedValue({
      imported: 2,
      skipped: 4,
      header_row: 2,
      warnings: [
        { code: "rate_not_number", row: 5, text: "(English fallback, not shown)" },
        { code: "a_new_code", row: null, text: "A warning the screens don't know yet." },
      ],
    });
    wrap(<RateLibraryPage />);

    const input = await screen.findByLabelText(en.tenders.library.file);
    const file = new File(["code,description,rate"], "market.csv", { type: "text/csv" });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: en.tenders.library.upload }));

    const report = await screen.findByRole("region", {
      name: en.tenders.library.reportHeading,
    });
    expect(upload).toHaveBeenCalledWith(file);
    expect(report).toHaveTextContent("2 rates imported");
    expect(report).toHaveTextContent("4 rows skipped");
    expect(report).toHaveTextContent("Header found on row 2.");
    expect(report).toHaveTextContent("Row 5: the rate is not a number.");
    expect(report).not.toHaveTextContent("English fallback");
    expect(report).toHaveTextContent("A warning the screens don't know yet.");
    // The list is read again after the upload.
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("history rows have no delete", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    wrap(<RateLibraryPage />);

    await screen.findByText("Blockwork 200 mm");
    await waitFor(() =>
      expect(
        within(row("Reinforced concrete for foundations")).getByRole("button", { name: /Delete/ }),
      ).toBeInTheDocument(),
    );
    expect(within(row("Blockwork 200 mm")).queryByRole("button")).toBeNull();
    expect(
      within(row("Excavation in rock")).getByRole("button", { name: /Delete/ }),
    ).toBeInTheDocument();
  });

  it("ai estimates carry the label", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    wrap(<RateLibraryPage />);

    await screen.findByText("Excavation in rock");
    const estimate = row("Excavation in rock");
    expect(within(estimate).getByTestId("benchmark-source")).toHaveTextContent(
      "AI estimate — not a market price",
    );
    // Its own reference is a detail, in its own column, never the label.
    expect(within(estimate).getByTestId("benchmark-source")).not.toHaveTextContent("Bidder A");
    expect(within(estimate).getByTestId("source-detail")).toHaveTextContent(
      "AI estimate · Bidder A",
    );
    expect(within(row("Blockwork 200 mm")).getByTestId("benchmark-source")).toHaveTextContent(
      "History",
    );
    // The summary card and the source filter use the same words.
    expect(
      screen.getByRole("option", { name: "AI estimate — not a market price" }),
    ).toBeInTheDocument();
  });

  it("deletes a market rate only after the confirm step", async () => {
    const list = vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    const remove = vi.spyOn(tendersApi, "deleteLibraryItem").mockResolvedValue(undefined);
    wrap(<RateLibraryPage />);

    await screen.findByText("Reinforced concrete for foundations");
    const market = row("Reinforced concrete for foundations");
    fireEvent.click(await within(market).findByRole("button", { name: "Delete C-01" }));
    expect(remove).not.toHaveBeenCalled();
    expect(market).toHaveTextContent(en.tenders.library.confirmDelete);
    fireEvent.click(within(market).getByRole("button", { name: en.tenders.library.confirm }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith("l1"));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("a source card filters the table", async () => {
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    wrap(<RateLibraryPage />, "source=history");

    await screen.findByText("Blockwork 200 mm");
    expect(screen.queryByText("Excavation in rock")).toBeNull();
    expect(screen.queryByText("Reinforced concrete for foundations")).toBeNull();
  });

  it("a non-editor sees no upload or delete", async () => {
    who.roles = ["viewer"];
    vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    wrap(<RateLibraryPage />);

    await screen.findByText("Reinforced concrete for foundations");
    // Let the roles arrive before looking for what an editor would get.
    await waitFor(() => expect(screen.queryByText(en.tenders.library.loading)).toBeNull());
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByLabelText(en.tenders.library.file)).toBeNull();
    expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
  });

  it("says so without the tender module", async () => {
    const list = vi.spyOn(tendersApi, "listLibrary").mockResolvedValue(LIBRARY);
    wrap(
      <RateLibraryPage />,
      "",
      entitlements({}, { tender_analysis: { licensed: false, readable: false } }),
    );

    expect(await screen.findByText(en.tenders.library.lockedTitle)).toBeInTheDocument();
    expect(list).not.toHaveBeenCalled();
  });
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
  bidders: [],
  ...over,
});

const proposal = (over: Partial<MatchProposal> = {}): MatchProposal => ({
  id: "mp1",
  tender_id: "t1",
  boq_item_id: "i1",
  library_item_id: "l3",
  confidence: "medium",
  status: "proposed",
  decided_by: null,
  decided_at: null,
  created_at: "2026-11-30T08:00:00Z",
  boq_item: { id: "i1", seq: 1, ref: "1.1", description: "Excavation", unit: "m3" },
  library_item: {
    id: "l3",
    code: "X-9",
    description: "Excavation in rock",
    unit: "m3",
    rate: "42.5000",
    currency: "SAR",
    source: "ai_estimate",
    source_ref: "AI estimate · Bidder A",
    as_of: "2026-11-01",
  },
  ...over,
});

describe("suggested matches on the BOQ tab", () => {
  it("accepts a proposal and reloads the items and suggestions", async () => {
    vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender());
    const boq = vi.spyOn(tendersApi, "getBoq").mockResolvedValue([
      {
        id: "i1",
        seq: 1,
        ref: "1.1",
        section: null,
        description: "Excavation",
        unit: "m3",
        quantity: "10",
        library_item_id: null,
      },
    ]);
    const proposals = vi
      .spyOn(tendersApi, "listMatchProposals")
      .mockResolvedValueOnce([proposal()])
      .mockResolvedValue([]);
    const accept = vi.spyOn(tendersApi, "acceptProposal").mockResolvedValue(proposal());
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=boq");

    const panel = await screen.findByTestId("suggested-matches");
    expect(proposals).toHaveBeenCalledWith("t1", "proposed");
    const item = within(panel).getByTestId("match-proposal");
    expect(item).toHaveTextContent("Excavation in rock");
    expect(item).toHaveTextContent("42.5 SAR");
    expect(item).toHaveTextContent(en.tenders.matches.confidence.medium);
    // The source of the proposed rate, with the fixed label of an AI estimate.
    expect(within(item).getByTestId("benchmark-source")).toHaveTextContent(
      "AI estimate — not a market price",
    );
    expect(within(item).getByTestId("benchmark-source")).not.toHaveTextContent("Bidder A");

    fireEvent.click(
      await within(item).findByRole("button", { name: "Accept the suggested rate for 1.1" }),
    );
    await waitFor(() => expect(accept).toHaveBeenCalledWith("mp1"));
    await waitFor(() => expect(proposals).toHaveBeenCalledTimes(2));
    expect(boq).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.queryByTestId("suggested-matches")).toBeNull());
  });

  it("a non-editor sees the suggestions without Accept or Dismiss", async () => {
    who.roles = ["viewer"];
    vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender());
    vi.spyOn(tendersApi, "getBoq").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listMatchProposals").mockResolvedValue([proposal()]);
    wrap(<TenderPage params={params({ id: "p1", tenderId: "t1" })} />, "tab=boq");

    const panel = await screen.findByTestId("suggested-matches");
    await new Promise((r) => setTimeout(r, 0));
    expect(within(panel).queryByRole("button")).toBeNull();
  });
});

describe("the rate library and suggestion words", () => {
  const leaves = (o: object, prefix = ""): string[] =>
    Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" && v !== null
        ? leaves(v as object, `${prefix}${k}.`)
        : [`${prefix}${k}`],
    );

  it("exist in both languages, and every tender error code has its sentence", () => {
    for (const group of ["library", "matches"] as const) {
      expect(leaves(ar.tenders[group]).sort()).toEqual(leaves(en.tenders[group]).sort());
      expect(leaves(en.tenders[group]).length).toBeGreaterThan(5);
    }
    for (const code of TENDER_ERROR_CODES) {
      expect(en.tenders.errors, code).toHaveProperty(code);
      expect(ar.tenders.errors, code).toHaveProperty(code);
    }
    expect(en.tenders.benchmark.ai_estimate).toBe("AI estimate — not a market price");
  });
});
