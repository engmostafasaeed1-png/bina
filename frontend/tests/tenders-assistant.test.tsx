import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import { estimateUsd } from "@/components/tenders/Assistant";
import { ApiError } from "@/lib/api";
import {
  RUN_POLL_MS,
  tendersApi,
  type AiEstimate,
  type QuestionView,
  type RunView,
  type TenderView,
  type ThreadView,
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

/** A reader: asking needs no edit role. */
const TOKEN = `x.${btoa(JSON.stringify({ realm_access: { roles: ["viewer"] } }))}.y`;
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => TOKEN),
  signIn: vi.fn(async () => {}),
}));

const A = en.tenders.assistant;

function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams("tab=assistant") as never}>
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

const run = (over: Partial<RunView> = {}): RunView => ({
  id: "r1",
  tender_id: "t1",
  bid_id: null,
  kind: "tender_question",
  status: "done",
  error_code: null,
  model: "claude",
  provider: "anthropic",
  uncited_count: 0,
  invalid_count: 0,
  unverified_count: 0,
  requested_by: "u1",
  created_at: "2026-11-30T08:00:00Z",
  finished_at: null,
  ...over,
});

const question = (over: Partial<QuestionView> = {}): QuestionView => ({
  id: "q1",
  thread_id: "th1",
  question: "Which bidders excluded items?",
  language: "en",
  answer: {
    parts: [
      {
        text: "Beta Co excluded the lifts.",
        citations: [
          {
            document_id: "doc-letter",
            document_title: "Beta letter",
            start_page: 2,
            end_page: 2,
            cited_text: "Lifts are excluded from our price.",
          },
        ],
      },
    ],
  },
  run: run(),
  asked_by: "u1",
  created_at: "2026-11-30T08:00:00Z",
  ...over,
});

const thread = (over: Partial<ThreadView> = {}): ThreadView => ({
  thread_id: "th1",
  first_question: "Which bidders excluded items?",
  count: 1,
  last_at: "2026-11-30T08:00:00Z",
  ...over,
});

const estimate = (usd: string | null): AiEstimate => ({
  label: "estimate",
  kinds: {
    tender_question: { input_tokens: 1000, output_tokens: 1500, usd, model: usd ? "m" : null },
  },
});

beforeEach(() => {
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender());
  vi.spyOn(tendersApi, "listThreads").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([]);
  vi.spyOn(tendersApi, "getAiEstimate").mockResolvedValue(estimate("0.4012"));
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const box = () => screen.findByRole("textbox", { name: A.label });

describe("the tender assistant", () => {
  it("asks, shows the pending state, then polls to the answer with citations", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const pending = question({ answer: null, run: run({ status: "running" }) });
    const ask = vi.spyOn(tendersApi, "askQuestion").mockResolvedValue(pending);
    const list = vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([question()]);
    wrap();

    fireEvent.change(await box(), { target: { value: "  Which bidders excluded items? " } });
    fireEvent.click(screen.getByRole("button", { name: A.ask }));

    expect(await screen.findByText(A.running)).toBeVisible();
    expect(ask).toHaveBeenCalledWith("t1", "Which bidders excluded items?", undefined);
    expect(screen.getByRole("button", { name: A.ask })).toBeDisabled();
    expect(screen.getByText(A.waitForAnswer)).toBeVisible();
    // The thread just asked in is not read again until the poll.
    expect(list).not.toHaveBeenCalled();

    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(list).toHaveBeenCalledWith("t1", "th1");
    expect(await screen.findByText("Beta Co excluded the lifts.")).toBeVisible();
    expect(screen.queryByText(A.running)).toBeNull();
    // Answered: no more polling.
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS * 3));
    expect(list).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /p. 2/ }));
    expect(screen.getByText("Lifts are excluded from our price.")).toBeVisible();
    expect(screen.getByRole("textbox", { name: A.followUp })).toBeVisible();
  });

  it("shows a failed answer's reason", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([
      question({ answer: null, run: run({ status: "failed", error_code: "empty_answer" }) }),
    ]);
    wrap();
    expect(await screen.findByText(en.tenders.failed.empty_answer)).toBeVisible();
  });

  it("opens the latest thread; a follow-up names it; New thread starts fresh", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([question()]);
    const ask = vi
      .spyOn(tendersApi, "askQuestion")
      .mockResolvedValue(question({ id: "q9", thread_id: "th9", question: "Fresh one" }));
    wrap();

    expect(await screen.findByText("Beta Co excluded the lifts.")).toBeVisible();
    expect(screen.queryByTestId("suggestions")).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: A.followUp }), {
      target: { value: "And the next?" },
    });
    fireEvent.click(screen.getByRole("button", { name: A.newThread }));

    expect(screen.queryByTestId("conversation")).toBeNull();
    const fresh = await box();
    expect(fresh).toHaveValue("");
    expect(screen.getByTestId("suggestions")).toBeVisible();

    fireEvent.change(fresh, { target: { value: "Fresh one" } });
    fireEvent.click(screen.getByRole("button", { name: A.ask }));
    expect(await screen.findByText("Fresh one")).toBeVisible();
    expect(ask).toHaveBeenCalledWith("t1", "Fresh one", undefined);
    expect(screen.getAllByTestId("question")).toHaveLength(1);
  });

  it("a follow-up is asked in the open thread", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([question()]);
    const ask = vi
      .spyOn(tendersApi, "askQuestion")
      .mockResolvedValue(question({ id: "q2", question: "And the next?" }));
    wrap();
    fireEvent.change(await screen.findByRole("textbox", { name: A.followUp }), {
      target: { value: "And the next?" },
    });
    fireEvent.click(screen.getByRole("button", { name: A.ask }));
    expect(await screen.findByText("And the next?")).toBeVisible();
    expect(ask).toHaveBeenCalledWith("t1", "And the next?", "th1");
    expect(screen.getAllByTestId("question")).toHaveLength(2);
  });

  it("switches threads from the list", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([
      thread(),
      thread({ thread_id: "th2", first_question: "Why is Alpha lowest?", count: 2 }),
    ]);
    const list = vi.spyOn(tendersApi, "listQuestions").mockImplementation(async (_t, threadId) =>
      threadId === "th2"
        ? [
            question({
              id: "q2",
              thread_id: "th2",
              question: "Why is Alpha lowest?",
              answer: { parts: [{ text: "Alpha left out the prelims.", citations: [] }] },
            }),
          ]
        : [question()],
    );
    wrap();

    const threads = await screen.findByTestId("threads");
    expect(await screen.findByText("Beta Co excluded the lifts.")).toBeVisible();
    const second = within(threads).getByRole("button", { name: /Why is Alpha lowest\?/ });
    expect(second).toHaveTextContent("2 questions");
    fireEvent.click(second);

    expect(await screen.findByText("Alpha left out the prelims.")).toBeVisible();
    expect(screen.queryByText("Beta Co excluded the lifts.")).toBeNull();
    expect(list).toHaveBeenLastCalledWith("t1", "th2");
    expect(second).toHaveAttribute("aria-current", "true");
  });

  it("renders an Arabic answer right to left", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([
      question({
        question: "من استثنى بنودًا؟",
        language: "ar",
        answer: { parts: [{ text: "استثنت شركة بيتا المصاعد.", citations: [] }] },
      }),
    ]);
    wrap();
    const text = await screen.findByText("استثنت شركة بيتا المصاعد.");
    const answer = text.closest("[data-testid=answer]");
    expect(answer).toHaveAttribute("dir", "rtl");
    expect(answer).toHaveAttribute("lang", "ar");
  });

  it("an English answer stays left to right in the Arabic UI", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([question()]);
    wrap("ar");
    const text = await screen.findByText("Beta Co excluded the lifts.");
    expect(text.closest("[data-testid=answer]")).toHaveAttribute("dir", "ltr");
    expect(screen.getByRole("button", { name: ar.tenders.assistant.newThread })).toBeVisible();
  });

  it("says a thread is still being answered (409 run_in_progress)", async () => {
    vi.spyOn(tendersApi, "askQuestion").mockRejectedValue(
      new ApiError(409, "already running", "run_in_progress"),
    );
    wrap();
    fireEvent.change(await box(), { target: { value: "Anything?" } });
    fireEvent.click(screen.getByRole("button", { name: A.ask }));
    expect(await screen.findByText(en.tenders.errors.run_in_progress)).toBeVisible();
    expect(await box()).toHaveValue("Anything?");
  });

  it("a suggested question fills the box", async () => {
    wrap();
    const suggestions = await screen.findByTestId("suggestions");
    fireEvent.click(within(suggestions).getByRole("button", { name: A.suggestions.lowest }));
    expect(await box()).toHaveValue(A.suggestions.lowest);
    expect(within(suggestions).getAllByRole("button")).toHaveLength(5);
  });

  it("shows the estimate beside Ask, and none without a price", async () => {
    wrap();
    expect(await screen.findByTestId("estimate")).toHaveTextContent("≈ $0.40");
  });

  it("hides the estimate when the price is unknown", async () => {
    const est = vi.spyOn(tendersApi, "getAiEstimate").mockResolvedValue(estimate(null));
    wrap();
    await box();
    await act(async () => {});
    expect(est).toHaveBeenCalledWith("t1");
    expect(screen.queryByTestId("estimate")).toBeNull();
  });

  it("a decided tender still takes questions", async () => {
    vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender({ status: "awarded" }));
    wrap();
    fireEvent.change(await box(), { target: { value: "Why?" } });
    expect(screen.getByRole("button", { name: A.ask })).toBeEnabled();
  });
});

describe("estimateUsd", () => {
  it("rounds to cents and keeps zero", () => {
    expect(estimateUsd("0.4012")).toBe("0.40");
    expect(estimateUsd("0")).toBe("0.00");
    expect(estimateUsd(null)).toBeNull();
    expect(estimateUsd(undefined)).toBeNull();
  });
});
