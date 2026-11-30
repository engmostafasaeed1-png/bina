"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FIELD_TEXTAREA } from "@/components/ui/Field";
import {
  POLL_FAILURE_LIMIT,
  QUESTION_MAX_LENGTH,
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type QuestionView,
  type TenderAnswer,
  type ThreadView,
} from "@/lib/tenders-api";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
export const SUGGESTIONS = ["excluded", "lowest", "outliers", "ranking", "missing"] as const;

const isRunning = (q: QuestionView) => RUN_RUNNING.includes(q.run.status);

/** "0.4012" → "0.40"; null when there is no price (the estimate is then hidden). */
export function estimateUsd(usd: string | null | undefined): string | null {
  if (usd == null) return null;
  const n = Number(usd);
  return Number.isFinite(n) ? n.toFixed(2) : null;
}

/**
 * The tender assistant: questions about the tender in Arabic or English, answered by the deep
 * model from the documents, the bid letters and the facts sheet, with citations. Questions are
 * grouped in threads (a follow-up sees the thread's earlier questions and answers). Every reader
 * can ask, on a decided tender too. While a thread's latest answer is being written its
 * questions are read again every `RUN_POLL_MS`; after `POLL_FAILURE_LIMIT` failed reads in a row
 * polling stops and says so, until "Check again".
 */
export function AssistantTab({ tenderId }: { tenderId: string }) {
  const t = useTranslations("tenders.assistant");
  const toNotice = useTenderError();
  const [threads, setThreads] = useState<ThreadView[] | null>(null);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [questions, setQuestions] = useState<QuestionView[]>([]);
  const [text, setText] = useState("");
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [usd, setUsd] = useState<string | null>(null);
  const [failures, setFailures] = useState(0);
  const box = useRef<HTMLTextAreaElement>(null);
  // The thread a question was just asked in: its list is already known, so not read again.
  const justAsked = useRef<string | null>(null);
  // Set once the person picks a thread (or a new one): the first read no longer opens the latest.
  const picked = useRef(false);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listThreads(tenderId)
      .then((list) => {
        if (cancelled) return;
        setThreads(list);
        if (!picked.current) setThreadId(list[0]?.thread_id ?? null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    tendersApi
      .getAiEstimate(tenderId)
      .then((e) => !cancelled && setUsd(estimateUsd(e.kinds.tender_question?.usd)))
      .catch(() => {}); // no estimate: the button shows none
    return () => {
      cancelled = true;
    };
  }, [tenderId, toNotice]);

  // The chosen thread's questions.
  useEffect(() => {
    if (threadId === null) {
      setQuestions([]);
      return;
    }
    if (justAsked.current === threadId) {
      justAsked.current = null;
      return;
    }
    let cancelled = false;
    tendersApi
      .listQuestions(tenderId, threadId)
      .then((list) => {
        if (cancelled) return;
        setQuestions(list);
        setFailures(0);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tenderId, threadId, toNotice]);

  const pending = questions.some(isRunning);
  const stalled = failures >= POLL_FAILURE_LIMIT;

  // Poll the thread while one of its answers is being written.
  useEffect(() => {
    if (!pending || stalled || threadId === null) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const list = await tendersApi.listQuestions(tenderId, threadId);
        if (cancelled) return;
        setQuestions(list);
        setFailures(0);
      } catch {
        if (!cancelled) setFailures((n) => n + 1);
      }
    }, RUN_POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [pending, stalled, questions, failures, tenderId, threadId]);

  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    const question = text.trim();
    if (!question || asking || pending) return;
    setAsking(true);
    setError(null);
    try {
      const asked = await tendersApi.askQuestion(tenderId, question, threadId ?? undefined);
      picked.current = true;
      if (asked.thread_id !== threadId) justAsked.current = asked.thread_id;
      setQuestions((known) =>
        asked.thread_id === threadId ? [...known.filter((q) => q.id !== asked.id), asked] : [asked],
      );
      setThreadId(asked.thread_id);
      setFailures(0);
      setText("");
      tendersApi
        .listThreads(tenderId)
        .then(setThreads)
        .catch(() => {}); // the list catches up on the next read
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setAsking(false);
    }
  };

  const newThread = () => {
    picked.current = true;
    setThreadId(null);
    setText("");
    setError(null);
    box.current?.focus();
  };

  const suggest = (key: (typeof SUGGESTIONS)[number]) => {
    setText(t(`suggestions.${key}`));
    box.current?.focus();
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <Card as="section" className="space-y-3 self-start p-4" aria-labelledby="threads-heading">
        <div className="flex items-center justify-between gap-2">
          <h2 id="threads-heading" className="font-display text-base font-semibold">
            {t("threads")}
          </h2>
          <Button kind="ghost" onClick={newThread}>
            {t("newThread")}
          </Button>
        </div>
        {threads !== null && threads.length === 0 && (
          <p className="text-sm text-muted">{t("noThreads")}</p>
        )}
        {threads !== null && threads.length > 0 && (
          <ul className="space-y-1" data-testid="threads">
            {threads.map((th) => (
              <li key={th.thread_id}>
                <button
                  type="button"
                  aria-current={th.thread_id === threadId ? "true" : undefined}
                  onClick={() => {
                    picked.current = true;
                    if (th.thread_id !== threadId) setQuestions([]);
                    setThreadId(th.thread_id);
                    setError(null);
                  }}
                  className="block w-full rounded-[var(--radius-ctl)] px-3 py-2 text-start text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis aria-[current=true]:bg-page aria-[current=true]:font-medium"
                >
                  <span dir="auto" className="line-clamp-2">
                    {th.first_question}
                  </span>
                  <span className="mt-0.5 block text-xs text-muted">
                    {t("threadCount", { count: th.count })} · <DualDate value={th.last_at} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <div className="min-w-0 space-y-4">
        <Card as="section" className="space-y-1 p-5" aria-labelledby="assistant-heading">
          <h2 id="assistant-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="max-w-prose text-sm text-muted">{t("intro")}</p>
        </Card>

        {questions.length > 0 && (
          <ol className="space-y-3" data-testid="conversation">
            {questions.map((q) => (
              <QuestionCard key={q.id} question={q} />
            ))}
          </ol>
        )}

        {stalled && (
          <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
            <p>{t("stalled")}</p>
            <Button kind="ghost" onClick={() => setFailures(0)}>
              {t("checkAgain")}
            </Button>
          </div>
        )}

        <Card as="form" onSubmit={ask} className="space-y-3 p-4">
          <label htmlFor="assistant-question" className="block font-medium">
            {threadId === null ? t("label") : t("followUp")}
          </label>
          <textarea
            id="assistant-question"
            ref={box}
            dir="auto"
            rows={3}
            maxLength={QUESTION_MAX_LENGTH}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={t("placeholder")}
            className={`block w-full ${FIELD_TEXTAREA}`}
          />
          {threadId === null && (
            <div className="space-y-1">
              <p className="text-xs text-muted">{t("suggested")}</p>
              <ul className="flex flex-wrap gap-2" data-testid="suggestions">
                {SUGGESTIONS.map((key) => (
                  <li key={key}>
                    <button
                      type="button"
                      onClick={() => suggest(key)}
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
            <Button kind="brass" type="submit" disabled={!text.trim() || asking || pending}>
              {t("ask")}
            </Button>
            {usd !== null && (
              <span className="text-sm text-muted tabular-nums" data-testid="estimate">
                {t("estimate", { usd })}
              </span>
            )}
            {pending && <span className="text-sm text-muted">{t("waitForAnswer")}</span>}
          </div>
          {error && <Notice notice={error} />}
        </Card>
      </div>
    </div>
  );
}

/** One question and its answer (or where the answer is), in the question's language. */
function QuestionCard({ question: q }: { question: QuestionView }) {
  const t = useTranslations("tenders.assistant");
  const tFailed = useTranslations("tenders.failed");
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");

  return (
    <Card as="li" className="space-y-3 p-4" data-testid="question">
      <p dir="auto" className="font-medium">
        {q.question}
      </p>
      <div role="status" className="text-sm">
        {q.run.status === "queued" && <p>{t("queued")}</p>}
        {q.run.status === "running" && <p>{t("running")}</p>}
        {q.run.status === "failed" && <p className="text-on-red">{failure(q.run.error_code)}</p>}
      </div>
      {q.answer && <Answer answer={q.answer} language={q.language} />}
    </Card>
  );
}

function Answer({ answer, language }: { answer: TenderAnswer; language: "en" | "ar" }) {
  const t = useTranslations("tenders.assistant");
  let number = 1;
  return (
    <div
      lang={language}
      dir={language === "ar" ? "rtl" : "ltr"}
      className="space-y-3 border-s-2 border-s-lapis ps-3"
      data-testid="answer"
    >
      <p className="text-xs text-muted">{t("aiAnswer")}</p>
      {answer.parts.length === 0 && answer.message && <p>{answer.message}</p>}
      {answer.parts.map((part, i) => {
        const start = number;
        number += part.citations.length;
        return (
          <div key={i} data-testid="answer-part">
            <p className="whitespace-pre-line">{part.text}</p>
            {part.citations.length > 0 && (
              <CitationList citations={part.citations} startNumber={start} openAtPage />
            )}
          </div>
        );
      })}
    </div>
  );
}
