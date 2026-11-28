"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FIELD_TEXTAREA } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { api, QUESTION_ERROR_CODES, type QuestionView } from "@/lib/api";

import { CitationList } from "./CitationList";
import { SignInAgainButton } from "./SignInAgainButton";
import { VerifiedQuotesLabel } from "./VerifiedQuotesLabel";
import { useErrorNotice, type ErrorNotice } from "./useErrorNotice";

const MAX_QUESTION = 2000;

type Result = { question: string; view: QuestionView };

const ERROR_CODES: readonly string[] = QUESTION_ERROR_CODES;

const NOTICE_TONE: Record<string, string> = {
  no_source: NOTICE.info,
  refused: NOTICE.warn,
  error: NOTICE.error,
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
      <Card as="form" onSubmit={submit} className="p-4">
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
          className={`mt-2 block w-full ${FIELD_TEXTAREA}`}
        />
        <button
          type="submit"
          disabled={!trimmed || pending}
          className={buttonClass("brass", "mt-3")}
        >
          {t("submit")}
        </button>
      </Card>

      {pending && (
        <p role="status" className="text-muted">
          {t("pending")}
        </p>
      )}

      {error && (
        <div role="alert" dir="auto" data-testid="notice" className={NOTICE.error}>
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
        className={NOTICE_TONE[status] ?? NOTICE.info}
      >
        <p dir="auto">{text}</p>
      </div>
    );
  }

  let number = 1;
  return (
    <Card as="article" data-testid="answer" className="p-4">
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
                <span className="mt-2 inline-block">
                  <Pill tone="grey">{t("noSource")}</Pill>
                </span>
              )}
            </div>
          );
        })}
      </div>
      {/* Where the answer came from; only reached for an answered question. */}
      {view.ai_verification === "quotes" && (
        <p className="mt-3">
          <VerifiedQuotesLabel verification={view.ai_verification} provider={view.ai_provider} />
        </p>
      )}
    </Card>
  );
}
