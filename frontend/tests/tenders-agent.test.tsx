import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import TenderPage from "@/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page";
import { flagSegments, stepsOf } from "@/components/tenders/AgentMessage";
import type { AgentStreamEnd, AgentStreamEvent, StreamOptions } from "@/lib/agent-stream";
import { streamAgentEvents } from "@/lib/agent-stream";
import { ApiError } from "@/lib/api";
import {
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  TENDER_ERROR_CODES,
  tendersApi,
  type AgentActionView,
  type AgentConversationDetail,
  type AgentConversationView,
  type AgentMessageView,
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

/** The signed-in user's roles: an editor of tenders unless a test says. */
const who = vi.hoisted(() => ({ roles: ["contracts_manager"] as string[] }));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(
    async () => `x.${btoa(JSON.stringify({ realm_access: { roles: who.roles } }))}.y`,
  ),
  signIn: vi.fn(async () => {}),
}));

/** The open streams: a test sends their events and ends them. */
type Stream = {
  id: string;
  options: StreamOptions;
  end: (how: AgentStreamEnd) => void;
};
const streams = vi.hoisted(() => [] as Stream[]);
vi.mock("@/lib/agent-stream", async (original) => ({
  ...(await original<typeof import("@/lib/agent-stream")>()),
  streamAgentEvents: vi.fn(
    (id: string, options: StreamOptions) =>
      new Promise<AgentStreamEnd>((resolve) => {
        streams.push({ id, options, end: resolve });
        options.signal?.addEventListener("abort", () => resolve("aborted"));
      }),
  ),
}));

const G = en.tenders.agent;

function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(locale: "en" | "ar" = "en", query = "tab=agent") {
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

const conversation = (over: Partial<AgentConversationView> = {}): AgentConversationView => ({
  id: "c1",
  tender_id: "t1",
  title: "Why is Beta lowest?",
  language: "en",
  created_by: "u1",
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-01T08:00:00Z",
  running: false,
  ...over,
});

const userMessage = (text: string, over: Partial<AgentMessageView> = {}): AgentMessageView => ({
  id: "m1",
  seq: 1,
  role: "user",
  status: "done",
  error_code: null,
  content: { text, user: "u1", can_act: true },
  figure_flags: [],
  model: null,
  provider: null,
  created_at: "2026-12-01T08:00:00Z",
  reviews: [],
  review: { running: false, error_code: null },
  ...over,
});

const answer = (over: Partial<AgentMessageView> = {}): AgentMessageView => ({
  id: "m2",
  seq: 2,
  role: "assistant",
  status: "done",
  error_code: null,
  content: {
    text: "Beta is lowest at 1,200,000 SAR. That is 12% below Alpha.",
    steps: [
      { text: "", tool_calls: [{ id: "c-1", name: "get_levelling", input: {} }] },
      {
        tool_results: [{ call_id: "c-1", name: "get_levelling", content: "{}", is_error: false }],
      },
    ],
    recommends: null,
    stop: "end_turn",
  },
  figure_flags: [],
  model: "claude-sonnet",
  provider: "anthropic",
  created_at: "2026-12-01T08:00:01Z",
  reviews: [],
  review: { running: false, error_code: null },
  ...over,
});

const action = (over: Partial<AgentActionView> = {}): AgentActionView => ({
  id: "a1",
  message_id: "m2",
  tool: "run_risk_check",
  input: { bid_id: "bid-2", bid_ref: "B2" },
  estimate: {
    input_tokens: 1000,
    output_tokens: 500,
    usd: "0.4012",
    model: "claude",
    label: "estimate",
  },
  untrusted_context: false,
  status: "proposed",
  run: null,
  decided_by: null,
  decided_at: null,
  created_at: "2026-12-01T08:00:02Z",
  ...over,
});

const detail = (
  messages: AgentMessageView[],
  actions: AgentActionView[] = [],
  over: Partial<AgentConversationView> = {},
): AgentConversationDetail => ({ conversation: conversation(over), messages, actions });

const event = (id: number, type: AgentStreamEvent["type"], data: object): AgentStreamEvent => ({
  id,
  type,
  data: data as Record<string, unknown>,
});

beforeEach(() => {
  streams.length = 0;
  who.roles = ["contracts_manager"];
  vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender());
  vi.spyOn(tendersApi, "listThreads").mockResolvedValue([]);
  vi.spyOn(tendersApi, "listConversations").mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const box = () => screen.findByRole("textbox", { name: G.label });

describe("the agent tab", () => {
  it("replaces the assistant tab; ?tab=assistant still opens it", async () => {
    wrap("en", "tab=assistant");
    expect(await screen.findByRole("heading", { name: G.heading })).toBeVisible();
    const nav = screen.getByRole("navigation", { name: en.tenders.page.tabsLabel });
    const agent = within(nav).getByRole("link", { name: en.tenders.tabs.agent });
    expect(agent).toHaveAttribute("aria-current", "page");
    expect(agent).toHaveAttribute("href", "/projects/p1/tenders/t1?tab=agent");
  });

  it("a new conversation offers suggested prompts that fill the box", async () => {
    wrap();
    const suggestions = await screen.findByTestId("suggestions");
    expect(within(suggestions).getAllByRole("button")).toHaveLength(5);
    fireEvent.click(within(suggestions).getByRole("button", { name: G.suggestions.ranking }));
    expect(await box()).toHaveValue(G.suggestions.ranking);
    expect(screen.getByText(G.noConversations)).toBeVisible();
    expect(suggestions).toHaveAccessibleName(G.suggested);
  });

  it("sends the first message, streams the answer live, then shows the stored turn", async () => {
    const created = conversation({ title: "Why is Beta lowest?" });
    const create = vi.spyOn(tendersApi, "createConversation").mockResolvedValue(created);
    const send = vi
      .spyOn(tendersApi, "sendAgentMessage")
      .mockResolvedValue({ message_id: "m2", user_message_id: "m1" });
    const streaming = answer({ status: "streaming", content: {}, model: null });
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(detail([userMessage("Why is Beta lowest?"), streaming]));
    wrap();

    fireEvent.change(await box(), { target: { value: "  Why is Beta lowest? " } });
    fireEvent.click(screen.getByRole("button", { name: G.send }));

    await waitFor(() => expect(streams).toHaveLength(1));
    expect(create).toHaveBeenCalledWith("t1", { language: "en" });
    expect(send).toHaveBeenCalledWith("c1", "Why is Beta lowest?");
    expect(streams[0].id).toBe("m2");
    expect(streams[0].options.after ?? 0).toBe(0);
    expect(await screen.findByText(G.waitForAnswer)).toBeVisible();
    expect(screen.getByRole("button", { name: G.send })).toBeDisabled();
    // the new conversation is listed and open
    const list = await screen.findByTestId("conversations");
    expect(within(list).getByRole("button", { name: /Why is Beta lowest\?/ })).toHaveAttribute(
      "aria-current",
      "true",
    );

    act(() => {
      streams[0].options.onEvent(
        event(1, "step", { call_id: "c-1", tool: "get_levelling", kind: "read", label: "x" }),
      );
      streams[0].options.onEvent(event(2, "text", { text: "Beta is lowest" }));
      streams[0].options.onEvent(event(3, "text", { text: " at 1,200,000 SAR." }));
    });
    const live = screen.getByTestId("answer");
    // the streamed text is not announced piece by piece: one status line says when it ends
    expect(live).not.toHaveAttribute("aria-live");
    expect(live).toHaveAttribute("aria-busy", "true");
    expect(screen.getByTestId("agent-announce")).toHaveTextContent("");
    expect(screen.getByRole("button", { name: G.send })).toHaveAccessibleDescription(
      G.waitForAnswer,
    );
    expect(screen.getByTestId("agent-conversation")).toHaveAccessibleName(G.messagesLabel);
    expect(screen.getByTestId("conversations")).toHaveAccessibleName(G.conversations);
    expect(live).toHaveTextContent("Beta is lowest at 1,200,000 SAR.");
    // the step chips are open while the turn streams
    expect(screen.getByText(G.tools.get_levelling)).toBeVisible();

    get.mockResolvedValue(detail([userMessage("Why is Beta lowest?"), answer()]));
    await act(async () => streams[0].end("done"));
    expect(
      await screen.findByText("Beta is lowest at 1,200,000 SAR. That is 12% below Alpha."),
    ).toBeVisible();
    expect(screen.getByTestId("answer")).toHaveAttribute("aria-busy", "false");
    expect(screen.getByTestId("agent-announce")).toHaveTextContent(G.announceDone);
    expect(screen.getByTestId("model-badge")).toHaveTextContent("Model: claude-sonnet");
    expect(screen.queryByText(G.waitForAnswer)).toBeNull();
  });

  it("step chips fold behind a toggle once the turn is stored", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const steps = answer().content.steps!;
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([
        userMessage("Why?"),
        answer({
          content: {
            ...answer().content,
            steps: [
              ...steps,
              { tool_calls: [{ id: "c-2", name: "calculate", input: { expression: "1/0" } }] },
              {
                tool_results: [
                  { call_id: "c-2", name: "calculate", content: "{}", is_error: true },
                ],
              },
            ],
          },
        }),
      ]),
    );
    wrap();
    const toggle = await screen.findByRole("button", { name: "2 steps" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(G.tools.get_levelling)).toBeNull();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const chips = screen.getAllByTestId("step-chip");
    expect(chips.map((c) => c.textContent)).toEqual([
      G.tools.get_levelling,
      `${G.tools.calculate} — ${G.stepFailed}`,
    ]);
  });

  it("underlines unverified figures with their tooltip", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const text = "Beta is lowest at 1,200,000 SAR. That is 12% below Alpha.";
    const start = text.indexOf("That");
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([
        userMessage("Why?"),
        answer({
          figure_flags: [{ start, end: text.length, sentence: text.slice(start), figures: ["12"] }],
        }),
      ]),
    );
    wrap();
    const flag = await screen.findByTestId("figure-flag");
    expect(flag).toHaveTextContent("That is 12% below Alpha.");
    expect(flag).toHaveAttribute("title", G.flag);
    expect(screen.getByTestId("flags-note")).toHaveTextContent("1 sentence has a figure");
    expect(screen.getByTestId("answer")).toHaveTextContent(text); // nothing dropped
  });

  it("an editor confirms a proposed action; the card shows its input and estimate", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(detail([userMessage("Check B2"), answer()], [action()]));
    const confirm = vi
      .spyOn(tendersApi, "confirmAgentAction")
      .mockResolvedValue(action({ status: "confirmed" }));
    wrap();

    const card = await screen.findByTestId("action-card");
    expect(within(card).getByText(new RegExp(G.action.tools.run_risk_check))).toBeVisible();
    const input = within(card).getByTestId("action-input");
    expect(input).toHaveTextContent(`${G.action.fields.bid_ref}B2`);
    expect(input).toHaveTextContent(`${G.action.fields.bid_id}bid-2`);
    expect(within(card).getByTestId("action-estimate")).toHaveTextContent("≈ $0.40");
    expect(within(card).queryByTestId("untrusted")).toBeNull();

    get.mockResolvedValue(
      detail([userMessage("Check B2"), answer()], [action({ status: "confirmed" })]),
    );
    fireEvent.click(within(card).getByRole("button", { name: G.action.confirm }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("a1"));
    expect(await within(card).findByText(G.action.status.confirmed)).toBeVisible();
    expect(within(card).queryByRole("button", { name: G.action.confirm })).toBeNull();
  });

  it("an editor cancels a proposed action", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(detail([userMessage("Check B2"), answer()], [action()]));
    const cancel = vi
      .spyOn(tendersApi, "cancelAgentAction")
      .mockResolvedValue(action({ status: "cancelled" }));
    wrap();
    const card = await screen.findByTestId("action-card");
    get.mockResolvedValue(
      detail([userMessage("Check B2"), answer()], [action({ status: "cancelled" })]),
    );
    fireEvent.click(within(card).getByRole("button", { name: G.action.cancel }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("a1"));
    expect(await within(card).findByText(G.action.status.cancelled)).toBeVisible();
  });

  it("warns when the action was proposed after reading bidder or web text", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail(
        [userMessage("Check B2"), answer()],
        [action({ untrusted_context: true, tool: "run_check", input: {} })],
      ),
    );
    wrap();
    const card = await screen.findByTestId("action-card");
    expect(within(card).getByTestId("untrusted")).toHaveTextContent(G.action.untrusted);
    expect(within(card).getByText(G.action.wholeTender)).toBeVisible();
  });

  it("a reader sees the card but no Confirm, Cancel or Second opinion", async () => {
    who.roles = ["viewer"];
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([userMessage("Check B2"), answer()], [action()]),
    );
    wrap();
    const card = await screen.findByTestId("action-card");
    expect(within(card).getByText(G.action.waiting)).toBeVisible();
    expect(screen.queryByRole("button", { name: G.action.confirm })).toBeNull();
    expect(screen.queryByRole("button", { name: G.action.cancel })).toBeNull();
    expect(screen.queryByRole("button", { name: G.review.ask })).toBeNull();
    // a reader can still talk to the agent
    expect(await box()).toBeEnabled();
  });

  it("asks for a second opinion, polls while it runs, then shows the verdict", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(detail([userMessage("Award?"), answer()]));
    const ask = vi.spyOn(tendersApi, "requestAgentReview").mockResolvedValue({ message_id: "m2" });
    wrap();

    const button = await screen.findByRole("button", { name: G.review.ask });
    get.mockResolvedValue(
      detail([userMessage("Award?"), answer({ review: { running: true, error_code: null } })]),
    );
    fireEvent.click(button);
    await waitFor(() => expect(ask).toHaveBeenCalledWith("m2"));
    expect(await screen.findByText(G.review.running)).toBeVisible();

    get.mockResolvedValue(
      detail([
        userMessage("Award?"),
        answer({
          reviews: [
            {
              id: "r1",
              provider: "anthropic",
              model: "claude-sonnet",
              verdict: "disagrees",
              reasons: "Alpha's exclusions were not priced.",
              same_model: true,
              created_at: "2026-12-01T08:01:00Z",
            },
          ],
        }),
      ]),
    );
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    const review = await screen.findByTestId("review");
    expect(within(review).getByText(G.review.verdict.disagrees)).toBeVisible();
    expect(within(review).getByText("Alpha's exclusions were not priced.")).toBeVisible();
    expect(within(review).getByTestId("same-model")).toHaveTextContent(G.review.sameModel);
    expect(screen.queryByText(G.review.running)).toBeNull();
    // finished: no more polling
    const calls = get.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS * 3));
    expect(get).toHaveBeenCalledTimes(calls);
  });

  it("re-attaches to a turn still streaming on load, from its first event", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation({ running: true })]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([userMessage("Why?"), answer({ status: "streaming", content: { text: "Beta" } })]),
    );
    wrap();
    await waitFor(() => expect(streams).toHaveLength(1));
    expect(streams[0].id).toBe("m2");
    expect(vi.mocked(streamAgentEvents).mock.calls[0][1].after ?? 0).toBe(0);
    expect(screen.getByText(G.runningConversation, { exact: false })).toBeVisible();
    act(() => streams[0].options.onEvent(event(1, "text", { text: "Beta is" })));
    expect(screen.getByTestId("answer")).toHaveTextContent("Beta is");
  });

  it("says when the stream is lost and polls until the turn ends", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(
        detail([userMessage("Why?"), answer({ status: "streaming", content: {} })]),
      );
    wrap();
    await waitFor(() => expect(streams).toHaveLength(1));
    await act(async () => streams[0].end("gave_up"));
    expect(await screen.findByText(G.lost)).toBeVisible();
    get.mockResolvedValue(detail([userMessage("Why?"), answer()]));
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(
      await screen.findByText("Beta is lowest at 1,200,000 SAR. That is 12% below Alpha."),
    ).toBeVisible();
    expect(screen.queryByText(G.lost)).toBeNull();
  });

  it("an incomplete turn says why and Retry sends the message again", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([
        userMessage("Why is Beta lowest?"),
        answer({ status: "incomplete", error_code: "provider_changed" }),
      ]),
    );
    const send = vi
      .spyOn(tendersApi, "sendAgentMessage")
      .mockResolvedValue({ message_id: "m4", user_message_id: "m3" });
    wrap();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(G.incomplete);
    expect(alert).toHaveTextContent(en.tenders.failed.provider_changed);
    fireEvent.click(within(alert).getByRole("button", { name: G.retry }));
    await waitFor(() => expect(send).toHaveBeenCalledWith("c1", "Why is Beta lowest?"));
  });

  it("says the agent is busy on a 409 and keeps the message", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([userMessage("Why?"), answer()]),
    );
    vi.spyOn(tendersApi, "sendAgentMessage").mockRejectedValue(
      new ApiError(409, "already running", "run_in_progress"),
    );
    wrap();
    await screen.findByTestId("agent-message");
    fireEvent.change(await box(), { target: { value: "And Alpha?" } });
    fireEvent.click(screen.getByRole("button", { name: G.send }));
    expect(await screen.findByText(G.busy)).toBeVisible();
    expect(await box()).toHaveValue("And Alpha?");
  });

  it("says a confirm refused with 409 action_not_pending", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([userMessage("Check"), answer()], [action()]),
    );
    vi.spyOn(tendersApi, "confirmAgentAction").mockRejectedValue(
      new ApiError(409, "not pending", "action_not_pending"),
    );
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: G.action.confirm }));
    expect(await screen.findByText(en.tenders.errors.action_not_pending)).toBeVisible();
  });

  it("renders an Arabic answer right to left, an English one left to right in the Arabic UI", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation({ language: "ar" })]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([
        userMessage("لماذا بيتا الأقل؟"),
        answer({ content: { text: "عرض بيتا هو الأقل." } }),
        userMessage("And in English?", { id: "m3", seq: 3 }),
        answer({ id: "m4", seq: 4, content: { text: "Beta is lowest." } }),
      ]),
    );
    wrap("ar");
    const arabic = (await screen.findByText("عرض بيتا هو الأقل.")).closest("[data-testid=answer]");
    expect(arabic).toHaveAttribute("dir", "rtl");
    expect(arabic).toHaveAttribute("lang", "ar");
    const english = screen.getByText("Beta is lowest.").closest("[data-testid=answer]");
    expect(english).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("لماذا بيتا الأقل؟").closest("[dir]")).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("heading", { name: ar.tenders.agent.heading })).toBeVisible();
  });

  it("a stop on the cost limit is said", async () => {
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([
        userMessage("Why?"),
        answer({ content: { text: "So far.", stop: "budget_reached" } }),
      ]),
    );
    wrap();
    expect(await screen.findByText(G.stop.budget_reached)).toBeVisible();
  });
});

describe("the agent tab, fix round", () => {
  it("a decided tender offers no Confirm, but keeps Cancel and Second opinion", async () => {
    vi.spyOn(tendersApi, "getTender").mockResolvedValue(tender({ status: "awarded" }));
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(tendersApi, "getConversation").mockResolvedValue(
      detail([userMessage("Check B2"), answer()], [action()]),
    );
    wrap();
    const card = await screen.findByTestId("action-card");
    expect(within(card).getByTestId("action-decided")).toHaveTextContent(G.action.decided);
    expect(within(card).queryByRole("button", { name: G.action.confirm })).toBeNull();
    expect(within(card).getByRole("button", { name: G.action.cancel })).toBeVisible();
    expect(screen.getByRole("button", { name: G.review.ask })).toBeVisible();
  });

  it("a refused stream (404) falls back to reading the conversation until the turn ends", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(streamAgentEvents).mockRejectedValueOnce(
      new ApiError(404, "Not found", "message_not_found"),
    );
    vi.spyOn(tendersApi, "listConversations").mockResolvedValue([conversation()]);
    const get = vi
      .spyOn(tendersApi, "getConversation")
      .mockResolvedValue(
        detail([userMessage("Why?"), answer({ status: "streaming", content: {} })]),
      );
    wrap();
    expect(await screen.findByText(G.lost)).toBeVisible();
    expect(screen.getByRole("button", { name: G.send })).toBeDisabled();
    get.mockResolvedValue(
      detail([userMessage("Why?"), answer({ status: "error", error_code: "interrupted" })]),
    );
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS + 10));
    expect(await screen.findByText(en.tenders.failed.interrupted)).toBeVisible();
    expect(screen.queryByText(G.lost)).toBeNull();
    expect(screen.getByTestId("agent-announce")).toHaveTextContent(G.announceFailed);
    // ended: no more reads
    const calls = get.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(RUN_POLL_MS * 3));
    expect(get).toHaveBeenCalledTimes(calls);
  });

  it("a failed first message keeps the new conversation open; Send tries again in it", async () => {
    const create = vi.spyOn(tendersApi, "createConversation").mockResolvedValue(conversation());
    const send = vi
      .spyOn(tendersApi, "sendAgentMessage")
      .mockRejectedValueOnce(new ApiError(409, "already running", "run_in_progress"))
      .mockResolvedValue({ message_id: "m2", user_message_id: "m1" });
    const get = vi.spyOn(tendersApi, "getConversation").mockResolvedValue(detail([]));
    wrap();
    fireEvent.change(await box(), { target: { value: "Why is Beta lowest?" } });
    fireEvent.click(screen.getByRole("button", { name: G.send }));

    expect(await screen.findByText(G.busy)).toBeVisible();
    expect(await box()).toHaveValue("Why is Beta lowest?");
    const list = await screen.findByTestId("conversations");
    expect(within(list).getByRole("button", { name: /Why is Beta lowest\?/ })).toHaveAttribute(
      "aria-current",
      "true",
    );
    await waitFor(() => expect(get).toHaveBeenCalledWith("c1"));

    fireEvent.click(screen.getByRole("button", { name: G.send }));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
    expect(send).toHaveBeenLastCalledWith("c1", "Why is Beta lowest?");
    expect(create).toHaveBeenCalledTimes(1);
  });
});

describe("agent helpers", () => {
  it("flag offsets count code points, like the backend", () => {
    const text = "😀 12% here. Fine.";
    // the backend's offsets: the emoji is one character
    const segs = flagSegments(text, [
      { start: 2, end: 11, sentence: "12% here.", figures: ["12"] },
    ]);
    expect(segs).toEqual([
      { text: "😀 ", flag: null },
      { text: "12% here.", flag: expect.objectContaining({ start: 2 }) },
      { text: " Fine.", flag: null },
    ]);
    // overlapping and out-of-range flags are skipped
    expect(
      flagSegments("abc", [
        { start: 0, end: 2, sentence: "ab", figures: [] },
        { start: 1, end: 3, sentence: "bc", figures: [] },
        { start: 2, end: 9, sentence: "c", figures: [] },
      ]).map((s) => s.text),
    ).toEqual(["ab", "c"]);
  });

  it("steps pair each call with its result", () => {
    expect(stepsOf(answer())).toEqual([{ id: "c-1", tool: "get_levelling", failed: false }]);
  });
});

describe("the agent words", () => {
  it("every turn and API code the agent can give is worded in both languages", () => {
    for (const code of [
      "bad_request",
      "not_built",
      "tools_not_supported",
      "provider_changed",
      "internal_error",
      "provider_off",
      "provider_not_passed",
      "interrupted",
      "max_tokens",
      "budget_reached",
      "step_limit",
      "timeout",
      "ai_unavailable",
      "empty_answer",
      "scanned_needs_claude",
    ]) {
      expect(RUN_FAILURE_CODES as readonly string[], code).toContain(code);
      expect((en.tenders.failed as Record<string, string>)[code], code).toBeTruthy();
      expect((ar.tenders.failed as Record<string, string>)[code], code).toMatch(/[؀-ۿ]/);
    }
    for (const code of [
      "conversation_not_found",
      "action_not_pending",
      "moved_to_agent",
      "message_not_found",
      "not_reviewable",
      "message_empty",
      "action_not_found",
      "action_not_runnable",
      "run_in_progress",
      "tender_decided",
    ]) {
      expect(TENDER_ERROR_CODES as readonly string[], code).toContain(code);
      expect((en.tenders.errors as Record<string, string>)[code], code).toBeTruthy();
      expect((ar.tenders.errors as Record<string, string>)[code], code).toMatch(/[؀-ۿ]/);
    }
  });
});
