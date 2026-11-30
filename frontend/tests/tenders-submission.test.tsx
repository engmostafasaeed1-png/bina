import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SubmissionPanel } from "@/components/tenders/SubmissionPanel";
import { SubmissionScreen } from "@/components/tenders/SubmissionScreen";
import type { SubmissionPage } from "@/lib/submission-api";
import {
  tendersApi,
  type BidderSubmissionView,
  type SubmissionsView,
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

const S = en.submission;
const P = en.tenders.submission;
const SHA = "ab".repeat(32);
const TOKEN = "s3cr3t-Token_value-43-characters-long-xxxxx";

function wrap(ui: React.ReactNode, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ui}
    </NextIntlClientProvider>,
  );
}

const page = (over: Partial<SubmissionPage> = {}): SubmissionPage => ({
  title: "Main works tender",
  deadline: "2027-03-10T12:00:00Z",
  server_time: "2027-03-01T09:00:00Z",
  open: true,
  receipts: [],
  ...over,
});

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("the public submission page", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows the title, the deadline in both calendars and the two envelopes, and uploads", async () => {
    fetchMock.mockResolvedValueOnce(json(200, page())).mockResolvedValueOnce(
      json(201, {
        id: "f1",
        envelope: "technical",
        filename: "method.pdf",
        size_bytes: 2048,
        sha256: SHA,
        received_at: "2027-03-01T09:00:00Z",
        server_time: "2027-03-01T09:00:00Z",
      }),
    );
    wrap(<SubmissionScreen token={TOKEN} />);

    expect(await screen.findByRole("heading", { name: "Main works tender" })).toBeInTheDocument();
    const deadline = screen.getByTestId("deadline");
    expect(deadline.textContent).toMatch(/Mar 2027 \(.+ 1448\) \d\d:\d\d/);
    expect(screen.getByText(S.open)).toBeInTheDocument();
    expect(screen.getByText(S.receipts.none)).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    // The token goes in a header, never in the API path (so no access log holds it).
    expect(url).toBe("/api/submit");
    expect(new Headers(init.headers).get("X-Submission-Token")).toBe(TOKEN);
    expect(init.credentials).toBe("omit"); // never the session
    expect(new Headers(init.headers).get("Authorization")).toBeNull();

    const technical = screen.getByRole("region", { name: S.envelopes.technical.heading });
    expect(
      screen.getByRole("region", { name: S.envelopes.commercial.heading }),
    ).toBeInTheDocument();
    const input = within(technical).getByLabelText(S.file) as HTMLInputElement;
    expect(input.accept).toContain(".pdf");
    const file = new File(["%PDF-1.7"], "method.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(within(technical).getByRole("button", { name: S.upload }));

    expect(await within(technical).findByRole("status")).toHaveTextContent(SHA);
    const [postUrl, post] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(postUrl).toBe("/api/submit");
    expect(new Headers(post.headers).get("X-Submission-Token")).toBe(TOKEN);
    expect(post.method).toBe("POST");
    const form = post.body as FormData;
    expect(form.get("envelope")).toBe("technical");
    expect((form.get("file") as File).name).toBe("method.pdf");
    const receipts = screen.getByRole("list", { name: S.receipts.heading });
    expect(within(receipts).getByText("method.pdf")).toBeInTheDocument();
    expect(within(receipts).getByText(SHA)).toBeInTheDocument();
    expect(within(receipts).getByText("2 KB")).toBeInTheDocument();
  });

  it("says when a file is refused, and closes on the deadline", async () => {
    fetchMock
      .mockResolvedValueOnce(json(200, page()))
      .mockResolvedValueOnce(json(415, { detail: "x", code: "wrong_file_type" }))
      .mockResolvedValueOnce(json(410, { detail: "x", code: "submission_closed" }));
    wrap(<SubmissionScreen token={TOKEN} />);
    const commercial = await screen.findByRole("region", {
      name: S.envelopes.commercial.heading,
    });
    const input = within(commercial).getByLabelText(S.file);
    fireEvent.change(input, { target: { files: [new File(["x"], "a.exe")] } });
    fireEvent.click(within(commercial).getByRole("button", { name: S.upload }));
    expect(await within(commercial).findByRole("alert")).toHaveTextContent(
      S.errors.wrong_file_type,
    );

    fireEvent.change(input, { target: { files: [new File(["x"], "bid.xlsx")] } });
    fireEvent.click(within(commercial).getByRole("button", { name: S.upload }));
    expect(await within(commercial).findByRole("alert")).toHaveTextContent(
      S.errors.submission_closed,
    );
    expect(screen.getByText(S.closed)).toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: S.upload })) {
      expect(button).toBeDisabled();
    }
  });

  it("treats a token of the wrong shape as not valid, without a request", async () => {
    wrap(<SubmissionScreen token={"bad token/é"} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(S.errors.not_found);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the same sentence for any bad link, and nothing else", async () => {
    fetchMock.mockResolvedValueOnce(json(404, { detail: "x", code: "not_found" }));
    wrap(<SubmissionScreen token="nope" />);
    expect(await screen.findByRole("alert")).toHaveTextContent(S.errors.not_found);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("is in Arabic, right to left in the Arabic locale", async () => {
    fetchMock.mockResolvedValueOnce(json(200, page({ open: false })));
    wrap(<SubmissionScreen token={TOKEN} />, "ar");
    expect(
      await screen.findByRole("heading", { name: ar.submission.envelopes.technical.heading }),
    ).toBeInTheDocument();
    expect(screen.getByText(ar.submission.closed)).toBeInTheDocument();
    expect(screen.getByTestId("deadline").textContent).toMatch(/مارس 2027م \(.+ 1448هـ\)/);
  });
});

// --- the Bidders panel on the Bids tab -----------------------------------------------------

const tender = (over: Partial<TenderView> = {}): TenderView => ({
  id: "t1",
  project_id: "p1",
  title: "Main works tender",
  status: "issued",
  currency: "SAR",
  commercial_weight: "70",
  rank_basis: "corrected",
  awarded_bidder_id: null,
  submission_deadline: "2027-03-10T12:00:00Z",
  created_by: "u1",
  created_at: "2026-11-20T08:00:00Z",
  updated_at: "2026-11-20T08:00:00Z",
  item_count: 2,
  documents: [],
  bidders: [],
  ...over,
});

const sealed = { count: 1, last_received_at: "2027-03-02T10:00:00Z", opened_at: null, files: null };
const bidderRow = (over: Partial<BidderSubmissionView> = {}): BidderSubmissionView => ({
  bidder_id: "b1",
  name: "Al Bina Co",
  technical_score: null,
  link: { active: false, created_at: null },
  technical: sealed,
  commercial: sealed,
  ...over,
});
const submissions = (over: Partial<SubmissionsView> = {}): SubmissionsView => ({
  tender_id: "t1",
  deadline: "2027-03-10T12:00:00Z",
  server_time: "2027-03-11T09:00:00Z",
  open: false,
  technical_opened_at: null,
  technical_opened_by: null,
  commercial_opened_at: null,
  commercial_opened_by: null,
  commercial_override_reason: null,
  bidders: [bidderRow()],
  timezone: "Asia/Riyadh",
  ...over,
});

describe("the sealed submission panel", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows only counts and times while sealed, and the new link once with a copy button", async () => {
    vi.spyOn(tendersApi, "getSubmissions").mockResolvedValue(submissions());
    const issue = vi.spyOn(tendersApi, "issueSubmissionLink").mockResolvedValue({
      bidder_id: "b1",
      token: TOKEN,
      path: `/submit/${TOKEN}`,
      created_at: "2027-03-01T09:00:00Z",
    });
    const writeText = vi.fn(async () => {});
    Object.assign(navigator, { clipboard: { writeText } });
    wrap(<SubmissionPanel tender={tender()} canEdit onReload={() => {}} />);

    const row = await screen.findByTestId("submission-b1");
    expect(within(row).getAllByText(P.sealed)).toHaveLength(2);
    expect(within(row).getAllByText(/1 file, last received/)).toHaveLength(2);
    expect(screen.getByTestId("submission-deadline").textContent).toMatch(/1448/);

    fireEvent.click(within(row).getByRole("button", { name: "Make link for Al Bina Co" }));
    await waitFor(() => expect(issue).toHaveBeenCalledWith("b1"));
    const url = await screen.findByTestId("submission-url");
    expect(url.textContent).toBe(`${window.location.origin}/en/submit/${TOKEN}`);
    fireEvent.click(screen.getByRole("button", { name: P.copy }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(url.textContent));
    expect(await screen.findByRole("button", { name: P.copied })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: P.done }));
    expect(screen.queryByTestId("submission-url")).toBeNull(); // gone: shown once
    expect(document.body.textContent).not.toContain(TOKEN);
  });

  it("opens the technical envelopes, then the commercial ones with a reason when scores are missing", async () => {
    vi.spyOn(tendersApi, "getSubmissions").mockResolvedValue(submissions());
    const opened = submissions({
      technical_opened_at: "2027-03-11T09:00:00Z",
      technical_opened_by: "u1",
      bidders: [
        bidderRow({
          technical: {
            ...sealed,
            opened_at: "2027-03-11T09:00:00Z",
            files: [
              {
                id: "f1",
                filename: "method.pdf",
                content_type: "application/pdf",
                size_bytes: 4096,
                sha256: SHA,
                received_at: "2027-03-02T10:00:00Z",
              },
            ],
          },
        }),
      ],
    });
    const openTechnical = vi.spyOn(tendersApi, "openTechnical").mockResolvedValue(opened);
    const openCommercial = vi.spyOn(tendersApi, "openCommercial").mockResolvedValue({
      submissions: {
        ...opened,
        commercial_opened_at: "2027-03-11T10:00:00Z",
        commercial_override_reason: "Panel next week",
      },
      imports: [
        {
          bidder_id: "b1",
          filename: "bid.xlsx",
          code: null,
          letter_document_id: "d1",
          letter_code: null,
          result: {
            bid_id: "bid1",
            matched: 2,
            matched_by_ref: 1,
            matched_by_description: 1,
            unpriced_items: 0,
            unmatched_rows: [],
            stated_total: "102000",
            skipped: 1,
            warnings: [{ code: "quantity_not_number", row: 7, text: "(English fallback)" }],
          },
        },
        {
          bidder_id: "b2",
          filename: null,
          code: "no_priced_bid",
          letter_document_id: null,
          letter_code: "no_bid",
          result: null,
        },
      ],
    });
    const reload = vi.fn();
    wrap(<SubmissionPanel tender={tender()} canEdit onReload={reload} />);

    fireEvent.click(await screen.findByRole("button", { name: P.openTechnical }));
    await waitFor(() => expect(openTechnical).toHaveBeenCalledWith("t1"));
    expect(await screen.findByRole("button", { name: "method.pdf" })).toBeInTheDocument();
    expect(screen.getByText(/Technical scores are missing for: Al Bina Co/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: P.openCommercial })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: P.override }));
    const confirm = screen.getByRole("button", { name: P.overrideConfirm });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText(P.overrideReason), {
      target: { value: "  Panel next week " },
    });
    await act(async () => {
      fireEvent.click(confirm);
    });
    expect(openCommercial).toHaveBeenCalledWith("t1", "Panel next week");
    const imports = await screen.findByTestId("commercial-imports");
    expect(imports).toHaveTextContent("Al Bina Co: imported, 2 rows matched");
    expect(within(imports).getByTestId("letter-filed")).toHaveTextContent(P.letterFiled);
    expect(within(imports).getByTestId("import-warnings")).toHaveTextContent(
      "Row 7: the quantity is not a number.",
    );
    expect(within(imports).getByTestId("letter-not-filed")).toHaveTextContent(
      "Covering letter not filed (the priced BOQ was not imported, so there is no bid to link it to).",
    );
    expect(screen.getByText(/Reason: Panel next week/)).toBeInTheDocument();
    expect(reload).toHaveBeenCalled();
  });

  it("takes and shows the deadline in the company's time zone, named", async () => {
    vi.spyOn(tendersApi, "getSubmissions").mockResolvedValue(submissions());
    const save = vi.spyOn(tendersApi, "setSubmissionDeadline").mockResolvedValue(tender());
    wrap(<SubmissionPanel tender={tender()} canEdit onReload={() => {}} />);
    const input = await screen.findByLabelText("New deadline (Asia/Riyadh time)");
    // 12:00 UTC is 15:00 in Riyadh, whatever zone the browser is in.
    await waitFor(() => expect(input).toHaveValue("2027-03-10T15:00"));
    expect(screen.getByTestId("submission-deadline").textContent).toMatch(/15:00 \(Asia\/Riyadh\)/);
    fireEvent.change(input, { target: { value: "2027-03-12T09:30" } });
    fireEvent.click(screen.getByRole("button", { name: P.saveDeadline }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("t1", "2027-03-12T06:30:00.000Z"));
  });

  it("gives a reader the status and no actions", async () => {
    vi.spyOn(tendersApi, "getSubmissions").mockResolvedValue(
      submissions({
        bidders: [bidderRow({ link: { active: true, created_at: "2027-03-01T09:00:00Z" } })],
      }),
    );
    wrap(<SubmissionPanel tender={tender()} canEdit={false} onReload={() => {}} />);
    expect(await screen.findByText(P.linkActive)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByLabelText(/New deadline/)).toBeNull();
  });

  it("is in Arabic in the Arabic locale", async () => {
    vi.spyOn(tendersApi, "getSubmissions").mockResolvedValue(submissions());
    wrap(<SubmissionPanel tender={tender()} canEdit onReload={() => {}} />, "ar");
    expect(
      await screen.findByRole("heading", { name: ar.tenders.submission.heading }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(ar.tenders.submission.sealed)).toHaveLength(2);
    expect(
      screen.getByRole("button", { name: ar.tenders.submission.openTechnical }),
    ).toBeInTheDocument();
  });
});
