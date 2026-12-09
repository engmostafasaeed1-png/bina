"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { textLanguage } from "@/components/tenders/AgentMessage";
import { Button } from "@/components/ui/Button";
import { FIELD_TEXTAREA } from "@/components/ui/Field";
import { streamAgentEvents, type AgentStreamEvent } from "@/lib/agent-stream";
import { ApiError } from "@/lib/api";
import {
  pmoAgentApi,
  type PmoConversation,
  type PmoConversationDetail,
  type PmoMessage,
} from "@/lib/pmo-agent-api";
import { POLL_FAILURE_LIMIT, RUN_POLL_MS } from "@/lib/tenders-api";

import { PmoAgentAnswer } from "./PmoAgentAnswer";
import { PmoAgentVisuals } from "./PmoAgentVisuals";

/** The longest message the API takes (`MESSAGE_MAX_LENGTH` of `app/pmo_agent/api.py`). */
export const MESSAGE_MAX_LENGTH = 2000;
/** How many times a turn whose stream was lost is read again before "Check again". */
export const LOST_POLL_LIMIT = 100;

export const PROJECT_STARTERS = ["whyLate", "cpiTrend", "noticesDue", "decisions"] as const;
export const PORTFOLIO_STARTERS = ["slipping", "cpiLow", "dueWeek"] as const;

/** Why a turn ended, or failed, in the panel's words (`pmoAgent.<key>`). */
const NOTES: Record<string, string> = {
  budget_reached: "budgetReached",
  step_limit: "stepLimit",
  no_answer: "noAnswer",
  interrupted: "interrupted",
  max_tokens: "maxTokens",
  run_in_progress: "runInProgress",
  message_too_long: "messageTooLong",
};

/** The turn being written: its text so far and the tools it has called (their names). */
type LiveTurn = { messageId: string; text: string; tools: { id: string; tool: string }[] };

function needsPoll(detail: PmoConversationDetail, lost: boolean): boolean {
  return lost && detail.messages.some((m) => m.status === "streaming");
}

function streamingTurn(detail: PmoConversationDetail | null): PmoMessage | null {
  if (!detail) return null;
  for (let i = detail.messages.length - 1; i >= 0; i -= 1) {
    const m = detail.messages[i];
    if (m.role === "assistant" && m.status === "streaming") return m;
  }
  return null;
}

/** The calm sentence for a tool call ("Checking the schedule"); an unknown tool gets the generic one. */
function useStepWords() {
  const t = useTranslations("pmoAgent.steps");
  return (tool: string) => (t.has(tool) ? t(tool) : t("default"));
}

/** What the turn has done so far: the latest step while it works, a fold of all of them after. */
function Steps({ tools, streaming }: { tools: readonly string[]; streaming: boolean }) {
  const t = useTranslations("pmoAgent");
  const word = useStepWords();
  const [open, setOpen] = useState(false);
  const listId = useId();
  if (tools.length === 0) return null;
  if (streaming) {
    return (
      <p className="text-sm text-muted" data-testid="live-step">
        {word(tools[tools.length - 1])}…
      </p>
    );
  }
  return (
    <div className="space-y-1" data-testid="steps">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
        className="text-xs font-medium text-muted underline-offset-2 hover:text-text hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
      >
        {t("stepsCount", { count: tools.length })}
      </button>
      {open && (
        <ul id={listId} className="flex flex-wrap gap-1.5">
          {tools.map((tool, i) => (
            <li key={i} className="rounded-full bg-surface-2 px-2.5 py-0.5 text-xs text-muted">
              {word(tool)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One message: a person's, or the agent's turn (steps, answer, charts, and why it stopped). */
function PmoAgentMessage({
  message,
  live,
  fallback,
  busy,
  onRetry,
}: {
  message: PmoMessage;
  live: LiveTurn | null;
  fallback: "en" | "ar";
  busy: boolean;
  onRetry?: () => void;
}) {
  const t = useTranslations("pmoAgent");

  if (message.role === "user") {
    const body = message.content.text ?? "";
    const lang = textLanguage(body, fallback);
    return (
      <li className="flex justify-end" data-testid="user-message">
        <div
          lang={lang}
          dir={lang === "ar" ? "rtl" : "ltr"}
          className="max-w-[85%] rounded-[var(--radius-card)] bg-tint-lapis px-4 py-2"
        >
          <p className="sr-only">{t("you")}</p>
          <p className="whitespace-pre-wrap">{body}</p>
        </div>
      </li>
    );
  }

  const streaming = message.status === "streaming";
  const body = live?.text || (message.content.text ?? "");
  const tools = live?.tools.length
    ? live.tools.map((s) => s.tool)
    : (message.content.steps ?? []).map((s) => s.tool);
  const lang = textLanguage(body, fallback);
  const failed = message.status === "error" || message.status === "incomplete";
  const stop = message.content.stop ?? null;
  const noteKey = failed
    ? (NOTES[message.error_code ?? ""] ?? "generic")
    : stop === "budget_reached" || stop === "step_limit"
      ? NOTES[stop]
      : undefined;
  const flags = streaming ? [] : message.figure_flags;
  const flagged = flags.length;

  return (
    <li className="space-y-3" data-testid="agent-message">
      <Steps tools={tools} streaming={streaming} />
      {body && (
        <div
          lang={lang}
          dir={lang === "ar" ? "rtl" : "ltr"}
          aria-busy={streaming}
          data-testid="answer"
        >
          <PmoAgentAnswer
            text={body}
            refs={streaming ? {} : message.refs}
            flags={flags}
            pending={streaming}
          />
        </div>
      )}
      {streaming && !body && tools.length === 0 && (
        <p className="text-sm text-muted">{t("working")}</p>
      )}
      {!streaming && <PmoAgentVisuals visuals={message.visuals} refs={message.refs} />}
      {flagged > 0 && (
        <p className="text-xs text-on-amber" data-testid="flags-note">
          {t("unbackedNote", { count: flagged })}
        </p>
      )}
      {!streaming && noteKey && (
        <div role="status" className="flex flex-wrap items-center gap-3 text-sm text-on-amber">
          <p>{t(noteKey)}</p>
          {failed && onRetry && (
            <Button kind="ghost" disabled={busy} onClick={onRetry}>
              {t("retry")}
            </Button>
          )}
        </div>
      )}
      {!streaming && body && <p className="text-xs text-muted">{t("aiAnswer")}</p>}
    </li>
  );
}

/**
 * One conversation with the PMO agent (or a new one, when `conversationId` is null): its
 * messages, the turn being written streamed live (re-attached after a reload), starters for an
 * empty conversation and the box for the next message. A new conversation is created by its
 * first message.
 */
export function PmoAgentChat({
  projectId,
  conversationId,
  language,
  onCreated,
  onChanged,
}: {
  /** Null: the portfolio. */
  projectId: string | null;
  conversationId: string | null;
  language: "en" | "ar";
  onCreated: (conversation: PmoConversation) => void;
  /** A turn was sent or finished: the conversation list may have changed. */
  onChanged: () => void;
}) {
  const t = useTranslations("pmoAgent");
  const toNotice = useErrorNotice();
  const [detail, setDetail] = useState<PmoConversationDetail | null>(null);
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [lost, setLost] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [failures, setFailures] = useState(0);
  const [announcement, setAnnouncement] = useState("");
  const watched = useRef<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const current = useRef(conversationId);
  current.current = conversationId;
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const lostPolls = useRef(0);
  // An error to show once the conversation just created (whose first message failed) opens.
  const carried = useRef<ErrorNotice | null>(null);

  const notice = useCallback(
    (err: unknown): ErrorNotice => {
      const key = err instanceof ApiError && err.code ? NOTES[err.code] : undefined;
      return key === "runInProgress" || key === "messageTooLong"
        ? { text: t(key), signInAgain: false }
        : toNotice(err);
    },
    [t, toNotice],
  );

  const refresh = useCallback(async (cid: string) => {
    const next = await pmoAgentApi.getConversation(cid);
    if (current.current === cid) setDetail(next);
    return next;
  }, []);

  useEffect(() => {
    setDetail(null);
    setLive(null);
    setLost(false);
    setFailures(0);
    setAnnouncement("");
    lostPolls.current = 0;
    setError(carried.current);
    carried.current = null;
    if (conversationId === null) return;
    let cancelled = false;
    pmoAgentApi
      .getConversation(conversationId)
      .then((d) => !cancelled && setDetail(d))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [conversationId, toNotice]);

  // Stream the turn being written, from its first event, so a reload shows what was written.
  const turnId = streamingTurn(detail)?.id ?? null;
  useEffect(() => {
    if (turnId === null || conversationId === null) {
      setLive(null);
      setLost(false);
      return;
    }
    const controller = new AbortController();
    const cid = conversationId;
    setLive({ messageId: turnId, text: "", tools: [] });
    setLost(false);
    const onEvent = (event: AgentStreamEvent) => {
      if (event.type === "text" && typeof event.data.text === "string") {
        const more = event.data.text;
        setLive((l) => (l && l.messageId === turnId ? { ...l, text: l.text + more } : l));
      } else if (event.type === "step") {
        const d = event.data;
        const label = d.label as { tool?: unknown } | undefined;
        const tool = typeof d.tool === "string" ? d.tool : String(label?.tool ?? "");
        const id = String(d.call_id ?? event.id);
        setLive((l) =>
          l && l.messageId === turnId && !l.tools.some((s) => s.id === id)
            ? { ...l, tools: [...l.tools, { id, tool }] }
            : l,
        );
      }
    };
    const ours = () => !controller.signal.aborted && current.current === cid;
    const endLive = () => setLive((l) => (ours() && l && l.messageId === turnId ? null : l));
    streamAgentEvents(turnId, {
      onEvent,
      signal: controller.signal,
      path: pmoAgentApi.eventsPath,
    })
      .then(async (how) => {
        if (how === "aborted" || !ours()) return;
        if (how === "gave_up") {
          setLost(true);
          return;
        }
        await refresh(cid).catch(() => ours() && setLost(true));
        endLive();
        if (ours()) changed.current();
      })
      .catch(() => {
        // The stream was refused (404, 403...): the turn may still run, so it is read again.
        if (ours()) setLost(true);
      });
    return () => controller.abort();
  }, [turnId, conversationId, refresh]);

  // Say once, for screen readers, that the turn has ended.
  useEffect(() => {
    if (turnId !== null) {
      watched.current = turnId;
      return;
    }
    const ended = watched.current;
    if (ended === null || detail === null) return;
    watched.current = null;
    const message = detail.messages.find((m) => m.id === ended);
    if (message)
      setAnnouncement(message.status === "done" ? t("announceDone") : t("announceFailed"));
  }, [turnId, detail, t]);

  const polling = detail !== null && needsPoll(detail, lost);
  const stalled = failures >= POLL_FAILURE_LIMIT;

  useEffect(() => {
    if (!polling || stalled || conversationId === null) return;
    let cancelled = false;
    const cid = conversationId;
    const timer = setTimeout(async () => {
      try {
        const next = await refresh(cid);
        if (cancelled) return;
        if (streamingTurn(next)) {
          lostPolls.current += 1;
          if (lostPolls.current >= LOST_POLL_LIMIT) {
            lostPolls.current = 0;
            setFailures(POLL_FAILURE_LIMIT);
            return;
          }
        }
        setFailures(0);
      } catch {
        if (!cancelled) setFailures((n) => n + 1);
      }
    }, RUN_POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [polling, stalled, detail, failures, conversationId, refresh]);

  const running = turnId !== null;
  const messages = (detail?.messages ?? []).filter((m) => m.role !== "tool");
  const last = messages[messages.length - 1];
  const liveLength = live?.text.length ?? 0;

  // Follow the answer as it is written and when a message is added.
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, liveLength]);

  const send = async (message: string) => {
    const body = message.trim();
    if (!body || busy || running) return;
    setBusy(true);
    setError(null);
    try {
      if (conversationId === null) {
        const created = await pmoAgentApi.createConversation(projectId, {
          language: textLanguage(body, language),
        });
        try {
          await pmoAgentApi.sendMessage(created.id, body);
          setText("");
        } catch (err) {
          // The conversation exists: open it with the error and the text kept, so Send tries
          // again in it instead of creating another.
          carried.current = notice(err);
        }
        onCreated(created);
      } else {
        await pmoAgentApi.sendMessage(conversationId, body);
        setText("");
        await refresh(conversationId);
        changed.current();
      }
    } catch (err) {
      setError(notice(err));
    } finally {
      setBusy(false);
    }
  };

  // The person's message a failed last turn answered: "Try again" sends it again.
  const retryText = (() => {
    if (!last || last.role !== "assistant" || running) return null;
    if (last.status !== "error" && last.status !== "incomplete") return null;
    return [...messages].reverse().find((m) => m.role === "user")?.content.text ?? null;
  })();

  const fresh = conversationId === null || (detail !== null && messages.length === 0);
  const starters = projectId === null ? PORTFOLIO_STARTERS : PROJECT_STARTERS;
  const scope = projectId === null ? "portfolio" : "project";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <p role="status" className="sr-only" data-testid="agent-announce">
        {announcement}
      </p>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {fresh && (
          <div className="space-y-3 pt-2">
            <p className="max-w-prose text-sm text-muted">{t("intro")}</p>
            <div className="space-y-1.5">
              <p id="pmo-agent-starters" className="text-xs font-medium text-muted">
                {t("suggested")}
              </p>
              <ul
                aria-labelledby="pmo-agent-starters"
                className="flex flex-col items-start gap-2"
                data-testid="starters"
              >
                {starters.map((key) => {
                  const words = t(`starters.${scope}.${key}`);
                  return (
                    <li key={key}>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void send(words)}
                        className="rounded-full border border-line bg-surface px-3.5 py-1.5 text-start text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis disabled:opacity-50"
                      >
                        {words}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        )}
        {messages.length > 0 && (
          <ol
            className="space-y-5"
            aria-label={t("messagesLabel")}
            data-testid="agent-conversation"
          >
            {messages.map((m) => (
              <PmoAgentMessage
                key={m.id}
                message={m}
                live={live && live.messageId === m.id && m.status === "streaming" ? live : null}
                fallback={detail?.conversation.language ?? language}
                busy={busy}
                onRetry={m === last && retryText ? () => void send(retryText) : undefined}
              />
            ))}
          </ol>
        )}
        {lost && (
          <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-amber">
            <p>{t("lost")}</p>
            <Button
              kind="ghost"
              onClick={() => conversationId && void refresh(conversationId).catch(() => {})}
            >
              {t("reload")}
            </Button>
          </div>
        )}
        {stalled && (
          <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-amber">
            <p>{t("stalled")}</p>
            <Button kind="ghost" onClick={() => setFailures(0)}>
              {t("checkAgain")}
            </Button>
          </div>
        )}
        <div ref={end} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
        className="space-y-2 border-t border-line bg-surface px-4 py-3"
      >
        <label htmlFor="pmo-agent-message" className="sr-only">
          {t("label")}
        </label>
        <div className="flex items-end gap-2">
          <textarea
            id="pmo-agent-message"
            dir="auto"
            rows={2}
            maxLength={MESSAGE_MAX_LENGTH}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send(text);
              }
            }}
            placeholder={t("placeholder")}
            className={`block min-w-0 flex-1 ${FIELD_TEXTAREA}`}
          />
          <Button
            kind="brass"
            type="submit"
            disabled={!text.trim() || busy || running}
            aria-describedby={running ? "pmo-agent-wait" : undefined}
          >
            {t("send")}
          </Button>
        </div>
        {running && (
          <p id="pmo-agent-wait" className="text-xs text-muted">
            {t("waitForAnswer")}
          </p>
        )}
        {error && <Notice notice={error} />}
      </form>
    </div>
  );
}
