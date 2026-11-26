"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineList } from "@/components/notices/DeadlineList";
import { Alert } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import {
  isTheirs,
  noticesApi,
  useClockError,
  useOwnerNames,
  type DeadlineView,
} from "@/lib/notices-api";

/**
 * Deadlines (the home screen): our running clocks, the other side's periods we watch (with
 * their notices received lately), and proposed follow-ons to confirm.
 */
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
  const placed = deadlines?.filter((d) => d.status !== "proposed") ?? [];
  const ours = placed.filter((d) => !isTheirs(d));
  // The other side's periods: running ones first, then their notices received lately.
  const watching = placed.filter((d) => isTheirs(d) && d.status !== "received");
  const received = placed.filter((d) => isTheirs(d) && d.status === "received");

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
                t("confirmed", {
                  date: (locale === "ar" ? clock.due_dual_ar : clock.due_dual_en) ?? "",
                }),
              );
              void load();
            }}
          />
          <section aria-labelledby="our-deadlines" className="space-y-3">
            <h2 id="our-deadlines" className="font-display text-lg font-medium">
              {t("ours")}
            </h2>
            {ours.length === 0 ? (
              <p className="text-muted">{t("empty")}</p>
            ) : (
              <DeadlineList clocks={ours} ownerNames={ownerNames} />
            )}
          </section>
          {/* Hidden when there is nothing to watch, e.g. a contractor's deadlines only. */}
          {watching.length + received.length > 0 && (
            <section
              aria-labelledby="watching-deadlines"
              className="space-y-3"
              data-testid="watching"
            >
              <header className="space-y-1">
                <h2 id="watching-deadlines" className="font-display text-lg font-medium">
                  {t("theirs")}
                </h2>
                <p className="text-sm text-muted">{t("theirsHint")}</p>
              </header>
              {watching.length > 0 && (
                <DeadlineList clocks={watching} ownerNames={ownerNames} testId="watching-list" />
              )}
              {received.length > 0 && (
                <>
                  <h3 className="font-medium">{t("theirsReceived")}</h3>
                  <DeadlineList
                    clocks={received}
                    ownerNames={ownerNames}
                    keepOrder
                    testId="received-list"
                  />
                </>
              )}
            </section>
          )}
        </>
      )}
    </section>
  );
}
