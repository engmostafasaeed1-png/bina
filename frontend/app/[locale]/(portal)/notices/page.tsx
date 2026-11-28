"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineList } from "@/components/notices/DeadlineList";
import { Alert } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import { noticesApi, useClockError, useOwnerNames, type DeadlineView } from "@/lib/notices-api";

/** Deadlines (the home screen): running clocks, and proposed follow-ons to confirm. */
export default function DeadlinesPage() {
  const t = useTranslations("deadlines");
  const toNotice = useClockError();
  const { decide } = useNoticesAccess();
  const ownerNames = useOwnerNames();
  const [deadlines, setDeadlines] = useState<DeadlineView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const locale = useLocale();
  // Said here, not on the card: the reload moves a confirmed card out of its group.
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDeadlines(await noticesApi.listDeadlines());
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    }
  }, [toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  const proposed = deadlines?.filter((d) => d.status === "proposed") ?? [];
  const running = deadlines?.filter((d) => d.status !== "proposed") ?? [];

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      <header className="space-y-1">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="text-sm text-muted">{t("intro")}</p>
      </header>
      {error && <Alert notice={error} />}
      {note && (
        <p role="status" data-testid="confirmed-note" className="text-sm font-medium text-done">
          {note}
        </p>
      )}
      {!error && deadlines === null && <p className="text-muted">{t("loading")}</p>}
      {deadlines && (
        <>
          <FollowOnProposals
            clocks={proposed}
            canDecide={decide}
            ownerNames={ownerNames}
            onConfirmed={(clock) => {
              setNote(
                t("confirmed", { date: locale === "ar" ? clock.due_dual_ar : clock.due_dual_en }),
              );
              void load();
            }}
          />
          <section aria-labelledby="running-deadlines" className="space-y-3">
            <h2 id="running-deadlines" className="font-display text-lg font-medium">
              {t("running")}
            </h2>
            {running.length === 0 ? (
              <p className="text-muted">{t("empty")}</p>
            ) : (
              <DeadlineList clocks={running} ownerNames={ownerNames} />
            )}
          </section>
        </>
      )}
    </section>
  );
}
