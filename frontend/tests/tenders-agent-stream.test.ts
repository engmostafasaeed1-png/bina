import { afterEach, describe, expect, it, vi } from "vitest";

import { parseFrames, streamAgentEvents, type AgentStreamEvent } from "@/lib/agent-stream";
import { ApiError } from "@/lib/api";

vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "token-1"),
  signIn: vi.fn(async () => {}),
}));

/** A fetch answer whose body yields `chunks`, then ends (or fails with `fail`). */
function streamed(chunks: string[], fail?: Error) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => {
          if (i < chunks.length) return { value: encoder.encode(chunks[i++]), done: false };
          if (fail) throw fail;
          return { value: undefined, done: true };
        },
        cancel: async () => {},
      }),
    },
  } as unknown as Response;
}

const frame = (id: number | null, type: string, data: object) =>
  `${id === null ? "" : `id: ${id}\n`}event: ${type}\ndata: ${JSON.stringify(data)}\n\n`;

const noWait = async () => {};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("parseFrames", () => {
  it("reads id, event and data; keeps a partial frame for later", () => {
    const { events, rest } = parseFrames(
      `${frame(1, "text", { text: "Hello" })}: keep-alive\n\nid: 2\nevent: step\ndata: {"tool":`,
    );
    expect(events).toEqual([{ id: 1, type: "text", data: { text: "Hello" } }]);
    expect(rest).toBe('id: 2\nevent: step\ndata: {"tool":');
  });

  it("accepts CRLF, skips comments, unknown types and unreadable data", () => {
    const text =
      'id: 3\r\nevent: text\r\ndata: {"text":"مرحبا"}\r\n\r\n' +
      ": keep-alive\n\n" +
      'id: 4\nevent: other\ndata: {"x":1}\n\n' +
      "id: 5\nevent: text\ndata: not json\n\n" +
      'event: error\ndata: {"code":"interrupted","incomplete":true}\n\n';
    const { events, rest } = parseFrames(text);
    expect(events).toEqual([
      { id: 3, type: "text", data: { text: "مرحبا" } },
      { id: null, type: "error", data: { code: "interrupted", incomplete: true } },
    ]);
    expect(rest).toBe("");
  });
  it("joins a CRLF split across chunks and reads multi-line data", () => {
    const first = parseFrames('id: 1\r\nevent: text\r\ndata: {"text":\r');
    expect(first.events).toEqual([]);
    const second = parseFrames(first.rest + '\ndata: "A"}\r\n\r\n');
    expect(second.events).toEqual([{ id: 1, type: "text", data: { text: "A" } }]);
    expect(second.rest).toBe("");
    // a frame ending in "\r" then "\n\r\n" in the next chunk is one frame, not cut early
    const a = parseFrames("id: 2\r\nevent: done\r\ndata: {}\r");
    expect(a.events).toEqual([]);
    const b = parseFrames(a.rest + "\n\r\n");
    expect(b.events).toEqual([{ id: 2, type: "done", data: {} }]);
  });
});

describe("streamAgentEvents", () => {
  it("sends the session token, gives each event once and stops at done", async () => {
    const fetch = vi.fn(async () =>
      streamed([
        frame(1, "step", { call_id: "c1", tool: "get_levelling" }),
        frame(2, "text", { text: "The lowest" }) + frame(3, "text", { text: " is Beta." }),
        frame(4, "done", { stop: "end_turn" }),
        frame(5, "text", { text: "never read" }),
      ]),
    );
    vi.stubGlobal("fetch", fetch);
    const seen: AgentStreamEvent[] = [];
    const end = await streamAgentEvents("m1", { onEvent: (e) => seen.push(e), sleep: noWait });

    expect(end).toBe("done");
    expect(seen.map((e) => e.id)).toEqual([1, 2, 3, 4]);
    expect(fetch).toHaveBeenCalledTimes(1);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/agent/messages/m1/events?after=0");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer token-1");
  });

  it("reconnects after a drop with after=<last seq> and Last-Event-ID", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        streamed([frame(1, "text", { text: "A" }), frame(2, "text", { text: "B" })]),
      )
      .mockRejectedValueOnce(new TypeError("network"))
      .mockResolvedValueOnce(
        // the server repeats seq 2: it is given once
        streamed([frame(2, "text", { text: "B" }), frame(3, "error", { code: "timeout" })]),
      );
    vi.stubGlobal("fetch", fetch);
    const sleep = vi.fn<(ms: number) => Promise<void>>(noWait);
    const seen: AgentStreamEvent[] = [];
    const end = await streamAgentEvents("m1", { onEvent: (e) => seen.push(e), sleep });

    expect(end).toBe("error");
    expect(seen.map((e) => e.data.text ?? e.data.code)).toEqual(["A", "B", "timeout"]);
    const calls = fetch.mock.calls as unknown as [string, RequestInit][];
    expect(calls.map(([u]) => u)).toEqual([
      "/api/agent/messages/m1/events?after=0",
      "/api/agent/messages/m1/events?after=2",
      "/api/agent/messages/m1/events?after=2",
    ]);
    expect(new Headers(calls[1][1].headers).get("Last-Event-ID")).toBe("2");
    // the wait doubles while nothing new arrives
    expect(sleep.mock.calls.map(([ms]) => ms)).toEqual([500, 1000]);
  });

  it("gives up after the retries run out", async () => {
    const fetch = vi.fn(async () => streamed([]));
    vi.stubGlobal("fetch", fetch);
    const end = await streamAgentEvents("m1", { onEvent: () => {}, retries: 2, sleep: noWait });
    expect(end).toBe("gave_up");
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it("does not retry a refusal (404)", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: false,
        status: 404,
        json: async () => ({ detail: "Not found", code: "message_not_found" }),
      })),
    );
    await expect(
      streamAgentEvents("m1", { onEvent: () => {}, sleep: noWait }),
    ).rejects.toBeInstanceOf(ApiError);
  });

  it("stops when aborted", async () => {
    const controller = new AbortController();
    const fetch = vi.fn(async () => {
      controller.abort();
      throw new DOMException("aborted", "AbortError");
    });
    vi.stubGlobal("fetch", fetch);
    const end = await streamAgentEvents("m1", {
      onEvent: () => {},
      signal: controller.signal,
      sleep: noWait,
    });
    expect(end).toBe("aborted");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("starts after a given seq", async () => {
    const fetch = vi.fn(async () => streamed([frame(8, "done", { stop: "end_turn" })]));
    vi.stubGlobal("fetch", fetch);
    await streamAgentEvents("m1", { after: 7, onEvent: () => {}, sleep: noWait });
    const [url] = fetch.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/agent/messages/m1/events?after=7");
  });
});
