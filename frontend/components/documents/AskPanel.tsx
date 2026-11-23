"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { api, QUESTION_ERROR_CODES, type QuestionView } from "@/lib/api";

import { CitationList } from "./CitationList";
import { SignInAgainButton } from "./SignInAgainButton";
import { useErrorNotice, type ErrorNotice } from "./useErrorNotice";

const MAX_QUESTION = 2000;

type Result = { question: string; view: QuestionView };

const ERROR_CODES: readonly string[] = QUESTION_ERROR_CODES;

const NOTICE_TONE: Record<string, string> = {
  no_source: "border-s-steel",
  refused: "border-s-soon",
  error: "border-s-urgent",
};

export function AskPanel({ documentId }: { documentId: string }) {
  const t = useTranslations("ask");
  const toNotice = useErrorNotice();
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [result, setResult] = useState<Result | null>(null);

  const trimmed = question.trim();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!trimmed || pending) return;
    setPending(true);
    setError(null);
    setResult(null);
    try {
      setResult({ question: trimmed, view: await api.ask(documentId, trimmed) });
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="space-y-4">
      <form onSubmit={submit} className="rounded-sm bg-surface p-4">
        <label htmlFor="question" className="block font-medium">
          {t("label")}
        </label>
        <textarea
          id="question"
          dir="auto"
          rows={3}
          maxLength={MAX_QUESTION}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={t("placeholder")}
          className="mt-2 block w-full rounded-sm border border-line bg-surface p-2 text-text focus-visible:outline-2 focus-visible:outline-steel"
        />
        <button
          type="submit"
          disabled={!trimmed || pending}
          className="mt-3 rounded-sm bg-safety px-4 py-2 font-medium text-ink disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
        >
          {t("submit")}
        </button>
      </form>

      {pending && (
        <p role="status" className="text-muted">
          {t("pending")}
        </p>
      )}

      {error && (
        <div
          role="alert"
          dir="auto"
          data-testid="notice"
          className="rounded-sm border-s-4 border-s-urgent bg-surface p-4"
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </div>
      )}

      {result && <ResultView result={result} />}
    </section>
  );
}

function ResultView({ result }: { result: Result }) {
  const t = useTranslations("ask");
  const tErrors = useTranslations("documents.errors");
  const { view } = result;

  // An answer with no parts has nothing to show, so it is treated as "no source".
  const status = view.status === "answered" && view.parts.length === 0 ? "no_source" : view.status;
  if (status !== "answered") {
    // Localised by status, or for errors by code; the backend's English sentence is only the
    // fallback for an error code this UI does not know.
    let text: string;
    if (status === "error") {
      text =
        view.code && ERROR_CODES.includes(view.code)
          ? t(`notices.${view.code}`)
          : view.message || tErrors("generic");
    } else {
      text = t(`notices.${status}`);
    }
    return (
      <div
        role={status === "error" ? "alert" : "status"}
        data-testid="notice"
        className={`rounded-sm border-s-4 bg-surface p-4 ${NOTICE_TONE[status] ?? "border-s-steel"}`}
      >
        <p dir="auto">{text}</p>
      </div>
    );
  }

  let number = 1;
  return (
    <article data-testid="answer" className="rounded-sm bg-surface p-4">
      <p dir="auto" className="text-sm text-muted">
        {result.question}
      </p>
      <h2 className="mt-3 font-display text-lg font-medium">{t("answer")}</h2>
      <div className="mt-2 space-y-4">
        {view.parts.map((part, i) => {
          const sourced = part.citations.length > 0;
          const start = number;
          number += part.citations.length;
          return (
            <div
              key={i}
              data-testid="answer-part"
              data-sourced={sourced}
              className={sourced ? undefined : "border-s-2 border-s-line ps-3"}
            >
              <p dir="auto">{part.text}</p>
              {sourced ? (
                <CitationList citations={part.citations} startNumber={start} />
              ) : (
                <span className="mt-2 inline-block rounded-sm border border-line px-2 py-0.5 text-xs text-muted">
                  {t("noSource")}
                </span>
              )}
            </div>
          );
        })}
      </div>
    </article>
  );
}
