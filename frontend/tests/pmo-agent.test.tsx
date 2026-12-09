import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PmoAgentAnswer } from "@/components/pmo-agent/PmoAgentAnswer";
import { PmoAgentPanel } from "@/components/pmo-agent/PmoAgentPanel";
import { PmoAgentVisuals } from "@/components/pmo-agent/PmoAgentVisuals";
import * as stream from "@/lib/agent-stream";
import { ApiError } from "@/lib/api";
import {
  pmoAgentApi,
  type PmoConversation,
  type PmoMessage,
  type PmoRef,
} from "@/lib/pmo-agent-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/overview",
}));
vi.mock("@/lib/agent-stream", async (original) => ({
  ...(await original<typeof import("@/lib/agent-stream")>()),
  streamAgentEvents: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";

function wrap(ui: React.ReactElement, locale: Locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ui}
    </NextIntlClientProvider>,
  );
}

const REFS: Record<string, PmoRef> = {
  "A:A1": { type: "activity", label: "Excavation", href: "/projects/p1/schedule?activity=A1" },
  P1: { type: "project", label: "Tower", href: "/projects/p1/overview" },
};

const conversation = (over: Partial<PmoConversation> = {}): PmoConversation => ({
  id: "c1",
  project_id: "p1",
  title: "Why late",
  language: "en",
  created_at: "2027-01-01T00:00:00Z",
  updated_at: "2027-01-02T00:00:00Z",
  running: false,
  ...over,
});

const message = (over: Partial<PmoMessage> = {}): PmoMessage => ({
  id: "m1",
  seq: 1,
  role: "assistant",
  status: "done",
  error_code: null,
  content: { text: "", stop: null, language: "en" },
  figure_flags: [],
  refs: {},
  visuals: [],
  tier: "quick",
  model: "m",
  provider: "p",
  created_at: "2027-01-01T00:00:00Z",
  ...over,
});

afterEach(() => vi.restoreAllMocks());

describe("PmoAgentAnswer", () => {
  it("turns a known citation into a link under the app's routes", () => {
    wrap(<PmoAgentAnswer text="Late by 12 days [A:A1] ." refs={REFS} flags={[]} />);
    const link = screen.getByRole("link", { name: "A:A1" });
    expect(link).toHaveAttribute("href", "/projects/p1/schedule?activity=A1");
    expect(link).not.toHaveAttribute("target");
    expect(link).toHaveAttribute("title", "Excavation");
  });

  it("shows an unknown citation plain with the unknown-source title", () => {
    wrap(<PmoAgentAnswer text="Also [A:ZZ9] and [Q7]." refs={REFS} flags={[]} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("[A:ZZ9]")).toHaveAttribute("title", en.pmoAgent.unknownRef);
    expect(screen.getByText("[Q7]")).toHaveAttribute("title", en.pmoAgent.unknownRef);
  });

  it("never reads inherited keys of refs as records", () => {
    wrap(
      <PmoAgentAnswer
        text="See [constructor] and [__proto__] and [toString]."
        refs={REFS}
        flags={[]}
      />,
    );
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("[constructor]")).toHaveAttribute("title", en.pmoAgent.unknownRef);
    expect(screen.getByText("[__proto__]")).toHaveAttribute("title", en.pmoAgent.unknownRef);
    expect(screen.getByText("[toString]")).toBeInTheDocument();
  });

  it("links only to places inside the app", () => {
    const refs = { P9: { type: "project", label: "x", href: "https://example.com/x" } };
    wrap(<PmoAgentAnswer text="See [P9]." refs={refs} flags={[]} />);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("does not call a citation unknown while the answer is still being written", () => {
    wrap(<PmoAgentAnswer text="Slip [A:A1]." refs={{}} flags={[]} pending />);
    expect(screen.getByText("[A:A1]")).not.toHaveAttribute("title");
  });

  it("marks a flagged sentence inside a table row", () => {
    const text = ["| Item | Note |", "| --- | --- |", "| A | Cost is 90 million. |"].join(
      String.fromCharCode(10),
    );
    const start = Array.from(text).length - "Cost is 90 million. |".length;
    wrap(
      <PmoAgentAnswer
        text={text}
        refs={{}}
        flags={[{ start, end: start + 19, sentence: "Cost is 90 million.", figures: ["90"] }]}
      />,
    );
    const flag = screen.getByTestId("figure-flag");
    expect(flag).toHaveTextContent("Cost is 90 million.");
    expect(flag.closest("td")).not.toBeNull();
  });

  it("styles an Assessment line with its label", () => {
    wrap(
      <PmoAgentAnswer
        text={"Finish moved.\nAssessment: it will probably slip."}
        refs={{}}
        flags={[]}
      />,
    );
    const box = screen.getByTestId("assessment");
    expect(within(box).getByText(en.pmoAgent.assessment)).toBeInTheDocument();
    expect(box).toHaveTextContent("it will probably slip.");
    expect(box).not.toHaveTextContent("Assessment: it");
  });

  it("styles an Arabic assessment line", () => {
    wrap(<PmoAgentAnswer text={"تقدير: قد يتأخر الانتهاء."} refs={{}} flags={[]} />, "ar");
    const box = screen.getByTestId("assessment");
    expect(within(box).getByText(ar.pmoAgent.assessment)).toBeInTheDocument();
    expect(box).toHaveTextContent("قد يتأخر الانتهاء.");
  });

  it("underlines a flagged sentence with the unbacked tooltip, counting code points", () => {
    const text = "😀 Cost is 90 million. Fine.";
    // "Cost is 90 million." starts at code point 2 and is 19 code points long.
    wrap(
      <PmoAgentAnswer
        text={text}
        refs={{}}
        flags={[{ start: 2, end: 21, sentence: "Cost is 90 million.", figures: ["90"] }]}
      />,
    );
    const flag = screen.getByTestId("figure-flag");
    expect(flag).toHaveAttribute("title", en.pmoAgent.unbacked);
    expect(flag).toHaveTextContent("Cost is 90 million.");
  });

  it("keeps a citation inside a flagged sentence a link", () => {
    wrap(
      <PmoAgentAnswer
        text="Slip 12 days [A:A1]."
        refs={REFS}
        flags={[{ start: 0, end: 20, sentence: "Slip 12 days [A:A1].", figures: ["12"] }]}
      />,
    );
    expect(within(screen.getByTestId("figure-flag")).getByRole("link")).toBeInTheDocument();
  });

  it("draws a markdown table", () => {
    wrap(
      <PmoAgentAnswer
        text={"| Item | Days |\n| --- | --- |\n| [A:A1] | 4 |"}
        refs={REFS}
        flags={[]}
      />,
    );
    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((c) => c.textContent),
    ).toEqual(["Item", "Days"]);
    expect(within(table).getByRole("link", { name: "A:A1" })).toBeInTheDocument();
  });
});

describe("PmoAgentVisuals", () => {
  it("shows the key figures, with a projection tag on the cost range", () => {
    wrap(
      <PmoAgentVisuals
        refs={{}}
        visuals={[
          {
            kind: "kpis",
            data: {
              spi: 0.87,
              cpi: 0.93,
              days_late: 12,
              eac_low: 95e6,
              eac_high: 101e6,
              currency: "SAR",
            },
          },
        ]}
      />,
    );
    const kpis = screen.getByTestId("visual-kpis");
    expect(kpis).toHaveTextContent("0.87");
    expect(kpis).toHaveTextContent("0.93");
    expect(kpis).toHaveTextContent("12 days");
    expect(kpis).toHaveTextContent("SAR");
    expect(within(kpis).getByText(en.pmoAgent.visuals.projection)).toBeInTheDocument();
  });

  it("omits cost figures that are not in the data", () => {
    wrap(
      <PmoAgentVisuals refs={{}} visuals={[{ kind: "kpis", data: { spi: 0.9, days_late: 0 } }]} />,
    );
    const kpis = screen.getByTestId("visual-kpis");
    expect(kpis).not.toHaveTextContent(en.pmoAgent.visuals.cpi);
    expect(kpis).not.toHaveTextContent(en.pmoAgent.visuals.eacRange);
    expect(kpis).toHaveTextContent(en.pmoAgent.visuals.onTime);
  });

  it("draws the finish trend with a text alternative", () => {
    wrap(
      <PmoAgentVisuals
        refs={{}}
        visuals={[
          {
            kind: "trend",
            data: {
              points: [
                { update: "U1", data_date: "2027-01-01", finish: "2027-06-01" },
                { update: "U2", data_date: "2027-02-01", finish: "2027-06-20" },
              ],
              baseline_finish: "2027-05-30",
            },
          },
        ]}
      />,
    );
    const chart = screen.getByTestId("visual-trend");
    expect(within(chart).getByRole("img")).toHaveAccessibleName(/2 updates/);
    expect(within(chart).getByRole("table", { hidden: true })).toBeInTheDocument();
  });

  it("writes the forecast's cost range with its currency", () => {
    wrap(
      <PmoAgentVisuals
        refs={{}}
        visuals={[
          {
            kind: "forecast",
            data: {
              history: [{ update: "U1", data_date: "2027-01-01", finish: "2027-06-01" }],
              eac_low: 95e6,
              eac_high: 101e6,
              currency: "SAR",
            },
          },
        ]}
      />,
    );
    expect(screen.getByTestId("visual-forecast").parentElement).toHaveTextContent(
      "95,000,000 SAR to 101,000,000 SAR",
    );
  });

  it("labels the forecast as a projection", () => {
    wrap(
      <PmoAgentVisuals
        refs={{}}
        visuals={[
          {
            kind: "forecast",
            data: {
              history: [
                { update: "U1", data_date: "2027-01-01", finish: "2027-06-01" },
                { update: "U2", data_date: "2027-02-01", finish: "2027-06-20" },
              ],
              baseline_finish: "2027-05-30",
              p50: "2027-07-02",
              p80: "2027-07-20",
            },
          },
        ]}
      />,
    );
    const chart = screen.getByTestId("visual-forecast");
    expect(within(chart).getByText(en.pmoAgent.visuals.projection)).toBeInTheDocument();
    expect(chart).toHaveTextContent(en.pmoAgent.visuals.p50);
  });

  it("lists the delay chain with linked drivers", () => {
    wrap(
      <PmoAgentVisuals
        refs={REFS}
        visuals={[
          {
            kind: "chain",
            data: {
              finish: { latest: "2027-06-20", baseline: "2027-05-30", days_late: 21 },
              drivers: [{ id: "A:A1", slip_days: 14, elements: [], records: [] }],
            },
          },
        ]}
      />,
    );
    const chain = screen.getByTestId("visual-chain");
    expect(within(chain).getByRole("link", { name: "A:A1" })).toBeInTheDocument();
    expect(chain).toHaveTextContent("14 days late");
  });

  it("shows a table with its title, cited ids and a show-all fold", async () => {
    const rows = Array.from({ length: 9 }, (_, n) => [`P${n + 1}`, n, 0.9, null, 0, 0, 0, null]);
    wrap(
      <PmoAgentVisuals
        refs={REFS}
        visuals={[
          {
            kind: "table",
            data: {
              title: "portfolio",
              columns: [
                "id",
                "days_late",
                "spi",
                "cpi",
                "deadlines",
                "mail",
                "change_records",
                "next_due",
              ],
              rows,
            },
          },
        ]}
      />,
    );
    const box = screen.getByTestId("visual-table");
    expect(box).toHaveTextContent(en.pmoAgent.visuals.tables.portfolio);
    expect(within(box).getAllByRole("row")).toHaveLength(1 + 6);
    await userEvent.click(within(box).getByRole("button", { name: /Show all 9/ }));
    expect(within(box).getAllByRole("row")).toHaveLength(1 + 9);
    // The CPI column is empty in every row: it is not drawn.
    expect(within(box).queryByRole("columnheader", { name: "CPI" })).toBeNull();
  });
});

describe("PmoAgentPanel", () => {
  beforeEach(() => {
    vi.spyOn(pmoAgentApi, "listConversations").mockResolvedValue([]);
  });

  it("sends a starter's text as the first message of a new conversation", async () => {
    const create = vi.spyOn(pmoAgentApi, "createConversation").mockResolvedValue(conversation());
    const send = vi
      .spyOn(pmoAgentApi, "sendMessage")
      .mockResolvedValue({ message_id: "m2", user_message_id: "m1" });
    vi.spyOn(pmoAgentApi, "getConversation").mockResolvedValue({
      conversation: conversation(),
      messages: [],
    });
    wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />);
    await userEvent.click(
      await screen.findByRole("button", { name: en.pmoAgent.starters.project.whyLate }),
    );
    await waitFor(() =>
      expect(send).toHaveBeenCalledWith("c1", en.pmoAgent.starters.project.whyLate),
    );
    expect(create).toHaveBeenCalledWith("p1", { language: "en" });
  });

  it("offers the portfolio starters in a portfolio conversation", async () => {
    wrap(<PmoAgentPanel projectId={null} open onClose={() => {}} />);
    expect(
      await screen.findByRole("button", { name: en.pmoAgent.starters.portfolio.slipping }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.pmoAgent.starters.project.whyLate })).toBeNull();
  });

  it("reads right to left in Arabic, and left to right in English", async () => {
    const { unmount } = wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />, "ar");
    expect(await screen.findByRole("dialog")).toHaveAttribute("dir", "rtl");
    expect(
      screen.getByRole("button", { name: ar.pmoAgent.starters.project.whyLate }),
    ).toBeInTheDocument();
    unmount();
    wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />);
    expect(await screen.findByRole("dialog")).toHaveAttribute("dir", "ltr");
  });

  it("renders the extra actions slot as passed", async () => {
    wrap(
      <PmoAgentPanel
        projectId="p1"
        open
        onClose={() => {}}
        extraActions={<button type="button">Write status summary</button>}
      />,
    );
    expect(await screen.findByRole("button", { name: "Write status summary" })).toBeInTheDocument();
  });

  it("returns focus to the opener when it closes", async () => {
    const ui = (open: boolean) => (
      <NextIntlClientProvider locale="en" messages={en}>
        <button type="button">opener</button>
        <PmoAgentPanel projectId="p1" open={open} onClose={() => {}} />
      </NextIntlClientProvider>
    );
    const { rerender } = render(ui(false));
    screen.getByRole("button", { name: "opener" }).focus();
    rerender(ui(true));
    await screen.findByRole("dialog");
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
    rerender(ui(false));
    expect(screen.getByRole("button", { name: "opener" })).toHaveFocus();
  });

  it("renders nothing while closed", () => {
    wrap(<PmoAgentPanel projectId="p1" open={false} onClose={() => {}} />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on Escape and keeps Tab inside the drawer", async () => {
    const onClose = vi.fn();
    wrap(
      <>
        <button type="button">outside</button>
        <PmoAgentPanel projectId="p1" open onClose={onClose} />
      </>,
    );
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));
    const close = screen.getByRole("button", { name: en.pmoAgent.close });
    close.focus();
    await userEvent.tab({ shift: true });
    await userEvent.tab({ shift: true });
    for (let i = 0; i < 30; i += 1) {
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
      await userEvent.tab();
    }
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
  });

  it("shows a saved conversation: steps folded, citations linked, visuals and the budget note", async () => {
    vi.spyOn(pmoAgentApi, "listConversations").mockResolvedValue([conversation()]);
    vi.spyOn(pmoAgentApi, "getConversation").mockResolvedValue({
      conversation: conversation(),
      messages: [
        message({ id: "u1", role: "user", content: { text: "Why late?" } }),
        message({
          id: "m1",
          status: "incomplete",
          error_code: "budget_reached",
          content: {
            text: "Slipped 12 days [A:A1].",
            stop: "budget_reached",
            steps: [{ tool: "list_activities" }, { tool: "brand_new_tool" }],
          },
          refs: REFS,
          visuals: [{ kind: "kpis", data: { spi: 0.8, days_late: 12 } }],
        }),
      ],
    });
    wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />);
    // A conversation that is not running is not opened: the list has it.
    await userEvent.click(await screen.findByRole("button", { name: en.pmoAgent.history }));
    await userEvent.click(await screen.findByRole("button", { name: /Why late/ }));
    expect(await screen.findByRole("link", { name: "A:A1" })).toHaveAttribute(
      "href",
      "/projects/p1/schedule?activity=A1",
    );
    expect(screen.getByTestId("visual-kpis")).toBeInTheDocument();
    expect(screen.getByText(en.pmoAgent.budgetReached)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "2 steps" }));
    expect(screen.getByText(en.pmoAgent.steps.list_activities)).toBeInTheDocument();
    expect(screen.getByText(en.pmoAgent.steps.default)).toBeInTheDocument();
  });

  it("streams the live turn: text and the current step", async () => {
    vi.spyOn(pmoAgentApi, "listConversations").mockResolvedValue([conversation({ running: true })]);
    const detail = {
      conversation: conversation({ running: true }),
      messages: [
        message({ id: "u1", role: "user", content: { text: "Why late?" } }),
        message({ id: "m1", status: "streaming", content: { text: "" } }),
      ],
    };
    vi.spyOn(pmoAgentApi, "getConversation").mockResolvedValue(detail);
    let release: (end: stream.AgentStreamEnd) => void = () => {};
    vi.mocked(stream.streamAgentEvents).mockImplementation((_id, options) => {
      options.onEvent({
        id: 1,
        type: "step",
        data: { call_id: "c1", tool: "list_activities", label: { tool: "list_activities" } },
      });
      options.onEvent({ id: 2, type: "text", data: { text: "Looking at " } });
      options.onEvent({ id: 3, type: "text", data: { text: "the schedule." } });
      return new Promise((resolve) => {
        release = resolve;
      });
    });
    wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />);
    expect(await screen.findByText("Looking at the schedule.")).toBeInTheDocument();
    expect(stream.streamAgentEvents).toHaveBeenCalledWith(
      "m1",
      expect.objectContaining({ path: pmoAgentApi.eventsPath }),
    );
    expect(screen.getByText(`${en.pmoAgent.steps.list_activities}…`)).toBeInTheDocument();
    // The box stays closed to a second message while the turn runs.
    expect(screen.getByRole("button", { name: en.pmoAgent.send })).toBeDisabled();
    release("aborted");
  });

  it("says a refused send in words", async () => {
    vi.spyOn(pmoAgentApi, "createConversation").mockResolvedValue(conversation());
    vi.spyOn(pmoAgentApi, "getConversation").mockResolvedValue({
      conversation: conversation(),
      messages: [],
    });
    vi.spyOn(pmoAgentApi, "sendMessage").mockRejectedValue(
      new ApiError(409, "busy", "run_in_progress"),
    );
    wrap(<PmoAgentPanel projectId="p1" open onClose={() => {}} />);
    await userEvent.type(await screen.findByRole("textbox"), "hello");
    await userEvent.click(screen.getByRole("button", { name: en.pmoAgent.send }));
    expect(await screen.findByText(en.pmoAgent.runInProgress)).toBeInTheDocument();
  });
});

describe("pmoAgent messages", () => {
  const keys = (o: unknown, prefix = ""): string[] =>
    Object.entries(o as Record<string, unknown>).flatMap(([k, v]) =>
      v !== null && typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
    );

  it("has the same keys in English and Arabic", () => {
    expect(keys(ar.pmoAgent).sort()).toEqual(keys(en.pmoAgent).sort());
  });

  it("words every tool the agent has, and a fallback", () => {
    const tools = [
      "calculate",
      "explain_delay",
      "get_cost_elements",
      "get_decision_inbox",
      "get_forecast",
      "get_links",
      "get_portfolio",
      "get_project_snapshot",
      "get_schedule_updates",
      "list_activities",
      "list_change_records",
      "list_mail",
      "list_notice_clocks",
      "read_document",
      "search_documents",
      "default",
    ];
    expect(Object.keys(en.pmoAgent.steps).sort()).toEqual([...tools].sort());
    expect(Object.keys(ar.pmoAgent.steps).sort()).toEqual([...tools].sort());
  });
});
