"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { Card } from "@/components/ui/Card";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api";
import {
  isTheirs,
  noticesApi,
  rememberProject,
  useClockError,
  type ClockDetail,
  type ContractView,
  type DutyView,
  type EventView,
  type SentView,
} from "@/lib/notices-api";
import type { Tone } from "@/lib/status";

import { ClockActions } from "./ClockActions";
import { ClockTabs } from "./ClockTabs";
import { UrgencyBadge } from "./DeadlineList";
import { DraftEditor } from "./DraftEditor";
import { Alert, useDualDate } from "./EventReview";
import { FollowOnProposals } from "./FollowOnProposals";

/** The status in words, its tone a hint only. */
const STATUS_TONE: Record<ClockDetail["status"], Tone> = {
  proposed: "amber",
  running: "lapis",
  sent: "green",
  withdrawn: "grey",
  received: "lapis",
};

type Props = {
  id: string;
  ownerNames: Record<string, string>;
  /**
   * The clock was opened (its own address or a chosen card): its project becomes the one being
   * worked on. Not for the list's first clock shown by default.
   */
  remember?: boolean;
  /** The clock changed (an action): the list beside it reloads. */
  onChanged?: () => void;
  /**
   * The follow-ons this detail now offers to confirm (after mark sent or their notice recorded):
   * the list's Needs confirmation group leaves them out, so each shows in one place.
   */
  onFollowOns?: (ids: string[]) => void;
  /** A follow-on was confirmed here. */
  onFollowOnConfirmed?: (clock: ClockDetail) => void;
  /** Changes when an action elsewhere on the screen concerns this clock: it reloads. */
  refresh?: number;
};

/** One clock: its duty, event, calculation, evidence, letter draft and history. */
export function DeadlineDetail({
  id,
  ownerNames,
  remember = false,
  onChanged,
  onFollowOns,
  onFollowOnConfirmed,
  refresh = 0,
}: Props) {
  const t = useTranslations("clock");
  const tm = useTranslations("clock.markSent");
  const tr = useTranslations("clock.received");
  const locale = useLocale();
  const dual = useDualDate();
  const toNotice = useClockError();
  const { decide, markSent } = useNoticesAccess();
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
  }, [load, refresh]);

  // The follow-ons offered here, for the list beside it; none once this clock is left, and none
  // while this detail shows only its error (the list's group then offers them).
  const followOnIds = (sent?.follow_ons ?? []).map((c) => c.id).join(",");
  const failed = error !== null;
  useEffect(() => {
    onFollowOns?.(followOnIds && !failed ? followOnIds.split(",") : []);
  }, [followOnIds, failed, onFollowOns]);
  useEffect(() => () => onFollowOns?.([]), [onFollowOns]);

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
        if (remember) rememberProject(c.project_id);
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
  }, [contractId, dutyId, eventId, toNotice, remember]);

  const changed = () => {
    void load(); // the history too
    onChanged?.();
  };
  // Marked sent, or (a watching clock) their notice recorded: both may propose follow-ons.
  const onSent = (result: SentView) => {
    setSent(result);
    setClock(result.clock);
    changed();
  };
  const onReceived = onSent;
  const theirs = isTheirs(clock);

  if (error) return <Alert notice={error} />;
  if (!clock) {
    return (
      <Card className="p-5">
        <p role="status" className="sr-only">
          {t("loading")}
        </p>
        <Skeleton lines={4} />
      </Card>
    );
  }

  const titleText = `${clock.clause_ref} ${clock.title}`;
  return (
    <div className="flex flex-col gap-4" data-testid="deadline-detail">
      <DetailHeader
        title={
          <>
            <span className="tabular-nums">{clock.clause_ref}</span> <bdi>{clock.title}</bdi>
          </>
        }
        titleText={titleText}
        pills={
          <>
            <span data-testid="clock-status">
              <Pill tone={STATUS_TONE[clock.status]}>{t(`statuses.${clock.status}`)}</Pill>
            </span>
            {(clock.status === "running" || clock.status === "proposed") && clock.urgency && (
              <UrgencyBadge urgency={clock.urgency} theirs={theirs} />
            )}
          </>
        }
        meta={
          <span className="tabular-nums">
            {locale === "ar" ? clock.due_dual_ar : clock.due_dual_en}
          </span>
        }
        actions={
          decide || markSent ? (
            <ClockActions
              canWrite={decide}
              canMarkSent={markSent}
              clock={clock}
              contractReady={contract !== null}
              projectId={contract?.project_id ?? null}
              onChanged={changed}
              onSent={onSent}
              onReceived={onReceived}
            />
          ) : (
            <p className="text-sm text-muted">{t("readOnly")}</p>
          )
        }
      >
        {theirs && (
          <p data-testid="watching-note" className="mt-2 text-sm text-muted">
            {t("watching")}
          </p>
        )}
      </DetailHeader>

      {contractError && <Alert notice={contractError} />}

      {sent && (
        <Card className="space-y-3 p-5">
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
            headingLevel={3}
            onConfirmed={(confirmed) => onFollowOnConfirmed?.(confirmed)}
          />
        </Card>
      )}

      <Card className="p-5">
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
      </Card>
    </div>
  );
}
