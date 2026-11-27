"use client";

import { useLocale, useTranslations } from "next-intl";
import { use, useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { ClockActions } from "@/components/notices/ClockActions";
import { ClockTabs } from "@/components/notices/ClockTabs";
import { UrgencyBadge } from "@/components/notices/DeadlineList";
import { DraftEditor } from "@/components/notices/DraftEditor";
import { Alert, useDualDate } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import {
  isTheirs,
  noticesApi,
  rememberProject,
  useClockError,
  useOwnerNames,
  type ClockDetail,
  type ContractView,
  type DutyView,
  type EventView,
  type SentView,
} from "@/lib/notices-api";

const STATUS_CLASS: Record<ClockDetail["status"], string> = {
  proposed: "border-amber text-text",
  running: "border-lapis text-lapis",
  sent: "border-green text-on-green",
  withdrawn: "border-line text-muted",
  received: "border-lapis text-text",
};

/** One clock: its duty, event, calculation, evidence, letter draft and history. */
export default function ClockPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const t = useTranslations("clock");
  const tm = useTranslations("clock.markSent");
  const tr = useTranslations("clock.received");
  const locale = useLocale();
  const dual = useDualDate();
  const toNotice = useClockError();
  const { decide, markSent } = useNoticesAccess();
  const ownerNames = useOwnerNames();
  const [clock, setClock] = useState<ClockDetail | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [contract, setContract] = useState<ContractView | null>(null);
  const [contractError, setContractError] = useState<ErrorNotice | null>(null);
  const [duty, setDuty] = useState<DutyView | null | undefined>(undefined);
  const [event, setEvent] = useState<EventView | null | undefined>(undefined);
  const [sent, setSent] = useState<SentView | null>(null);

  const load = useCallback(async () => {
    try {
      setClock(await noticesApi.getClock(id));
      setError(null);
    } catch (err) {
      const missing = err instanceof ApiError && err.status === 404;
      if (missing) setClock(null);
      setError(missing ? { text: t("notFound"), signInAgain: false } : toNotice(err));
    }
  }, [id, t, toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  // The contract (project, letter language), the duty and the event: read once per clock.
  const contractId = clock?.contract_id;
  const dutyId = clock?.duty_id;
  const eventId = clock?.event_id;
  useEffect(() => {
    if (!contractId || !dutyId) return;
    let cancelled = false;
    noticesApi
      .getContract(contractId)
      .then((c) => {
        if (cancelled) return;
        setContract(c);
        setContractError(null);
        rememberProject(c.project_id);
      })
      .catch((err: unknown) => !cancelled && setContractError(toNotice(err)));
    noticesApi
      .getRegister(contractId)
      .then((view) => {
        if (cancelled) return;
        const all = [...view.duties, ...view.previous_confirmed];
        setDuty(all.find((d) => d.id === dutyId) ?? null);
      })
      .catch(() => !cancelled && setDuty(null));
    if (eventId) {
      noticesApi
        .listEvents(contractId, "confirmed")
        .then((events) => !cancelled && setEvent(events.find((e) => e.id === eventId) ?? null))
        .catch(() => !cancelled && setEvent(null));
    } else {
      setEvent(null);
    }
    return () => {
      cancelled = true;
    };
  }, [contractId, dutyId, eventId, toNotice]);

  // Marked sent, or (a watching clock) their notice recorded: both may propose follow-ons.
  const onSent = (result: SentView) => {
    setSent(result);
    setClock(result.clock);
    void load(); // the history too
  };
  const onReceived = onSent;
  const theirs = isTheirs(clock);

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      <Link href="/notices" className="text-sm underline-offset-2 hover:underline">
        {t("backToDeadlines")}
      </Link>
      {error && <Alert notice={error} />}
      {!error && !clock && <p className="text-muted">{t("loading")}</p>}
      {clock && (
        <>
          <header className="space-y-2">
            <h1 className="font-display text-2xl font-medium">
              <span className="tabular-nums">{clock.clause_ref}</span> <bdi>{clock.title}</bdi>
            </h1>
            <p className="flex flex-wrap items-center gap-2 text-sm">
              <span
                data-testid="clock-status"
                className={`rounded-sm border px-1.5 py-0.5 text-xs font-medium ${STATUS_CLASS[clock.status]}`}
              >
                {t(`statuses.${clock.status}`)}
              </span>
              {(clock.status === "running" || clock.status === "proposed") && clock.urgency && (
                <UrgencyBadge urgency={clock.urgency} theirs={theirs} />
              )}
              <span className="tabular-nums">
                {locale === "ar" ? clock.due_dual_ar : clock.due_dual_en}
              </span>
            </p>
            {theirs && (
              <p data-testid="watching-note" className="text-sm text-muted">
                {t("watching")}
              </p>
            )}
          </header>

          {contractError && <Alert notice={contractError} />}
          {decide || markSent ? (
            <ClockActions
              canWrite={decide}
              canMarkSent={markSent}
              clock={clock}
              contractReady={contract !== null}
              projectId={contract?.project_id ?? null}
              onChanged={() => void load()}
              onSent={onSent}
              onReceived={onReceived}
            />
          ) : (
            <p className="text-sm text-muted">{t("readOnly")}</p>
          )}

          {sent && (
            <div className="space-y-3">
              <p role="status" className="text-sm font-medium text-on-green">
                {sent.clock.sent_on &&
                  tm("sent", { date: dual(sent.clock.sent_on) ?? sent.clock.sent_on })}
                {sent.clock.received_on &&
                  tr("recorded", {
                    date: dual(sent.clock.received_on) ?? sent.clock.received_on,
                  })}{" "}
                {sent.follow_ons.length > 0 &&
                  (sent.clock.received_on
                    ? tr("followOns", { count: sent.follow_ons.length })
                    : tm("followOns", { count: sent.follow_ons.length }))}
              </p>
              <FollowOnProposals
                clocks={sent.follow_ons}
                canDecide={decide}
                ownerNames={ownerNames}
                onConfirmed={() => {}}
              />
            </div>
          )}

          <ClockTabs
            clock={clock}
            duty={duty}
            event={event}
            ownerNames={ownerNames}
            draftPanel={
              <DraftEditor
                clock={clock}
                governingLanguage={contract ? contract.governing_language : null}
                canDecide={decide}
              />
            }
          />
        </>
      )}
    </section>
  );
}
