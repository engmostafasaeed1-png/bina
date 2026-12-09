import { ApiError, requestResponse } from "@/lib/api";
import { tendersApi, type AgentEventType } from "@/lib/tenders-api";

/** One server-sent event of a turn's stream. `id` is the event's seq (null when the frame had
 * none, as for the closing `interrupted` error). */
export type AgentStreamEvent = {
  id: number | null;
  type: AgentEventType;
  data: Record<string, unknown>;
};

/** How a stream ended: a closing `done` or `error` event, the caller's abort, or too many
 * dropped connections in a row (`gave_up`; reload the conversation). */
export type AgentStreamEnd = "done" | "error" | "aborted" | "gave_up";

const EVENT_TYPES: readonly string[] = [
  "text",
  "step",
  "action_proposed",
  "figures_checked",
  "done",
  "error",
];

/** Reconnects after a dropped connection, in a row (progress resets the count). */
export const STREAM_RETRIES = 5;
/** The first wait before a reconnect; it doubles each time, up to `STREAM_MAX_BACKOFF_MS`. */
export const STREAM_BACKOFF_MS = 500;
export const STREAM_MAX_BACKOFF_MS = 8000;

/**
 * Splits `buffer` into complete server-sent-event frames (ended by a blank line) and the rest,
 * still to come. Comment lines (`: keep-alive`) are skipped, `\r\n` is accepted, a frame of an
 * unknown event type or with unreadable data is dropped.
 */
export function parseFrames(buffer: string): { events: AgentStreamEvent[]; rest: string } {
  // A "\r" at the very end may be the first half of a "\r\n" split across chunks: keep it raw
  // for the next call, so the pair becomes one newline, not two.
  const held = buffer.endsWith("\r") ? "\r" : "";
  const text = (held ? buffer.slice(0, -1) : buffer).replace(/\r\n?/g, "\n");
  const blocks = text.split("\n\n");
  const rest = (blocks.pop() ?? "") + held;
  const events: AgentStreamEvent[] = [];
  for (const block of blocks) {
    let id: number | null = null;
    let type = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      let value = colon < 0 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "id") {
        const n = Number(value);
        id = value !== "" && Number.isInteger(n) ? n : null;
      } else if (field === "event") type = value;
      else if (field === "data") data.push(value);
    }
    if (!EVENT_TYPES.includes(type) || data.length === 0) continue;
    try {
      const parsed: unknown = JSON.parse(data.join("\n"));
      if (parsed === null || typeof parsed !== "object") continue;
      events.push({ id, type: type as AgentEventType, data: parsed as Record<string, unknown> });
    } catch {
      continue; // an unreadable frame is skipped, never fatal
    }
  }
  return { events, rest };
}

export type StreamOptions = {
  /** Read events after this seq (0: from the start). */
  after?: number;
  onEvent: (event: AgentStreamEvent) => void;
  signal?: AbortSignal;
  retries?: number;
  backoffMs?: number;
  /** Test hook: how to wait between reconnects. */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  /** The stream's path for a turn, from seq `after`. Defaults to the tender agent's events path. */
  path?: (messageId: string, after: number) => string;
};

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal?.removeEventListener("abort", done);
      resolve();
    }
    signal?.addEventListener("abort", done);
  });
}

/**
 * Follows a turn's event stream (`GET /agent/messages/{id}/events`) with `fetch` and a stream
 * reader, so the session token is sent like every other API call (`EventSource` cannot send
 * it). Each event goes to `onEvent` once, in order. A dropped connection is reopened with
 * `after=<last seq>` (and `Last-Event-ID`), after a doubling wait, at most `retries` times in a
 * row. It ends on `done` or `error`, on `signal`'s abort, or when the retries run out. A 4xx
 * answer (for example 404) is not retried: the `ApiError` is thrown.
 */
export async function streamAgentEvents(
  messageId: string,
  options: StreamOptions,
): Promise<AgentStreamEnd> {
  const { onEvent, signal } = options;
  const retries = options.retries ?? STREAM_RETRIES;
  const backoff = options.backoffMs ?? STREAM_BACKOFF_MS;
  const sleep = options.sleep ?? wait;
  const path = options.path ?? ((id: string, from: number) => tendersApi.agentEventsPath(id, from));
  let after = options.after ?? 0;
  let failures = 0;

  while (!signal?.aborted) {
    let progressed = false;
    try {
      const headers: Record<string, string> = { Accept: "text/event-stream" };
      if (after > 0) headers["Last-Event-ID"] = String(after);
      const res = await requestResponse(path(messageId, after), {
        headers,
        signal,
        cache: "no-store",
      });
      const reader = res.body?.getReader();
      if (!reader) throw new Error("no stream body");
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = parseFrames(buffer);
        buffer = rest;
        for (const event of events) {
          if (event.id !== null) {
            if (event.id <= after) continue; // already seen before a reconnect
            after = event.id;
          }
          progressed = true;
          onEvent(event);
          if (event.type === "done" || event.type === "error") {
            await reader.cancel().catch(() => {});
            return event.type;
          }
        }
      }
    } catch (err) {
      if (signal?.aborted) return "aborted";
      // The answer itself was a refusal (not found, forbidden...): reconnecting will not help.
      if (err instanceof ApiError && err.status >= 400 && err.status < 500) throw err;
    }
    if (signal?.aborted) return "aborted";
    failures = progressed ? 1 : failures + 1;
    if (failures > retries) return "gave_up";
    await sleep(Math.min(backoff * 2 ** (failures - 1), STREAM_MAX_BACKOFF_MS), signal);
  }
  return "aborted";
}
