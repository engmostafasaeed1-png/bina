import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import { estimateUsd } from "@/components/tenders/ai-parts";
import {
  RUN_POLL_MS,
  tendersApi,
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

/** A reader. */
const TOKEN = `x.${btoa(JSON.stringify({ realm_access: { roles: ["viewer"] } }))}.y`;
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => TOKEN),
  signIn: vi.fn(async () => {}),
}));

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

beforeEach(() => {
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender());
  vi.spyOn(tendersApi, "listThreads").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listConversations").mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the earlier questions (read only, under the agent)", () => {
  it("?tab=assistant opens the agent tab with the old threads read only", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([question()]);
    wrap();

    expect(await screen.findByRole("heading", { name: en.tenders.agent.heading })).toBeVisible();
    const earlier = await screen.findByTestId("earlier-questions");
    expect(
      within(earlier).getByRole("heading", { name: en.tenders.assistant.heading }),
    ).toBeVisible();
    expect(await within(earlier).findByText("Beta Co excluded the lifts.")).toBeVisible();
    expect(
      within(earlier).getByRole("list", { name: en.tenders.assistant.questionsLabel }),
    ).toBeVisible();
    // Read only: nothing to ask with inside the old threads.
    expect(within(earlier).queryByRole("textbox")).toBeNull();
    fireEvent.click(within(earlier).getByRole("button", { name: /p. 2/ }));
    expect(within(earlier).getByText("Lifts are excluded from our price.")).toBeVisible();
  });

  it("shows nothing when the tender has no earlier questions", async () => {
    wrap();
    expect(await screen.findByRole("heading", { name: en.tenders.agent.heading })).toBeVisible();
    await act(async () => {});
    expect(screen.queryByTestId("earlier-questions")).toBeNull();
  });

  it("a question queued before the switch is polled to its answer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    const list = vi
      .spyOn(tendersApi, "listQuestions")
      .mockResolvedValueOnce([question({ answer: null, run: run({ status: "running" }) })])
      .mockResolvedValue([question()]);
    wrap();
    expect(await screen.findByText(en.tenders.assistant.running)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(await screen.findByText("Beta Co excluded the lifts.")).toBeVisible();
    expect(list).toHaveBeenCalledWith("t1", "th1");
  });

  it("shows a failed answer's reason", async () => {
    vi.spyOn(tendersApi, "listThreads").mockResolvedValue([thread()]);
    vi.spyOn(tendersApi, "listQuestions").mockResolvedValue([
      question({ answer: null, run: run({ status: "failed", error_code: "empty_answer" }) }),
    ]);
    wrap();
    expect(await screen.findByText(en.tenders.failed.empty_answer)).toBeVisible();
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
    expect(screen.getByRole("heading", { name: ar.tenders.assistant.heading })).toBeVisible();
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
