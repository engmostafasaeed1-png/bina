"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FIELD_TEXTAREA } from "@/components/ui/Field";
import { streamAgentEvents, type AgentStreamEvent } from "@/lib/agent-stream";
import { ApiError } from "@/lib/api";
import {
  POLL_FAILURE_LIMIT,
  QUESTION_MAX_LENGTH,
  RUN_POLL_MS,
  tendersApi,
  useTenderError,
  type AgentActionView,
  type AgentConversationDetail,
  type AgentConversationView,
  type AgentMessageView,
} from "@/lib/tenders-api";

import { AgentMessage, textLanguage, type LiveTurn } from "./AgentMessage";

/** How many times a turn whose stream was lost is read again before "Check again". */
export const LOST_POLL_LIMIT = 100;

export const AGENT_SUGGESTIONS = ["lowest", "excluded", "outliers", "ranking", "risk"] as const;

/** The conversation still has something to wait for that no stream reports: a second opinion,
 * a confirmed action's run (its follow-up turn appears when it ends), or a turn whose stream
 * was lost. */
function needsPoll(detail: AgentConversationDetail, lost: boolean): boolean {
  return (
    detail.messages.some((m) => m.review?.running) ||
    detail.actions.some((a) => a.status === "confirmed") ||
    (lost && detail.messages.some((m) => m.status === "streaming"))
  );
}

/** The latest turn still being written, if any. */
function streamingTurn(detail: AgentConversationDetail | null): AgentMessageView | null {
  if (!detail) return null;
  for (let i = detail.messages.length - 1; i >= 0; i -= 1) {
    const m = detail.messages[i];
    if (m.role === "assistant" && m.status === "streaming") return m;
  }
  return null;
}

/**
 * One conversation with the agent (or a new one, when `conversationId` is null): its messages,
 * the turn being written streamed live (re-attached from the start of its events after a
 * reload), and the box to send the next message. A new conversation is created on the first
 * message. The conversation is read again while a second opinion or a confirmed action's run
 * is under way.
 */
export function AgentChat({
  tenderId,
  conversationId,
  canEdit,
  decided = false,
  onCreated,
  onChanged,
}: {
  tenderId: string;
  conversationId: string | null;
  canEdit: boolean;
  /** The tender is awarded or cancelled: a proposed run can no longer be confirmed. */
  decided?: boolean;
  /** A conversation was just created by the first message. */
  onCreated: (conversation: AgentConversationView) => void;
  /** Something changed that the conversation list shows (a turn sent or finished). */
  onChanged: () => void;
}) {
  const t = useTranslations("tenders.agent");
  const toNotice = useTenderError();
  const [detail, setDetail] = useState<AgentConversationDetail | null>(null);
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [lost, setLost] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [failures, setFailures] = useState(0);
  // What the live region says when a turn ends (the streamed text itself is not announced).
  const [announcement, setAnnouncement] = useState("");
  const watched = useRef<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const current = useRef(conversationId);
  current.current = conversationId;
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const lostPolls = useRef(0);
  // An error to show once the conversation just created (whose first message failed) opens.
  const carried = useRef<ErrorNotice | null>(null);

  const notice = useCallback(
    (err: unknown): ErrorNotice =>
      err instanceof ApiError && err.code === "run_in_progress"
        ? { text: t("busy"), signInAgain: false }
        : toNotice(err),
    [t, toNotice],
  );

  /** Read the conversation again (ignored if another one was opened meanwhile). */
  const refresh = useCallback(async (cid: string) => {
    const next = await tendersApi.getConversation(cid);
    if (current.current === cid) setDetail(next);
    return next;
  }, []);

  // The conversation's messages and actions.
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
    tendersApi
      .getConversation(conversationId)
      .then((d) => !cancelled && setDetail(d))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [conversationId, toNotice]);

  // Stream the turn being written: from its first event, so a reload shows what was written.
  const turnId = streamingTurn(detail)?.id ?? null;
  useEffect(() => {
    if (turnId === null || conversationId === null) {
      // No turn is being written (any more): nothing live, nothing lost.
      setLive(null);
      setLost(false);
      return;
    }
    const controller = new AbortController();
    const cid = conversationId;
    setLive({ messageId: turnId, text: "", steps: [] });
    setLost(false);
    const onEvent = (event: AgentStreamEvent) => {
      if (event.type === "text" && typeof event.data.text === "string") {
        const more = event.data.text;
        setLive((l) => (l && l.messageId === turnId ? { ...l, text: l.text + more } : l));
      } else if (event.type === "step") {
        const d = event.data;
        const chip = {
          id: String(d.call_id ?? `${event.id}`),
          tool: String(d.tool ?? ""),
          failed: false,
          label: typeof d.label === "string" ? d.label : undefined,
        };
        setLive((l) =>
          l && l.messageId === turnId && !l.steps.some((s) => s.id === chip.id)
            ? { ...l, steps: [...l.steps, chip] }
            : l,
        );
      }
    };
    // Still this conversation's turn: a late answer must not touch another one's live state.
    const ours = () => !controller.signal.aborted && current.current === cid;
    const endLive = () => setLive((l) => (ours() && l && l.messageId === turnId ? null : l));
    streamAgentEvents(turnId, { onEvent, signal: controller.signal })
      .then(async (end) => {
        if (end === "aborted" || !ours()) return;
        if (end === "gave_up") {
          setLost(true);
          return;
        }
        // done or error: the stored turn has the flags, the actions and the model.
        await refresh(cid).catch(() => ours() && setLost(true));
        endLive();
        if (ours()) changed.current();
      })
      .catch(() => {
        // A refusal of the stream itself (404, 403...): the turn may still be running in the
        // worker, so the conversation is read again (bounded) until it is no longer streaming.
        if (ours()) setLost(true);
      });
    return () => controller.abort();
  }, [turnId, conversationId, refresh]);

  // Announce once that the turn being written has ended, with how it ended.
  useEffect(() => {
    if (turnId !== null) {
      watched.current = turnId;
      return;
    }
    const ended = watched.current;
    if (ended === null || detail === null) return;
    watched.current = null;
    const message = detail.messages.find((m) => m.id === ended);
    if (!message) return;
    setAnnouncement(message.status === "done" ? t("announceDone") : t("announceFailed"));
  }, [turnId, detail, t]);

  const polling = detail !== null && needsPoll(detail, lost);
  const stalled = failures >= POLL_FAILURE_LIMIT;

  // Read the conversation again while a review, an action's run or a lost turn is under way.
  useEffect(() => {
    if (!polling || stalled || conversationId === null) return;
    let cancelled = false;
    const cid = conversationId;
    const timer = setTimeout(async () => {
      try {
        const next = await refresh(cid);
        if (cancelled) return;
        // A lost turn is read again at most LOST_POLL_LIMIT times, then "Check again".
        if (lost && streamingTurn(next)) {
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
  }, [polling, stalled, detail, failures, conversationId, refresh, lost]);

  const running = turnId !== null;

  const send = async (message: string) => {
    const body = message.trim();
    if (!body || busy || running) return;
    setBusy(true);
    setError(null);
    try {
      if (conversationId === null) {
        const created = await tendersApi.createConversation(tenderId, {
          language: textLanguage(body),
        });
        try {
          await tendersApi.sendAgentMessage(created.id, body);
          setText("");
        } catch (err) {
          // The conversation exists: open it with the error and the text kept, so Send tries
          // again in it instead of creating another.
          carried.current = notice(err);
        }
        onCreated(created); // the new conversation is opened and read
      } else {
        await tendersApi.sendAgentMessage(conversationId, body);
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

  const act = async (work: () => Promise<unknown>) => {
    if (conversationId === null || busy) return;
    setBusy(true);
    setError(null);
    try {
      await work();
      await refresh(conversationId);
      setFailures(0);
    } catch (err) {
      setError(notice(err));
      await refresh(conversationId).catch(() => {});
    } finally {
      setBusy(false);
    }
  };
  const confirm = (a: AgentActionView) => act(() => tendersApi.confirmAgentAction(a.id));
  const cancel = (a: AgentActionView) => act(() => tendersApi.cancelAgentAction(a.id));
  const review = (m: AgentMessageView) => act(() => tendersApi.requestAgentReview(m.id));

  const messages = (detail?.messages ?? []).filter((m) => m.role !== "tool");
  const last = messages[messages.length - 1];
  // The person's message a failed last turn answered: Retry sends it again.
  const retryText = (() => {
    if (!last || last.role !== "assistant" || running) return null;
    if (last.status !== "error" && last.status !== "incomplete") return null;
    const asked = [...messages].reverse().find((m) => m.role === "user");
    return asked?.content.text ?? null;
  })();
  const fresh = conversationId === null || (detail !== null && messages.length === 0);

  return (
    <div className="min-w-0 space-y-4">
      <p role="status" className="sr-only" data-testid="agent-announce">
        {announcement}
      </p>
      {messages.length > 0 && (
        <ol className="space-y-4" aria-label={t("messagesLabel")} data-testid="agent-conversation">
          {messages.map((m) => (
            <AgentMessage
              key={m.id}
              message={m}
              live={live && live.messageId === m.id && m.status === "streaming" ? live : null}
              actions={(detail?.actions ?? []).filter((a) => a.message_id === m.id)}
              canEdit={canEdit}
              decided={decided}
              busy={busy}
              onRetry={m === last && retryText ? () => void send(retryText) : undefined}
              onConfirm={(a) => void confirm(a)}
              onCancel={(a) => void cancel(a)}
              onReview={(msg) => void review(msg)}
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
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
          <p>{t("stalled")}</p>
          <Button kind="ghost" onClick={() => setFailures(0)}>
            {t("checkAgain")}
          </Button>
        </div>
      )}

      <Card
        as="form"
        onSubmit={(e: React.FormEvent) => {
          e.preventDefault();
          void send(text);
        }}
        className="space-y-3 p-4"
      >
        <label htmlFor="agent-message" className="block font-medium">
          {t("label")}
        </label>
        <textarea
          id="agent-message"
          ref={box}
          dir="auto"
          rows={3}
          maxLength={QUESTION_MAX_LENGTH}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={t("placeholder")}
          className={`block w-full ${FIELD_TEXTAREA}`}
        />
        {fresh && (
          <div className="space-y-1">
            <p id="agent-suggested" className="text-xs text-muted">
              {t("suggested")}
            </p>
            <ul
              className="flex flex-wrap gap-2"
              aria-labelledby="agent-suggested"
              data-testid="suggestions"
            >
              {AGENT_SUGGESTIONS.map((key) => (
                <li key={key}>
                  <button
                    type="button"
                    onClick={() => {
                      setText(t(`suggestions.${key}`));
                      box.current?.focus();
                    }}
                    className="rounded-full border border-line bg-surface px-3 py-1 text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
                  >
                    {t(`suggestions.${key}`)}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <Button
            kind="brass"
            type="submit"
            disabled={!text.trim() || busy || running}
            aria-describedby={running ? "agent-wait" : undefined}
          >
            {t("send")}
          </Button>
          {running && (
            <span id="agent-wait" className="text-sm text-muted">
              {t("waitForAnswer")}
            </span>
          )}
        </div>
        {error && <Notice notice={error} />}
      </Card>
    </div>
  );
}
