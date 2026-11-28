import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Suspense } from "react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";

import { AskPanel } from "@/components/documents/AskPanel";
import { CitationList } from "@/components/documents/CitationList";
import { DocumentList } from "@/components/documents/DocumentList";
import { summariseDocuments } from "@/lib/summaries/documents";
import { UploadButton } from "@/components/documents/UploadButton";
import DocumentsPage from "@/app/[locale]/(portal)/documents/page";
import { getAccessToken, signIn } from "@/lib/auth";
import DocumentPage from "@/app/[locale]/(portal)/documents/[id]/page";
import {
  api,
  API_ERROR_CODES,
  ApiError,
  QUESTION_ERROR_CODES,
  resetSignInGuard,
  type Citation,
  type QuestionView,
} from "@/lib/api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

function wrap(ui: React.ReactElement, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui)}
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
  ai_provider: null,
  ai_verification: null,
  ...over,
});

afterEach(() => {
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
});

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
  it("no_source renders the localised notice, not an answer", async () => {
    const message = "Backend English sentence.";
    vi.spyOn(api, "ask").mockResolvedValue(view({ status: "no_source", message }));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />);
    await user.type(screen.getByRole("textbox"), "What is the fee?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    const notice = await screen.findByText(en.ask.notices.no_source);
    expect(en.ask.notices.no_source).toBe("No source found in this document.");
    expect(notice.closest("[data-testid=notice]")).not.toBeNull();
    expect(screen.queryByText(message)).not.toBeInTheDocument();
    expect(screen.queryByTestId("answer")).not.toBeInTheDocument();
  });

  it("refused is localised by status, never the backend's English sentence", async () => {
    vi.spyOn(api, "ask").mockResolvedValue(view({ status: "refused", message: "English text." }));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />, "ar");
    await user.type(screen.getByRole("textbox"), "س");
    await user.click(screen.getByRole("button", { name: ar.ask.submit }));
    expect(await screen.findByTestId("notice")).toHaveTextContent(ar.ask.notices.refused);
    expect(screen.queryByText("English text.")).not.toBeInTheDocument();
  });

  it("no_source is localised in Arabic", async () => {
    vi.spyOn(api, "ask").mockResolvedValue(view({ status: "no_source", message: "English." }));
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />, "ar");
    await user.type(screen.getByRole("textbox"), "س");
    await user.click(screen.getByRole("button", { name: ar.ask.submit }));
    const notice = await screen.findByTestId("notice");
    expect(notice).toHaveTextContent(ar.ask.notices.no_source);
    expect(within(notice).getByText(ar.ask.notices.no_source)).toHaveAttribute("dir", "auto");
  });

  it.each(QUESTION_ERROR_CODES)("error code %s is localised in both languages", async (code) => {
    for (const [locale, messages] of [
      ["en", en],
      ["ar", ar],
    ] as const) {
      vi.spyOn(api, "ask").mockResolvedValue(view({ status: "error", code, message: "English." }));
      const user = userEvent.setup();
      const { unmount } = wrap(<AskPanel documentId="d1" />, locale);
      await user.type(screen.getByRole("textbox"), "Q");
      await user.click(screen.getByRole("button", { name: messages.ask.submit }));
      const notice = await screen.findByTestId("notice");
      expect(notice).toHaveTextContent(messages.ask.notices[code]);
      expect(notice).toHaveAttribute("role", "alert");
      expect(notice).not.toHaveTextContent("English.");
      unmount();
    }
  });

  it("an error without a known code falls back to the backend message", async () => {
    const user = userEvent.setup();
    const ask = vi.spyOn(api, "ask");
    wrap(<AskPanel documentId="d1" />);
    for (const code of [null, "brand_new_code"]) {
      ask.mockResolvedValueOnce(view({ status: "error", code, message: "Something broke." }));
      await user.clear(screen.getByRole("textbox"));
      await user.type(screen.getByRole("textbox"), "Q");
      await user.click(screen.getByRole("button", { name: "Ask" }));
      expect(await screen.findByText("Something broke.")).toBeInTheDocument();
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

  it.each([
    ["en", "Verified quotes · Acme LLM"],
    ["ar", "اقتباسات مُتحقَّق منها · Acme LLM"],
  ] as const)("a quotes-verified answer names its provider (%s)", async (locale, label) => {
    vi.spyOn(api, "ask").mockResolvedValue(
      view({
        parts: [{ text: "Eighteen months.", citations: [cite()] }],
        ai_provider: "Acme LLM",
        ai_verification: "quotes",
      }),
    );
    const user = userEvent.setup();
    wrap(<AskPanel documentId="d1" />, locale);
    await user.type(screen.getByRole("textbox"), "Q");
    await user.click(screen.getByRole("button", { name: (locale === "ar" ? ar : en).ask.submit }));
    const answer = await screen.findByTestId("answer");
    const pill = within(answer).getByTestId("verified-quotes");
    expect(pill).toHaveTextContent(label);
    expect(pill.className).toContain("bg-tint-grey");
    // the provider's name keeps its own direction inside an Arabic sentence
    expect(within(pill).getByText("Acme LLM").tagName).toBe("BDI");
  });

  it.each([["native"], [null]] as const)(
    "an answer verified %s shows no source label",
    async (verification) => {
      vi.spyOn(api, "ask").mockResolvedValue(
        view({
          parts: [{ text: "Eighteen months.", citations: [cite()] }],
          ai_provider: "Claude",
          ai_verification: verification,
        }),
      );
      const user = userEvent.setup();
      wrap(<AskPanel documentId="d1" />);
      await user.type(screen.getByRole("textbox"), "Q");
      await user.click(screen.getByRole("button", { name: "Ask" }));
      await screen.findByTestId("answer");
      expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
      expect(screen.queryByText(/Verified quotes/)).not.toBeInTheDocument();
      expect(screen.queryByText("Claude")).not.toBeInTheDocument();
    },
  );

  it.each(["no_source", "refused", "error"] as const)(
    "a %s question never shows the source label",
    async (status) => {
      vi.spyOn(api, "ask").mockResolvedValue(
        view({
          status,
          code: status === "error" ? "answer_not_verified" : null,
          ai_provider: "Acme LLM",
          ai_verification: "quotes",
        }),
      );
      const user = userEvent.setup();
      wrap(<AskPanel documentId="d1" />);
      await user.type(screen.getByRole("textbox"), "Q");
      await user.click(screen.getByRole("button", { name: "Ask" }));
      await screen.findByTestId("notice");
      expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
      expect(screen.queryByText(/Acme LLM/)).not.toBeInTheDocument();
    },
  );

  it.each(["answer_not_verified", "scanned_needs_claude", "provider_not_passed", "provider_off"])(
    "the new reason %s is said in English and Arabic",
    async (code) => {
      for (const [locale, messages] of [
        ["en", en],
        ["ar", ar],
      ] as const) {
        vi.spyOn(api, "ask").mockResolvedValue(view({ status: "error", code, message: "English." }));
        const user = userEvent.setup();
        const { unmount } = wrap(<AskPanel documentId="d1" />, locale);
        await user.type(screen.getByRole("textbox"), "Q");
        await user.click(screen.getByRole("button", { name: messages.ask.submit }));
        const notice = await screen.findByTestId("notice");
        const said = (messages.ask.notices as Record<string, string>)[code];
        expect(said).toBeTruthy();
        expect(notice).toHaveTextContent(said);
        expect(notice).not.toHaveTextContent("English.");
        unmount();
      }
    },
  );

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

  it("an api error without a code shows the backend sentence", async () => {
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

  it.each(["not_pdf", "too_large", "too_many_pages", "duplicate"] as const)(
    "upload error %s is localised by code in both languages",
    async (code) => {
      for (const [locale, messages] of [
        ["en", en],
        ["ar", ar],
      ] as const) {
        stubFetch(422, { detail: "English backend sentence.", code });
        const { unmount } = wrap(<UploadButton onUploaded={() => {}} />, locale);
        const input = document.querySelector("input[type=file]") as HTMLInputElement;
        fireEvent.change(input, {
          target: { files: [new File(["x"], "plan.pdf", { type: "application/pdf" })] },
        });
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent(messages.documents.errors.codes[code]);
        expect(alert).not.toHaveTextContent("English backend sentence.");
        expect(alert).toHaveAttribute("dir", "auto");
        unmount();
      }
    },
  );

  it("an unknown upload error code falls back to the backend sentence", async () => {
    stubFetch(422, { detail: "Something new went wrong.", code: "brand_new" });
    wrap(<UploadButton onUploaded={() => {}} />, "ar");
    const input = document.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["x"], "plan.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something new went wrong.");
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
    kind: "tender",
    page_count: 3,
    has_text_layer: false,
    size_bytes: 10,
    uploaded_at: "2026-11-02T10:00:00Z",
  },
];

describe("document list", () => {
  it("renders selectable cards with a Scanned tag only on scanned documents", () => {
    wrap(<DocumentList documents={docs} selectedId="1" />);
    const cards = screen.getAllByRole("link");
    expect(cards.map((c) => c.getAttribute("href"))).toEqual(["/documents/1", "/documents/2"]);
    expect(cards[0]).toHaveAttribute("aria-current", "true");
    expect(cards[1]).not.toHaveAttribute("aria-current");
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getAllByText("Scanned")).toHaveLength(1);
    expect(within(cards[1]).getByText("Scanned")).toBeInTheDocument();
    // what the table's columns said: type, pages and upload date
    expect(cards[0]).toHaveTextContent("Contract");
    expect(cards[0]).toHaveTextContent("12 pages");
    expect(cards[0]).toHaveTextContent("Nov 1, 2026");
    expect(cards[1]).toHaveTextContent("Tender");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("renders the empty state", () => {
    wrap(<DocumentList documents={[]} />);
    expect(screen.getByRole("heading", { name: "Upload your first contract" })).toBeInTheDocument();
    expect(screen.getByText(en.documents.empty.body)).toBeInTheDocument();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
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
  const settle = () => new Promise((r) => setTimeout(r, 50));
  const params = (id: string) =>
    Object.assign(Promise.resolve({ id }), { status: "fulfilled", value: { id } });
  const mockDetail = () =>
    vi
      .spyOn(api, "getDocument")
      .mockImplementation(async (id) => docs.find((d) => d.id === id) ?? docs[0]);

  it.each([
    ["401", new ApiError(401, null, "session_expired")],
    ["500", new ApiError(500, null)],
  ])("shows an alert, not the empty state, when the list fails (%s)", async (_n, error) => {
    vi.spyOn(api, "listDocuments").mockRejectedValue(error);
    wrap(<DocumentsPage />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(empty)).not.toBeInTheDocument();
  });

  it("shows the empty state for an empty list, with the upload still there", async () => {
    // a contracts manager may upload (an unsigned JWT: the UI only reads the payload)
    const part = (value: object) => btoa(JSON.stringify(value)).replace(/=+$/, "");
    const token = `${part({ alg: "none" })}.${part({ realm_access: { roles: ["contracts_manager"] } })}.sig`;
    vi.mocked(getAccessToken).mockImplementation(async () => token);
    onTestFinished(() => {
      vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
    });
    vi.spyOn(api, "listDocuments").mockResolvedValue([]);
    const get = vi.spyOn(api, "getDocument");
    wrap(<DocumentsPage />);
    expect(await screen.findByRole("heading", { name: empty })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: en.documents.upload })).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });

  it("lists the documents as cards in the labelled region, the first one shown beside them", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue(docs);
    const get = mockDetail();
    wrap(<DocumentsPage />);
    const region = await screen.findByRole("region", { name: en.documents.title });
    const cards = within(region).getAllByRole("link");
    expect(cards).toHaveLength(2);
    // shown by default: looks chosen on wide screens, but is not current
    expect(cards[0]).not.toHaveAttribute("aria-current");
    expect(cards[0]).toHaveClass("lg:border-lapis");
    // choosing another card goes to its address
    expect(cards[1]).toHaveAttribute("href", "/documents/2");
    expect(cards[1]).not.toHaveAttribute("aria-current");
    // the detail: what the document page showed, title, pages and the ask panel
    expect(await screen.findByRole("heading", { level: 2, name: "Main contract" })).toBeVisible();
    expect(screen.getAllByText("12 pages")).toHaveLength(2); // card and header
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.documents.title);
    expect(screen.getByRole("button", { name: en.ask.submit })).toBeInTheDocument();
    await settle();
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("1");
  });

  it("the search box filters the cards", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue(docs);
    mockDetail();
    wrap(<DocumentsPage />);
    const region = await screen.findByRole("region", { name: en.documents.title });
    await userEvent.type(
      within(region).getByRole("searchbox", { name: en.documents.find }),
      "main",
    );
    // the cards carry the search, so it survives choosing one
    expect(within(region).getAllByRole("link").map((c) => c.getAttribute("href"))).toEqual([
      "/documents/1?q=main",
    ]);
  });

  it("the search lives in the address: cards and the way back keep it", async () => {
    window.history.replaceState(null, "", "/documents?q=main");
    onTestFinished(() => window.history.replaceState(null, "", "/"));
    vi.spyOn(api, "listDocuments").mockResolvedValue(docs);
    mockDetail();
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams("q=main") as never}>
        <Suspense fallback={null}>
          <DocumentPage params={params("1")} />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
    const region = await screen.findByRole("region", { name: en.documents.title });
    await waitFor(() =>
      expect(within(region).getAllByRole("link").map((c) => c.getAttribute("href"))).toEqual([
        "/documents/1?q=main",
      ]),
    );
    expect(within(region).getByRole("searchbox", { name: en.documents.find })).toHaveValue("main");
    expect(screen.getByRole("link", { name: en.documents.back })).toHaveAttribute(
      "href",
      "/documents?q=main",
    );
    // typing writes the address
    await userEvent.clear(within(region).getByRole("searchbox", { name: en.documents.find }));
    await userEvent.type(within(region).getByRole("searchbox", { name: en.documents.find }), "scan");
    expect(window.location.search).toBe("?q=scan");
  });

  it("announces loading beside the skeleton", async () => {
    vi.spyOn(api, "listDocuments").mockReturnValue(new Promise(() => {}));
    wrap(<DocumentsPage />);
    expect(await screen.findByRole("status")).toHaveTextContent(en.documents.loading);
  });

  it("a failed reload keeps the list under the notice", async () => {
    const part = (value: object) => btoa(JSON.stringify(value)).replace(/=+$/, "");
    const token = `${part({ alg: "none" })}.${part({ realm_access: { roles: ["contracts_manager"] } })}.sig`;
    vi.mocked(getAccessToken).mockImplementation(async () => token);
    onTestFinished(() => {
      vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
    });
    vi.spyOn(api, "listDocuments")
      .mockResolvedValueOnce(docs)
      .mockRejectedValue(new ApiError(500, null));
    vi.spyOn(api, "uploadDocument").mockResolvedValue(docs[0]);
    mockDetail();
    wrap(<DocumentsPage />);
    const region = await screen.findByRole("region", { name: en.documents.title });
    await screen.findByRole("button", { name: en.documents.upload });
    fireEvent.change(document.querySelector("input[type=file]")!, {
      target: { files: [new File(["x"], "plan.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(region).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: en.documents.title })).getAllByRole("link"),
    ).toHaveLength(2);
  });

  it("a document's address shows the list and that document together", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue(docs);
    const get = mockDetail();
    wrap(
      <Suspense fallback={null}>
        <DocumentPage params={params("2")} />
      </Suspense>,
    );
    const region = await screen.findByRole("region", { name: en.documents.title });
    await waitFor(() =>
      expect(within(region).getByRole("link", { current: true })).toHaveAttribute(
        "href",
        "/documents/2",
      ),
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Scan" })).toBeVisible();
    expect(screen.getAllByText("3 pages")).toHaveLength(2); // card and header
    expect(screen.getAllByText("Scanned")).toHaveLength(2); // card and header
    expect(screen.getByRole("link", { name: en.documents.back })).toHaveAttribute(
      "href",
      "/documents",
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    await settle();
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("2");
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
    expect(await screen.findByTestId("notice")).toHaveTextContent(en.ask.notices.no_source);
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
    vi.spyOn(api, "listDocuments").mockResolvedValue([]);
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

describe("auth failures that are not a session problem", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(signIn).mockClear();
    resetSignInGuard();
    window.history.pushState({}, "", "/");
  });

  it.each([
    [403, "Your account isn't linked to a company. Contact your administrator.", "no_company"],
    [503, "The sign-in service is unavailable. Try again in a few minutes.", "sign_in_unavailable"],
  ] as const)(
    "a %s shows its localised message and does not redirect",
    async (status, detail, code) => {
      window.history.pushState({}, "", "/ar/documents");
      vi.stubGlobal(
        "fetch",
        vi.fn(async () => new Response(JSON.stringify({ detail }), { status })),
      );
      wrap(<DocumentsPage />, "ar");
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent(ar.documents.errors.codes[code]);
      expect(alert).not.toHaveTextContent(detail);
      expect(signIn).not.toHaveBeenCalled();
      expect(within(alert).queryByRole("button")).not.toBeInTheDocument();
    },
  );

  it("the english sentences match the backend's", () => {
    expect(en.documents.errors.codes.no_company).toBe(
      "Your account isn't linked to a company. Contact your administrator.",
    );
    expect(en.documents.errors.codes.sign_in_unavailable).toBe(
      "The sign-in service is unavailable. Try again in a few minutes.",
    );
  });
});

describe("sign-in loop protection", () => {
  const MARKER = "bina.signInStartedAt";
  const unauthorized = () =>
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: "Sign in to continue." }), { status: 401 }),
      ),
    );

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(signIn).mockClear();
    resetSignInGuard();
    window.history.pushState({}, "", "/");
  });

  it("the first 401 redirects and remembers that sign-in started", async () => {
    window.history.pushState({}, "", "/en/documents");
    unauthorized();
    const err = await api.listDocuments().catch((e) => e);
    expect(err.code).toBe("session_expired");
    expect(signIn).toHaveBeenCalledTimes(1);
    expect(window.sessionStorage.getItem(MARKER)).not.toBeNull();
  });

  it("a 401 right after returning from sign-in shows a manual sign-in action instead", async () => {
    window.history.pushState({}, "", "/ar/documents");
    window.sessionStorage.setItem(MARKER, String(Date.now() - 5_000)); // set before the redirect
    unauthorized();
    wrap(<DocumentsPage />, "ar");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(ar.documents.errors.sessionExpired);
    expect(signIn).not.toHaveBeenCalled(); // no automatic redirect: that would loop

    const button = within(alert).getByRole("button", { name: ar.documents.errors.signInAgain });
    await userEvent.setup().click(button);
    expect(signIn).toHaveBeenCalledWith({ locale: "ar", returnTo: "/documents" });
  });

  it("an old marker does not block the automatic redirect", async () => {
    window.history.pushState({}, "", "/en/documents");
    window.sessionStorage.setItem(MARKER, String(Date.now() - 60 * 60 * 1000));
    unauthorized();
    const err = await api.listDocuments().catch((e) => e);
    expect(err.code).toBe("session_expired");
    expect(signIn).toHaveBeenCalledTimes(1);
  });

  it("one successful call clears the marker, so a later 401 redirects again", async () => {
    window.history.pushState({}, "", "/en/documents");
    window.sessionStorage.setItem(MARKER, String(Date.now()));
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200 })),
    );
    await api.listDocuments();
    expect(window.sessionStorage.getItem(MARKER)).toBeNull();

    unauthorized();
    const err = await api.listDocuments().catch((e) => e);
    expect(err.code).toBe("session_expired");
    expect(signIn).toHaveBeenCalledTimes(1);
  });

  it("a failed call does not clear the marker", async () => {
    window.sessionStorage.setItem(MARKER, String(Date.now()));
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 500 })),
    );
    await api.listDocuments().catch(() => {});
    expect(window.sessionStorage.getItem(MARKER)).not.toBeNull();
  });
});

describe("localised strings", () => {
  it.each([
    ["en", en],
    ["ar", ar],
  ] as const)("%s has a sentence for every code the UI localises", (_locale, messages) => {
    for (const code of API_ERROR_CODES) {
      expect(messages.documents.errors.codes[code]).toBeTruthy();
    }
    for (const key of [...QUESTION_ERROR_CODES, "no_source", "refused"] as const) {
      expect(messages.ask.notices[key]).toBeTruthy();
    }
    expect(messages.documents.errors.signInAgain).toBeTruthy();
  });
});

describe("documents dashboard and filters", () => {
  const mixed = [
    ...docs,
    { ...docs[0], id: "3", title: "Second contract", uploaded_at: "2026-11-10T10:00:00Z" },
    { ...docs[0], id: "4", title: "Letter", kind: "correspondence", has_text_layer: false },
  ];
  const open = async (query = "") => {
    window.history.replaceState(null, "", `/documents${query}`);
    onTestFinished(() => window.history.replaceState(null, "", "/"));
    vi.spyOn(api, "listDocuments").mockResolvedValue(mixed);
    vi.spyOn(api, "getDocument").mockImplementation(async (id) => mixed.find((d) => d.id === id)!);
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        <DocumentsPage />
      </SearchParamsContext.Provider>,
    );
    return screen.findByRole("region", { name: en.documents.title });
  };
  const strip = () => screen.getByRole("region", { name: en.documents.summaryLabel });
  const card = (name: string) => within(strip()).getByRole("button", { name: new RegExp(name) });
  const rows = () => within(screen.getByTestId("document-list")).getAllByRole("link");

  it("summarises a mixed list", () => {
    expect(summariseDocuments(mixed)).toEqual({
      total: 4,
      byKind: { contract: 2, tender: 1, correspondence: 1, other: 0 },
      noText: 2,
    });
  });

  it("shows the cards' values, and clicking Contract filters to the card's count", async () => {
    await open();
    await waitFor(() => expect(card("Contracts")).toHaveTextContent("2"));
    expect(card("Tenders")).toHaveTextContent("1");
    expect(card("No text")).toHaveTextContent("2");
    await userEvent.click(card("Contracts"));
    expect(window.location.search).toBe("?kind=contract");
    expect(card("Contracts")).toHaveAttribute("aria-pressed", "true");
    expect(rows()).toHaveLength(2);
    // another card's count follows the kind filter; its own key is ignored
    expect(card("No text")).toHaveTextContent("0");
    expect(card("Tenders")).toHaveTextContent("1");
  });

  it("?text=none keeps only documents without a text layer", async () => {
    await open("?text=none");
    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(rows().map((r) => r.getAttribute("href"))).toEqual([
      "/documents/2?text=none",
      "/documents/4?text=none",
    ]);
    expect(card("No text")).toHaveAttribute("aria-pressed", "true");
    expect(card("No text")).toHaveTextContent("2");
  });

  it("ignores a bad kind and a reversed range", async () => {
    await open("?kind=bogus&from=2026-12-01&to=2026-11-01");
    await waitFor(() => expect(rows()).toHaveLength(4));
  });

  it("keeps the documents uploaded inside the range, both days included", async () => {
    await open("?from=2026-11-10&to=2026-11-10");
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0]).toHaveAttribute("href", "/documents/3?from=2026-11-10&to=2026-11-10");
  });

  it("shows no-match words, not the upload prompt, when a filter empties the list", async () => {
    await open("?kind=other");
    expect(await screen.findByText(en.listDetail.noMatches)).toBeInTheDocument();
    expect(screen.queryByText(en.documents.empty.title)).not.toBeInTheDocument();
  });
});
