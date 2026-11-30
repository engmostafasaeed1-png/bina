import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BidPdfExtraction } from "@/components/tenders/BidPdfExtraction";
import { ExtractionReview } from "@/components/tenders/ExtractionReview";
import {
  tendersApi,
  type BidImportView,
  type DraftRowView,
  type ExtractionDraftView,
  type RunView,
  type TenderView,
} from "@/lib/tenders-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/tenders/t1",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "x.e30.y"),
  signIn: vi.fn(async () => {}),
}));

const X = en.tenders.extraction;

const row = (over: Partial<DraftRowView> = {}): DraftRowView => ({
  id: "r1",
  ref: "1.1",
  description: "خرسانة مسلحة للأساسات",
  unit: "م3",
  qty: "120",
  rate: "450",
  amount: "54,000",
  document_id: "doc1",
  page: 3,
  cited_text: "1.1 خرسانة مسلحة ...",
  check: false,
  ...over,
});

const draft = (over: Partial<ExtractionDraftView> = {}): ExtractionDraftView => ({
  id: "d1",
  tender_id: "t1",
  bidder_id: "b1",
  run_id: "run1",
  document_id: "doc1",
  document_title: "Beta Co: priced BOQ (Main works)",
  status: "draft",
  rows: [
    row(),
    row({ id: "r2", ref: "1.2", description: "حديد التسليح", amount: "50,000", check: true }),
  ],
  created_at: "2026-11-30T09:00:00Z",
  updated_by: null,
  updated_at: null,
  confirmed_by: null,
  confirmed_at: null,
  discarded_by: null,
  discarded_at: null,
  ...over,
});

const report: BidImportView = {
  bid_id: "bid1",
  matched: 2,
  matched_by_ref: 2,
  matched_by_description: 0,
  unpriced_items: 0,
  unmatched_rows: [],
  stated_total: null,
  skipped: 0,
  warnings: [],
};

function review(
  props: Partial<Parameters<typeof ExtractionReview>[0]> = {},
  locale: "en" | "ar" = "en",
) {
  const handlers = { onSaved: vi.fn(), onConfirmed: vi.fn(), onDiscarded: vi.fn() };
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <ExtractionReview draft={draft()} bidderName="Beta Co" canEdit {...handlers} {...props} />
    </NextIntlClientProvider>,
  );
  return handlers;
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("ExtractionReview", () => {
  it("shows each row with its page link, tints a row whose amount is not qty × rate", () => {
    review({ canEdit: false });
    const rows = screen.getAllByTestId("extraction-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveAttribute("data-check", "false");
    expect(rows[0].className).not.toContain("bg-tint-amber");
    expect(rows[1]).toHaveAttribute("data-check", "true");
    expect(rows[1].className).toContain("bg-tint-amber");
    expect(within(rows[1]).getByText(X.checkFlag)).toBeInTheDocument();
    // Arabic text is shown as read.
    expect(within(rows[0]).getByText("خرسانة مسلحة للأساسات")).toBeInTheDocument();
    const link = within(rows[0]).getByRole("link", { name: "p. 3" });
    expect(link).toHaveAttribute("href", "/documents/doc1?page=3");
    expect(screen.getByRole("status")).toHaveTextContent("1 row has an amount");
  });

  it("is read-only for a user who is not an editor", () => {
    review({ canEdit: false });
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: X.confirm })).toBeNull();
    expect(screen.queryByRole("button", { name: X.discard })).toBeNull();
    expect(screen.getByText(X.readOnly)).toBeInTheDocument();
  });

  it("saves edited and removed rows before confirming, then reports the import", async () => {
    const saved = draft({ rows: [row({ amount: "54000" })] });
    const edit = vi.spyOn(tendersApi, "editExtractionDraft").mockResolvedValue(saved);
    const confirmed = { draft: { ...saved, status: "confirmed" as const }, import: report };
    const confirm = vi.spyOn(tendersApi, "confirmExtractionDraft").mockResolvedValue(confirmed);
    const handlers = review();

    fireEvent.change(screen.getByRole("textbox", { name: "Amount, row 1" }), {
      target: { value: "54000" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Remove row 2" }));
    expect(screen.getByText(X.unsaved)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: X.confirm }));
    });

    expect(edit).toHaveBeenCalledWith("d1", [
      {
        id: "r1",
        ref: "1.1",
        description: "خرسانة مسلحة للأساسات",
        unit: "م3",
        qty: "120",
        rate: "450",
        amount: "54000",
      },
    ]);
    expect(confirm).toHaveBeenCalledWith("d1");
    expect(edit.mock.invocationCallOrder[0]).toBeLessThan(confirm.mock.invocationCallOrder[0]);
    expect(handlers.onSaved).toHaveBeenCalledWith(saved);
    expect(handlers.onConfirmed).toHaveBeenCalledWith(confirmed);
  });

  it("discards without importing, and shows a refusal in words", async () => {
    const discard = vi
      .spyOn(tendersApi, "discardExtractionDraft")
      .mockResolvedValue(draft({ status: "discarded" }));
    const confirm = vi.spyOn(tendersApi, "confirmExtractionDraft");
    const handlers = review();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: X.discard }));
    });
    expect(discard).toHaveBeenCalledWith("d1");
    expect(confirm).not.toHaveBeenCalled();
    expect(handlers.onDiscarded).toHaveBeenCalled();
  });

  it("speaks Arabic", () => {
    review({}, "ar");
    expect(
      screen.getByRole("heading", {
        name: ar.tenders.extraction.reviewHeading.replace("{name}", "Beta Co"),
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: ar.tenders.extraction.confirm })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "ص 3" })).toHaveLength(2);
  });
});

describe("BidPdfExtraction", () => {
  const tender: TenderView = {
    id: "t1",
    project_id: "p1",
    title: "Main works",
    status: "evaluating",
    currency: "SAR",
    commercial_weight: "70",
    rank_basis: "corrected",
    awarded_bidder_id: null,
    submission_deadline: null,
    created_by: "u1",
    created_at: "2026-11-20T08:00:00Z",
    updated_at: "2026-11-20T08:00:00Z",
    item_count: 4,
    documents: [],
    bidders: [
      {
        id: "b1",
        tender_id: "t1",
        name: "Beta Co",
        technical_score: null,
        created_at: "2026-11-20T08:00:00Z",
        bid: null,
      },
      {
        id: "b2",
        tender_id: "t1",
        name: "Gamma Co",
        technical_score: null,
        created_at: "2026-11-20T08:00:00Z",
        bid: null,
      },
    ],
  };
  const run = (over: Partial<RunView> = {}): RunView => ({
    id: "run1",
    tender_id: "t1",
    bid_id: null,
    bidder_id: "b1",
    document_id: "doc1",
    kind: "bid_pdf_extract",
    status: "queued",
    error_code: null,
    model: null,
    provider: null,
    uncited_count: 0,
    invalid_count: 0,
    unverified_count: 0,
    requested_by: "user-1",
    created_at: "2026-11-30T09:00:00Z",
    finished_at: null,
    ...over,
  });

  function mount(canEdit = true) {
    const onImported = vi.fn();
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        <BidPdfExtraction tender={tender} canEdit={canEdit} onImported={onImported} />
      </NextIntlClientProvider>,
    );
    return onImported;
  }

  it("uploads the PDF, shows the run, then the draft once it is read", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    const list = vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([]);
    const upload = vi.spyOn(tendersApi, "uploadBidPdf").mockResolvedValue(run());
    mount();
    const file = new File(["%PDF-1.4"], "priced.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText(X.file), { target: { files: [file] } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: X.upload }));
    });
    expect(upload).toHaveBeenCalledWith("b1", file);
    expect(screen.getByTestId("extraction-run")).toHaveTextContent(`Beta Co: ${X.queued}`);

    // The run finishes: the open drafts are read again and shown for review.
    list.mockResolvedValue([draft()]);
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([run({ status: "done" })]);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3500);
    });
    await waitFor(() => expect(screen.getByTestId("extraction-draft")).toBeInTheDocument());
    expect(list).toHaveBeenLastCalledWith("t1");
    expect(screen.queryByTestId("extraction-run")).toBeNull();
  });

  it("says why a scan without text is refused", async () => {
    const { ApiError } = await import("@/lib/api");
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([]);
    vi.spyOn(tendersApi, "uploadBidPdf").mockRejectedValue(
      new ApiError(422, "no text layer", "no_text_layer"),
    );
    mount();
    const file = new File(["%PDF-1.4"], "scan.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText(X.file), { target: { files: [file] } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: X.upload }));
    });
    expect(await screen.findByText(en.tenders.errors.no_text_layer)).toBeInTheDocument();
  });

  it("offers no upload to a user who is not an editor", async () => {
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([draft()]);
    mount(false);
    expect(await screen.findByTestId("extraction-draft")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: X.upload })).toBeNull();
    expect(screen.queryByRole("button", { name: X.confirm })).toBeNull();
  });

  it("keeps a reviewer's unsaved edits when another bidder's extraction finishes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const runs = vi
      .spyOn(tendersApi, "listAiRuns")
      .mockResolvedValue([run({ id: "runB", bidder_id: "b2", status: "running" })]);
    const list = vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([draft()]);
    mount();
    const amount = await screen.findByRole("textbox", { name: "Amount, row 2" });
    fireEvent.change(amount, { target: { value: "48,000" } });

    // Gamma Co's PDF is read: the list is read again, Beta Co's draft comes back unchanged
    // (same updated_at) as a new object, with Gamma Co's new draft beside it.
    list.mockResolvedValue([
      draft(),
      draft({ id: "d2", bidder_id: "b2", run_id: "runB", rows: [row({ id: "g1" })] }),
    ]);
    runs.mockResolvedValue([run({ id: "runB", bidder_id: "b2", status: "done" })]);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3500);
    });
    await waitFor(() => expect(screen.getAllByTestId("extraction-draft")).toHaveLength(2));
    expect(screen.getByRole("textbox", { name: "Amount, row 2" })).toHaveValue("48,000");
    expect(screen.getByText(X.unsaved)).toBeInTheDocument();
  });

  it("refuses to save a row without a description", async () => {
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([draft()]);
    const edit = vi.spyOn(tendersApi, "editExtractionDraft");
    mount();
    const description = await screen.findByRole("textbox", { name: "Description, row 1" });
    fireEvent.change(description, { target: { value: "  " } });
    expect(screen.getByRole("alert")).toHaveTextContent(X.emptyDescription);
    expect(screen.getByRole("button", { name: X.save })).toBeDisabled();
    expect(screen.getByRole("button", { name: X.confirm })).toBeDisabled();
    expect(edit).not.toHaveBeenCalled();
  });

  it("names who confirmed from the directory, never an email", async () => {
    const { noticesApi } = await import("@/lib/notices-api");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([
      { user_id: "user-1", name: "Huda Al-Harbi", email: "huda@example.com", roles: [] },
    ]);
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listExtractionDrafts").mockResolvedValue([
      draft({
        status: "confirmed",
        confirmed_by: "user-1",
        confirmed_at: "2026-11-30T10:00:00Z",
      }),
    ]);
    mount();
    const line = await screen.findByTestId("extraction-confirmed");
    await waitFor(() => expect(line).toHaveTextContent("confirmed by Huda Al-Harbi"));
    expect(line).not.toHaveTextContent("@");
    expect(screen.queryByTestId("extraction-draft")).toBeNull();
  });

  it("says when the drafts can't be read", async () => {
    const { ApiError } = await import("@/lib/api");
    vi.spyOn(tendersApi, "listAiRuns").mockResolvedValue([]);
    vi.spyOn(tendersApi, "listExtractionDrafts").mockRejectedValue(
      new ApiError(409, "closed", "draft_closed"),
    );
    mount();
    expect(await screen.findByText(en.tenders.errors.draft_closed)).toBeInTheDocument();
  });
});
