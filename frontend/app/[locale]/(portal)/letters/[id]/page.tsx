"use client";

import { useLocale, useTranslations } from "next-intl";
import { use, useCallback, useEffect, useRef, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { VerifiedQuotesLabel } from "@/components/documents/VerifiedQuotesLabel";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { EventCard } from "@/components/notices/EventReview";
import { LetterStatusBadge } from "@/components/notices/LetterUpload";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError } from "@/lib/api";
import { isLicenceCode } from "@/lib/entitlements";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  LETTER_FAILURE_CODES,
  LETTER_RUNNING,
  noticesApi,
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
    <p role="alert" dir="auto" className={NOTICE.error}>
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
        <div>
          <Link
            href={`${projectHref(letter.project_id, "contract")}?tab=letters`}
            className={buttonClass("ghost")}
          >
            {t("backToLetters")}
          </Link>
        </div>
      )}
      {error && <Alert notice={error} />}
      {!error && !letter && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {letter && status && (
        <>
          <PageHeader
            title={letter.title}
            titleDir="auto"
            sub={
              <span className="flex flex-wrap items-center gap-2 text-sm">
                <LetterStatusBadge status={status} />
                <span>
                  {t("uploaded", { date: formatDualTimestamp(letter.created_at, locale) })}
                </span>
                <span aria-hidden="true">·</span>
                <Link
                  href={`/documents/${letter.document_id}`}
                  className="text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
                >
                  {t("upload.openLetter")}
                </Link>
              </span>
            }
          />

          {running && !gaveUp && (
            <Card className="p-4">
              <p role="status" className="text-muted">
                {status === "queued" ? t("queued") : t("reading")}
              </p>
            </Card>
          )}
          {running && gaveUp && (
            <Card className="p-4">
              <p role="status" className="flex flex-wrap items-center gap-3">
                <span>{t("stillReading")}</span>
                <Button kind="ghost" onClick={checkAgain}>
                  {t("checkAgain")}
                </Button>
              </p>
            </Card>
          )}
          {status === "failed" && (
            <Alert notice={{ text: failedText(letter.error_code), signInAgain: false }} />
          )}

          {/* Where the events came from: a reading that ended done only. */}
          {status === "done" && letter.ai_verification === "quotes" && (
            <p>
              <VerifiedQuotesLabel
                verification={letter.ai_verification}
                provider={letter.ai_provider}
              />
            </p>
          )}

          {status === "done" && (letter.uncited_count > 0 || letter.invalid_count > 0) && (
            <p className="text-sm text-muted">
              {letter.uncited_count > 0 && t("dropped", { count: letter.uncited_count })}{" "}
              {letter.invalid_count > 0 && t("invalid", { count: letter.invalid_count })}
            </p>
          )}

          {(status === "done" || letter.events.length > 0) && (
            <Card className="space-y-3 p-4">
              <h2 className="font-display text-lg font-semibold">{t("eventsTitle")}</h2>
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
            </Card>
          )}
        </>
      )}
    </section>
  );
}
