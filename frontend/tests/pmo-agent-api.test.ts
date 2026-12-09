import { afterEach, describe, expect, it, vi } from "vitest";

import { streamAgentEvents, type AgentStreamEvent } from "@/lib/agent-stream";
import { pmoAgentApi } from "@/lib/pmo-agent-api";

vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "token-1"),
  signIn: vi.fn(async () => {}),
}));

/** A fetch answer with a JSON body. */
function json(body: unknown, status = 200) {
  return {
    ok: status < 400,
    status,
    headers: new Headers({ "Content-Type": "application/json" }),
    json: async () => body,
  } as unknown as Response;
}

/** A fetch answer whose body yields `chunks`, then ends. */
function streamed(chunks: string[]) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => {
          if (i < chunks.length) return { value: encoder.encode(chunks[i++]), done: false };
          return { value: undefined, done: true };
        },
        cancel: async () => {},
      }),
    },
  } as unknown as Response;
}

const frame = (id: number, type: string, data: object) =>
  `id: ${id}\nevent: ${type}\ndata: ${JSON.stringify(data)}\n\n`;

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("pmoAgentApi", () => {
  it("creates a project conversation with a POST to the project route", async () => {
    const view = { id: "c1", project_id: "p1", title: "", language: "ar", running: false };
    const fetch = vi.fn(async () => json(view, 201));
    vi.stubGlobal("fetch", fetch);

    const out = await pmoAgentApi.createConversation("p1", { language: "ar" });

    expect(out).toEqual(view);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/projects/p1/pmo-agent/conversations");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ language: "ar" });
  });

  it("creates a portfolio conversation when the project is null", async () => {
    const fetch = vi.fn(async () => json({ id: "c2", project_id: null }, 201));
    vi.stubGlobal("fetch", fetch);

    await pmoAgentApi.createConversation(null);

    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/pmo-agent/portfolio/conversations");
    expect(init.method).toBe("POST");
  });

  it("lists the portfolio conversations when the project is null", async () => {
    const fetch = vi.fn(async () => json([]));
    vi.stubGlobal("fetch", fetch);

    await pmoAgentApi.listConversations(null);

    const [url] = fetch.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/pmo-agent/portfolio/conversations");
  });

  it("lists a project's conversations", async () => {
    const fetch = vi.fn(async () => json([]));
    vi.stubGlobal("fetch", fetch);

    await pmoAgentApi.listConversations("p1");

    const [url] = fetch.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/projects/p1/pmo-agent/conversations");
  });

  it("gets a conversation with its messages", async () => {
    const fetch = vi.fn(async () => json({ conversation: { id: "c1" }, messages: [] }));
    vi.stubGlobal("fetch", fetch);

    const out = await pmoAgentApi.getConversation("c1");

    expect(out.messages).toEqual([]);
    const [url] = fetch.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/pmo-agent/conversations/c1");
  });

  it("sends a message and returns the queued turn's ids", async () => {
    const queued = { message_id: "m2", user_message_id: "m1" };
    const fetch = vi.fn(async () => json(queued, 202));
    vi.stubGlobal("fetch", fetch);

    const out = await pmoAgentApi.sendMessage("c1", "Where are we late?");

    expect(out).toEqual(queued);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/pmo-agent/conversations/c1/messages");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ text: "Where are we late?" });
  });

  it("builds the events path of a turn", () => {
    expect(pmoAgentApi.eventsPath("m2", 0)).toBe("/pmo-agent/messages/m2/events?after=0");
    expect(pmoAgentApi.eventsPath("m2", 7)).toBe("/pmo-agent/messages/m2/events?after=7");
  });
});

describe("streamAgentEvents with a custom path", () => {
  it("fetches the given path instead of the tender events path", async () => {
    const fetch = vi.fn(async () =>
      streamed([frame(1, "text", { text: "Hi" }), frame(2, "done", { stop: "end_turn" })]),
    );
    vi.stubGlobal("fetch", fetch);
    const seen: AgentStreamEvent[] = [];

    const end = await streamAgentEvents("m2", {
      onEvent: (e) => seen.push(e),
      sleep: async () => {},
      path: (messageId, after) => pmoAgentApi.eventsPath(messageId, after),
    });

    expect(end).toBe("done");
    expect(seen.map((e) => e.type)).toEqual(["text", "done"]);
    const [url] = fetch.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/pmo-agent/messages/m2/events?after=0");
  });
});
