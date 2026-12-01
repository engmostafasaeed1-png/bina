"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import { DualDate } from "@/components/pmo/DualDate";
import { Card } from "@/components/ui/Card";
import {
  POLL_FAILURE_LIMIT,
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  RUN_RUNNING,
  tendersApi,
  type QuestionView,
  type TenderAnswer,
  type ThreadView,
} from "@/lib/tenders-api";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;

const isRunning = (q: QuestionView) => RUN_RUNNING.includes(q.run.status);

/**
 * The questions asked of the tender assistant before the agent replaced it, read only: their
 * threads, and the chosen thread's questions with their cited answers. Nothing shows when the
 * tender has none. A question queued before the switch still finishes: its thread is read again
 * every `RUN_POLL_MS` while it runs (polling stops quietly after `POLL_FAILURE_LIMIT` failed
 * reads in a row).
 */
export function EarlierQuestions({ tenderId }: { tenderId: string }) {
  const t = useTranslations("tenders.assistant");
  const [threads, setThreads] = useState<ThreadView[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [questions, setQuestions] = useState<QuestionView[]>([]);
  const [failures, setFailures] = useState(0);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listThreads(tenderId)
      .then((list) => {
        if (cancelled) return;
        setThreads(list);
        setThreadId((picked) => picked ?? list[0]?.thread_id ?? null);
      })
      .catch(() => {}); // the earlier questions are extra: no error over the agent
    return () => {
      cancelled = true;
    };
  }, [tenderId]);

  useEffect(() => {
    if (threadId === null) return;
    let cancelled = false;
    tendersApi
      .listQuestions(tenderId, threadId)
      .then((list) => {
        if (cancelled) return;
        setQuestions(list);
        setFailures(0);
      })
      .catch(() => !cancelled && setFailures((n) => n + 1));
    return () => {
      cancelled = true;
    };
  }, [tenderId, threadId]);

  const pending = questions.some(isRunning);
  useEffect(() => {
    if (!pending || failures >= POLL_FAILURE_LIMIT || threadId === null) return;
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
  }, [pending, questions, failures, tenderId, threadId]);

  if (threads.length === 0) return null;

  return (
    <Card
      as="section"
      className="space-y-3 p-4"
      aria-labelledby="earlier-heading"
      data-testid="earlier-questions"
    >
      <div className="space-y-1">
        <h2 id="earlier-heading" className="font-display text-base font-semibold">
          {t("heading")}
        </h2>
        <p className="max-w-prose text-sm text-muted">{t("intro")}</p>
      </div>
      <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <nav aria-label={t("threads")}>
          <ul className="space-y-1" data-testid="threads">
            {threads.map((th) => (
              <li key={th.thread_id}>
                <button
                  type="button"
                  aria-current={th.thread_id === threadId ? "true" : undefined}
                  onClick={() => {
                    if (th.thread_id !== threadId) setQuestions([]);
                    setThreadId(th.thread_id);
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
        </nav>
        {questions.length > 0 && (
          <ol
            className="min-w-0 space-y-3"
            aria-label={t("questionsLabel")}
            data-testid="conversation"
          >
            {questions.map((q) => (
              <QuestionCard key={q.id} question={q} />
            ))}
          </ol>
        )}
      </div>
    </Card>
  );
}

/** One question and its answer (or where the answer is), in the question's language. */
function QuestionCard({ question: q }: { question: QuestionView }) {
  const t = useTranslations("tenders.assistant");
  const tFailed = useTranslations("tenders.failed");
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");

  return (
    <li
      className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-4"
      data-testid="question"
    >
      <p dir="auto" className="font-medium">
        {q.question}
      </p>
      <div role="status" className="text-sm">
        {q.run.status === "queued" && <p>{t("queued")}</p>}
        {q.run.status === "running" && <p>{t("running")}</p>}
        {q.run.status === "failed" && <p className="text-on-red">{failure(q.run.error_code)}</p>}
      </div>
      {q.answer && <Answer answer={q.answer} language={q.language} />}
    </li>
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
