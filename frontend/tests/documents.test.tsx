import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Suspense } from "react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AskPanel } from "@/components/documents/AskPanel";
import { CitationList } from "@/components/documents/CitationList";
import { DocumentList } from "@/components/documents/DocumentList";
import { UploadButton } from "@/components/documents/UploadButton";
import DocumentsPage from "@/app/[locale]/(portal)/documents/page";
import { getAccessToken, signIn } from "@/lib/auth";
import DocumentPage from "@/app/[locale]/(portal)/documents/[id]/page";
import { api, ApiError, resetSignInGuard, type Citation, type QuestionView } from "@/lib/api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

function wrap(ui: React.ReactElement, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ui}
    </NextIntlClientProvider>,
  );
}

const cite = (over: Partial<Citation> = {}): Citation => ({
  document_id: "d1",
  document_title: "Main contract",
  start_page: 2,
  end_page: 2,
  cited_text: "The contractor shall complete the works within 18 months.",
  ...over,
});

const view = (over: Partial<QuestionView>): QuestionView => ({
  id: "q1",
  status: "answered",
  parts: [],
  message: null,
  ...over,
});

afterEach(() => vi.restoreAllMocks());

describe("citation chips", () => {
  it("citation chip expands to cited text", async () => {
    const user = userEvent.setup();
    wrap(<CitationList citations={[cite()]} />);
    const chip = screen.getByRole("button", { name: /p\. 2/ });
    expect(chip).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(/within 18 months/)).not.toBeInTheDocument();
    await user.click(chip);
    expect(chip).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/within 18 months/)).toBeInTheDocument();
    await user.click(chip);
    expect(screen.queryByText(/within 18 months/)).not.toBeInTheDocument();
  });

  it("shows a page range for multi-page citations", () => {
    wrap(<CitationList citations={[cite({ start_page: 2, end_page: 3 })]} />);
    expect(screen.getByRole("button", { name: /pp\. 2–3/ })).toBeInTheDocument();
  });

  it("arabic cited text has dir auto", async () => {
    const user = userEvent.setup();
    wrap(<CitationList citations={[cite({ cited_text: "يلتزم المقاول بإنجاز الأعمال" })]} />, "ar");
    await user.click(screen.getByRole("button"));
    expect(screen.getByText("يلتزم المقاول بإنجاز الأعمال")).toHaveAttribute("dir", "auto");
  });
});

describe("ask panel", () => {
  it("no_source renders notice not answer", async () => {
    const message = "The document does not mention this.";
    vi.spyOn(api, "ask").mockResolvedValue(view({ status: "no_source", message }));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "What is the fee?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    const notice = await screen.findByText(message);
    expect(notice.closest("[data-testid=notice]")).not.toBeNull();
    expect(screen.queryByTestId("answer")).not.toBeInTheDocument();
  });

  it("renders refused and error as notices with the backend message", async () => {
    const user = userEvent.setup();
    const ask = vi.spyOn(api, "ask");
    wrap(<AskPanel documentId="d1" />);
    for (const [status, message] of [
      ["refused", "I can't help with that."],
      ["error", "Something broke upstream."],
    ] as const) {
      ask.mockResolvedValueOnce(view({ status, message }));
      await user.clear(screen.getByRole("textbox"));
      await user.type(screen.getByRole("textbox"), "Q");
      await user.click(screen.getByRole("button", { name: "Ask" }));
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(screen.queryByTestId("answer")).not.toBeInTheDocument();
    }
  });

  it("shows the reading state while waiting, then the answer with citations", async () => {
    let resolve!: (v: QuestionView) => void;
    vi.spyOn(api, "ask").mockReturnValue(new Promise((r) => (resolve = r)));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "How long?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getByText("Reading the document…")).toBeInTheDocument();
    resolve(view({ parts: [{ text: "Eighteen months.", citations: [cite()] }] }));
    const answer = await screen.findByTestId("answer");
    expect(within(answer).getByText("Eighteen months.")).toHaveAttribute("dir", "auto");
    expect(within(answer).getByRole("button", { name: /p\. 2/ })).toBeInTheDocument();
    expect(screen.queryByText("Reading the document…")).not.toBeInTheDocument();
  });

  it("shows Reading the document in Arabic", async () => {
    vi.spyOn(api, "ask").mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />, "ar");
    await user.type(screen.getByRole("textbox"), "س");
    await user.click(screen.getByRole("button", { name: ar.ask.submit }));
    expect(screen.getByText("جارٍ قراءة المستند…")).toBeInTheDocument();
  });

  it("marks an answer part without citations as unsourced", async () => {
    vi.spyOn(api, "ask").mockResolvedValue(
      view({
        parts: [
          { text: "Cited claim.", citations: [cite()] },
          { text: "Loose claim.", citations: [] },
        ],
      }),
    );
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "Q");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    const answer = await screen.findByTestId("answer");
    const parts = within(answer).getAllByTestId("answer-part");
    expect(within(parts[0]).queryByText("No source")).not.toBeInTheDocument();
    expect(within(parts[1]).getByText("No source")).toBeInTheDocument();
    expect(parts[1]).toHaveAttribute("data-sourced", "false");
    expect(parts[0]).toHaveAttribute("data-sourced", "true");
  });

  it("api error message is shown verbatim", async () => {
    const detail = "Document not found.";
    vi.spyOn(api, "ask").mockRejectedValue(new ApiError(404, detail));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "Q");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(detail);
  });

  it("does not submit a blank question", async () => {
    const ask = vi.spyOn(api, "ask");
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "   ");
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    expect(ask).not.toHaveBeenCalled();
  });
});

describe("api client", () => {
  const stubFetch = (status: number, body: unknown) =>
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(body), { status })),
    );
  afterEach(() => vi.unstubAllGlobals());

  it("api error message is shown verbatim in the upload button", async () => {
    const detail = "This file isn't a PDF. Upload a PDF document.";
    stubFetch(422, { detail, code: "not_pdf" });
    wrap(<UploadButton onUploaded={() => {}} />);
    const input = document.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["x"], "plan.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent(detail);
  });

  it("sends the bearer token and relative /api url", async () => {
    stubFetch(200, []);
    await api.listDocuments();
    const [url, init] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/documents");
    expect((init.headers as Headers).get("Authorization")).toBe("Bearer test-token");
  });

  it("uses a generic error when detail is a validation array", async () => {
    stubFetch(422, { detail: [{ loc: ["body", "title"], msg: "required" }] });
    const err = await api.getDocument("x").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.detail).toBeNull();
  });

  it("keeps the id of a duplicate upload", async () => {
    stubFetch(409, { detail: "Already uploaded.", code: "duplicate", id: "abc" });
    const err = await api.uploadDocument(new File(["x"], "a.pdf"), "a", "contract").catch((e) => e);
    expect(err.code).toBe("duplicate");
    expect(err.existingId).toBe("abc");
  });
});

describe("document list", () => {
  const docs = [
    {
      id: "1",
      title: "Main contract",
      kind: "contract",
      page_count: 12,
      has_text_layer: true,
      size_bytes: 10,
      uploaded_at: "2026-11-01T10:00:00Z",
    },
    {
      id: "2",
      title: "Scan",
      kind: "contract",
      page_count: 3,
      has_text_layer: false,
      size_bytes: 10,
      uploaded_at: "2026-11-02T10:00:00Z",
    },
  ];

  it("renders a table with a Scanned tag only on scanned documents", () => {
    wrap(<DocumentList documents={docs} />);
    expect(screen.getByRole("link", { name: "Main contract" })).toHaveAttribute(
      "href",
      "/documents/1",
    );
    expect(screen.getAllByText("Scanned")).toHaveLength(1);
    expect(screen.getAllByRole("columnheader")).toHaveLength(4);
  });

  it("renders the empty state", () => {
    wrap(<DocumentList documents={[]} />);
    expect(screen.getByText("Upload your first contract")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("renders the empty state in Arabic", () => {
    wrap(<DocumentList documents={[]} />, "ar");
    expect(screen.getByText("ارفع أول عقد")).toBeInTheDocument();
  });
});

describe("upload button", () => {
  it("uploads the chosen file and reports it", async () => {
    const doc = { id: "9", title: "plan", kind: "contract", page_count: 1, has_text_layer: true };
    const upload = vi.spyOn(api, "uploadDocument").mockResolvedValue(doc);
    const onUploaded = vi.fn();
    wrap(<UploadButton onUploaded={onUploaded} />);
    const file = new File(["x"], "plan.pdf", { type: "application/pdf" });
    fireEvent.change(document.querySelector("input[type=file]")!, { target: { files: [file] } });
    await waitFor(() => expect(onUploaded).toHaveBeenCalledWith(doc));
    expect(upload).toHaveBeenCalledWith(file, "plan", "contract");
  });
});

describe("expired session", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(signIn).mockClear();
    resetSignInGuard();
    window.history.pushState({}, "", "/");
  });

  it("a 401 starts sign-in with the locale and path, and shows the localised message", async () => {
    window.history.pushState({}, "", "/ar/documents/abc");
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () => new Response(JSON.stringify({ detail: "Not authenticated" }), { status: 401 }),
      ),
    );
    const user = userEvent.setup();
    wrap(<AskPanel documentId="abc" />, "ar");
    await user.type(screen.getByRole("textbox"), "س");
    await user.click(screen.getByRole("button", { name: ar.ask.submit }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(ar.documents.errors.sessionExpired);
    expect(alert).not.toHaveTextContent("Not authenticated");
    expect(signIn).toHaveBeenCalledWith({ locale: "ar", returnTo: "/documents/abc" });
  });

  it("no usable session (token lookup fails) shows the same message", async () => {
    vi.mocked(getAccessToken).mockRejectedValueOnce(new Error("Not signed in"));
    window.history.pushState({}, "", "/en/documents");
    const err = await api.listDocuments().catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(signIn).toHaveBeenCalledWith({ locale: "en", returnTo: "/documents" });
    wrap(<AskPanel documentId="abc" />);
    vi.spyOn(api, "ask").mockRejectedValue(err);
    await userEvent.setup().type(screen.getByRole("textbox"), "Q");
    await userEvent.setup().click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your session expired. Sign in again.",
    );
  });
});

describe("documents page", () => {
  const empty = "Upload your first contract";

  it.each([
    ["401", new ApiError(401, null, "session_expired")],
    ["500", new ApiError(500, null)],
  ])("shows an alert, not the empty state, when the list fails (%s)", async (_n, error) => {
    vi.spyOn(api, "listDocuments").mockRejectedValue(error);
    wrap(<DocumentsPage />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(empty)).not.toBeInTheDocument();
  });

  it("shows the empty state for an empty list", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue([]);
    wrap(<DocumentsPage />);
    expect(await screen.findByText(empty)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("notice fallbacks and markup", () => {
  async function askWith(v: QuestionView) {
    vi.spyOn(api, "ask").mockResolvedValue(v);
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "Q");
    await user.click(screen.getByRole("button", { name: "Ask" }));
  }

  it.each(["refused", "error", "no_source"] as const)(
    "%s with a null message is never empty",
    async (status) => {
      await askWith(view({ status, message: null }));
      const notice = await screen.findByTestId("notice");
      expect(notice.textContent?.trim()).not.toBe("");
    },
  );

  it("an answered response with no parts is a notice, not an empty answer", async () => {
    await askWith(view({ status: "answered", parts: [] }));
    expect(await screen.findByTestId("notice")).toHaveTextContent(en.ask.noAnswer);
    expect(screen.queryByTestId("answer")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Answer" })).not.toBeInTheDocument();
  });

  it("error alerts have dir auto", async () => {
    vi.spyOn(api, "ask").mockRejectedValue(new ApiError(404, "Document not found."));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "Q");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByRole("alert")).toHaveAttribute("dir", "auto");
  });

  it("aria-controls only points at the region while expanded", async () => {
    const user = userEvent.setup();
    wrap(<CitationList citations={[cite()]} />);
    const chip = screen.getByRole("button", { name: /p\. 2/ });
    expect(chip).not.toHaveAttribute("aria-controls");
    await user.click(chip);
    const id = chip.getAttribute("aria-controls")!;
    expect(document.getElementById(id)).not.toBeNull();
  });

  it("uses the localised fallback title for a nameless file", async () => {
    const upload = vi.spyOn(api, "uploadDocument").mockResolvedValue({
      id: "1",
      title: "x",
      kind: "contract",
      page_count: 1,
      has_text_layer: true,
    });
    wrap(<UploadButton onUploaded={() => {}} />, "ar");
    const file = new File(["x"], ".pdf", { type: "application/pdf" });
    fireEvent.change(document.querySelector("input[type=file]")!, { target: { files: [file] } });
    await waitFor(() => expect(upload).toHaveBeenCalled());
    expect(upload.mock.calls[0][1]).toBe(ar.documents.untitled);
  });
});

describe("sign-in is started once", () => {
  afterEach(() => {
    vi.mocked(signIn).mockClear();
    resetSignInGuard();
    window.history.pushState({}, "", "/");
  });

  it("concurrent failures start a single sign-in", async () => {
    window.history.pushState({}, "", "/en/documents");
    vi.mocked(getAccessToken).mockRejectedValue(new Error("Not signed in"));
    await Promise.all([api.listDocuments().catch(() => {}), api.getDocument("x").catch(() => {})]);
    vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
    expect(signIn).toHaveBeenCalledTimes(1);
  });
});

describe("pages fetch once", () => {
  const settle = () => new Promise((r) => setTimeout(r, 50));

  it("the list page loads documents exactly once", async () => {
    const list = vi.spyOn(api, "listDocuments").mockResolvedValue([]);
    wrap(<DocumentsPage />);
    await screen.findByText("Upload your first contract");
    await settle();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("the detail page loads the document exactly once", async () => {
    const get = vi.spyOn(api, "getDocument").mockResolvedValue({
      id: "d1",
      title: "Main contract",
      kind: "contract",
      page_count: 3,
      has_text_layer: true,
      size_bytes: 1,
      uploaded_at: "2026-11-01T10:00:00Z",
    });
    // A thenable React reads synchronously, so the page does not suspend.
    const params = Object.assign(Promise.resolve({ id: "d1" }), {
      status: "fulfilled",
      value: { id: "d1" },
    });
    wrap(
      <Suspense fallback={null}>
        <DocumentPage params={params} />
      </Suspense>,
    );
    await screen.findByRole("heading", { name: "Main contract" });
    await settle();
    expect(get).toHaveBeenCalledTimes(1);
  });
});
