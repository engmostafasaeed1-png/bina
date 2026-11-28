"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { noticesApi, useClockError, type ClockDetail, type DeadlineView } from "@/lib/notices-api";

import { byDueDate, DeadlineCard } from "./DeadlineList";
import { Alert, field, primary, secondary, useDualDate } from "./EventReview";
import { OwnerPicker } from "./OwnerPicker";
import { useReasonText } from "./reasonText";

type Props = {
  /** Proposed follow-on clocks. */
  clocks: DeadlineView[];
  /** The user may confirm (a UI hint: the API checks the role again). */
  canDecide: boolean;
  ownerNames: Record<string, string>;
  /** The clock after it was confirmed and started. */
  onConfirmed: (clock: ClockDetail) => void;
  /** 3 inside a clock's detail, under its own `<h2>`. */
  headingLevel?: 2 | 3;
};

/** The "Needs confirmation" group: follow-on clocks that run only once a person confirms. */
export function FollowOnProposals({
  clocks,
  canDecide,
  ownerNames,
  onConfirmed,
  headingLevel = 2,
}: Props) {
  const t = useTranslations("deadlines");
  const headingId = useId();
  if (clocks.length === 0) return null;
  const Heading = headingLevel === 3 ? "h3" : "h2";
  return (
    <section aria-labelledby={headingId} className="space-y-3">
      <Heading id={headingId} className="font-display text-lg font-medium">
        {t("needsConfirmation")}
      </Heading>
      <p className="text-sm text-muted">{t("needsConfirmationHint")}</p>
      <ul className="space-y-3" data-testid="needs-confirmation">
        {byDueDate(clocks).map((c) => (
          <DeadlineCard key={c.id} clock={c} ownerName={ownerNames[c.owner_user_id]}>
            <ProposedStart clock={c} />
            {canDecide && <ConfirmFollowOn clock={c} onConfirmed={onConfirmed} />}
          </DeadlineCard>
        ))}
      </ul>
    </section>
  );
}

function ProposedStart({ clock }: { clock: DeadlineView }) {
  const t = useTranslations("deadlines");
  const dual = useDualDate();
  const reasonText = useReasonText();
  return (
    <p className="mt-1 text-xs text-muted">
      <span className="tabular-nums">
        {clock.start_date
          ? t("starts", { date: dual(clock.start_date) ?? t("dateOutOfRange") })
          : t("noStart")}
      </span>
      {" · "}
      <bdi>
        {reasonText(clock.start_reason, clock.start_reason_code ? [clock.start_reason_code] : null)}
      </bdi>
    </p>
  );
}

/** Confirm a proposed clock, keeping its owner or choosing another one. */
export function ConfirmFollowOn({
  clock,
  onConfirmed,
}: {
  clock: DeadlineView;
  onConfirmed: (clock: ClockDetail) => void;
}) {
  const t = useTranslations("deadlines");
  const te = useTranslations("events.form");
  const locale = useLocale();
  const toNotice = useClockError();
  const formId = useId();
  const [open, setOpen] = useState(false);
  const [owner, setOwner] = useState(clock.owner_user_id);
  const [ownersReady, setOwnersReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [started, setStarted] = useState<ClockDetail | null>(null);

  if (started) {
    return (
      <p role="status" className="mt-2 text-sm font-medium text-on-green">
        {t("confirmed", {
          date: (locale === "ar" ? started.due_dual_ar : started.due_dual_en) ?? "",
        })}
      </p>
    );
  }
  if (!open) {
    return (
      <div className="mt-2">
        <button type="button" className={secondary} onClick={() => setOpen(true)}>
          {t("confirm")}
        </button>
      </div>
    );
  }

  const ready = owner !== "" && ownersReady && !busy;
  return (
    <form
      className="mt-2 flex max-w-xl flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        setError(null);
        // Unchanged: keep the proposed owner (the API then needs no directory check).
        noticesApi
          .confirmClock(clock.id, owner === clock.owner_user_id ? null : owner)
          .then((confirmed) => {
            setStarted(confirmed);
            onConfirmed(confirmed);
          })
          .catch((err: unknown) => setError(toNotice(err)))
          .finally(() => setBusy(false));
      }}
    >
      <fieldset className="flex flex-col gap-1">
        <legend className="mb-1 text-sm font-medium">{t("confirmLegend")}</legend>
        <label htmlFor={`${formId}-owner`} className="text-xs text-muted">
          {te("owner")}
        </label>
        <OwnerPicker
          id={`${formId}-owner`}
          value={owner}
          onChange={setOwner}
          onAvailable={setOwnersReady}
          className={field}
        />
      </fieldset>
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy ? t("saving") : t("confirmSubmit")}
        </button>
        <button type="button" className={secondary} onClick={() => setOpen(false)}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}
