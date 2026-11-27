"use client";

import { useLocale, useTranslations } from "next-intl";
import { use, useCallback, useEffect, useRef, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { EventCard } from "@/components/notices/EventReview";
import { LetterStatusBadge } from "@/components/notices/LetterUpload";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError } from "@/lib/api";
import { isLicenceCode } from "@/lib/entitlements";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  LETTER_FAILURE_CODES,
  LETTER_RUNNING,
  noticesApi,
  rememberProject,
  useEventError,
  type ClockView,
  type EventView,
  type LetterView,
} from "@/lib/notices-api";

/** Poll the reading every 3 s while it runs, for at most 15 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT_MS = 15 * 60 * 1000;
const KNOWN_FAILURES: readonly string[] = LETTER_FAILURE_CODES;

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-surface p-4">
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

export default function LetterPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const t = useTranslations("letters");
  const tCodes = useTranslations("documents.errors.codes");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useEventError();
  const { decide } = useNoticesAccess();
  const [letter, setLetter] = useState<LetterView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [clocks, setClocks] = useState<Record<string, ClockView>>({});
  // Bumped after every load, so the next poll is scheduled even when nothing changed.
  const [loads, setLoads] = useState(0);
  const [gaveUp, setGaveUp] = useState(false);
  const pollingSince = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      setLetter(await noticesApi.getLetter(id));
      setError(null);
    } catch (err) {
      const missing = err instanceof ApiError && err.status === 404;
      if (missing) setLetter(null); // never show a removed letter under "not found"
      setError(missing ? { text: t("notFound"), signInAgain: false } : toNotice(err));
    } finally {
      setLoads((n) => n + 1);
    }
  }, [id, t, toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  const projectId = letter?.project_id;
  useEffect(() => {
    if (projectId) rememberProject(projectId);
  }, [projectId]);

  const running = !!letter && LETTER_RUNNING.includes(letter.reading_status);
  useEffect(() => {
    if (!running || gaveUp) return;
    pollingSince.current ??= Date.now();
    const since = pollingSince.current;
    const timer = setTimeout(() => {
      if (Date.now() - since >= POLL_LIMIT_MS) setGaveUp(true);
      else void load();
    }, POLL_MS);
    return () => clearTimeout(timer); // also on unmount
  }, [running, gaveUp, loads, load]);

  function checkAgain() {
    pollingSince.current = Date.now();
    setGaveUp(false);
    void load();
  }

  function onDecided(event: EventView, clock?: ClockView) {
    setLetter((l) => l && { ...l, events: l.events.map((e) => (e.id === event.id ? event : e)) });
    if (clock) setClocks((c) => ({ ...c, [event.id]: clock }));
  }

  // Why reading failed, from its code only: the server's own text is never shown.
  const failedText = (code: string | null) =>
    isLicenceCode(code)
      ? tCodes(code as string)
      : code && KNOWN_FAILURES.includes(code)
        ? t(`failed.${code}`)
        : t("failed.generic");

  const status = letter?.reading_status;

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {letter && (
        <Link
          href={`${projectHref(letter.project_id, "contract")}?tab=letters`}
          className="text-sm underline-offset-2 hover:underline"
        >
          {t("backToLetters")}
        </Link>
      )}
      {error && <Alert notice={error} />}
      {!error && !letter && <p className="text-muted">{t("loading")}</p>}
      {letter && status && (
        <>
          <header className="space-y-1">
            <h1 dir="auto" className="font-display text-2xl font-medium">
              {letter.title}
            </h1>
            <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
              <LetterStatusBadge status={status} />
              <span>{t("uploaded", { date: formatDualTimestamp(letter.created_at, locale) })}</span>
              <span aria-hidden="true">·</span>
              <Link
                href={`/documents/${letter.document_id}`}
                className="text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
              >
                {t("upload.openLetter")}
              </Link>
            </p>
          </header>

          {running && !gaveUp && (
            <p role="status" className="rounded-sm bg-surface p-4 text-muted">
              {status === "queued" ? t("queued") : t("reading")}
            </p>
          )}
          {running && gaveUp && (
            <p
              role="status"
              className="flex flex-wrap items-center gap-3 rounded-sm bg-surface p-4"
            >
              <span>{t("stillReading")}</span>
              <button
                type="button"
                onClick={checkAgain}
                className="rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-lapis"
              >
                {t("checkAgain")}
              </button>
            </p>
          )}
          {status === "failed" && (
            <Alert notice={{ text: failedText(letter.error_code), signInAgain: false }} />
          )}

          {status === "done" && (letter.uncited_count > 0 || letter.invalid_count > 0) && (
            <p className="text-sm text-muted">
              {letter.uncited_count > 0 && t("dropped", { count: letter.uncited_count })}{" "}
              {letter.invalid_count > 0 && t("invalid", { count: letter.invalid_count })}
            </p>
          )}

          {(status === "done" || letter.events.length > 0) && (
            <div className="space-y-3">
              <h2 className="font-display text-lg font-medium">{t("eventsTitle")}</h2>
              {letter.events.length === 0 ? (
                <p className="text-muted">{t("noEvents")}</p>
              ) : (
                <ul className="space-y-3">
                  {letter.events.map((e) => (
                    <EventCard
                      key={e.id}
                      event={e}
                      canDecide={decide}
                      onDecided={onDecided}
                      clock={clocks[e.id]}
                    />
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
