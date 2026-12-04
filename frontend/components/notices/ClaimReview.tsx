"use client";

import { useLocale, useTranslations } from "next-intl";
import { useContext, useEffect, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineSummary } from "@/components/notices/DeadlineList";
import { STATUS_TONE } from "@/components/notices/ClaimsList";
import { DualDate } from "@/components/pmo/DualDate";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { projectHref } from "@/lib/nav";
import {
  CLAIM_STATUSES,
  noticesApi,
  useEventError,
  useOwnerNames,
  type ActivityEvidence,
  type ClaimReview as ClaimReviewData,
  type ClaimStatus,
  type UpdateFigure,
} from "@/lib/notices-api";

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

function Panel({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <Card as="section" aria-labelledby={`claim-${id}`} className="space-y-3 p-4">
      <h2 id={`claim-${id}`} className="font-display text-lg font-semibold">
        {title}
      </h2>
      {children}
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5 tabular-nums">{children}</dd>
    </div>
  );
}

/** One schedule update's figures for an activity, or the reason there are none. */
function Figure({
  figure,
  missing,
}: {
  figure: UpdateFigure | null;
  /** What to say when there is no update to read the activity from. */
  missing: string;
}) {
  const t = useTranslations("claims.evidence");
  const locale = useLocale();
  if (figure === null) return <p className="text-muted">{missing}</p>;
  const header = (
    <p className="text-xs text-muted tabular-nums">
      {t("update", { n: figure.update_number })} · <DualDate value={figure.data_date} />
    </p>
  );
  if (!figure.found) {
    return (
      <div className="space-y-1">
        {header}
        <p>{t("notInUpdate", { n: figure.update_number })}</p>
      </div>
    );
  }
  const days = figure.total_float_days;
  const number = new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 2 });
  return (
    <div className="space-y-1">
      {header}
      <p className="tabular-nums">
        {days === null ? t("noFloat") : t("float", { count: days, days: number.format(days) })}
      </p>
      <p className="flex flex-wrap gap-1.5">
        {figure.is_critical && <Pill tone="amber">{t("critical")}</Pill>}
        {figure.driving_path && <Pill tone="lapis">{t("driving")}</Pill>}
        {figure.finished && <Pill tone="green">{t("finished")}</Pill>}
      </p>
    </div>
  );
}

function EvidenceRow({ item, awareOn }: { item: ActivityEvidence; awareOn: string | null }) {
  const t = useTranslations("claims.evidence");
  const noSchedule = item.before === null && item.latest === null;
  const beforeMissing = noSchedule
    ? t("noSchedule")
    : awareOn === null
      ? t("noAwareDate")
      : t("noUpdateBefore");
  return (
    <li data-testid="claim-activity" className="rounded-[var(--radius-ctl)] border border-line p-3">
      <p className="font-medium">
        <span className="tabular-nums">{item.code}</span>
        {item.name && (
          <>
            <span aria-hidden="true"> · </span>
            <bdi>{item.name}</bdi>
          </>
        )}
      </p>
      <div className="mt-2 grid gap-3 sm:grid-cols-2">
        <div>
          <h3 className="text-xs font-medium text-muted">{t("before")}</h3>
          <Figure figure={item.before} missing={beforeMissing} />
        </div>
        <div>
          <h3 className="text-xs font-medium text-muted">{t("latest")}</h3>
          <Figure figure={item.latest} missing={t("noSchedule")} />
        </div>
      </div>
    </li>
  );
}

/** Activity codes typed as a list: split on commas and white space, each once, in order. */
function parseActivityCodes(text: string): string[] {
  return [...new Set(text.split(/[\s,،]+/).filter((code) => code !== ""))];
}

const sameCodes = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((code, i) => code === b[i]);

/**
 * The claim's status, claimed days and schedule activity codes, for a contracts manager or
 * admin. The saved claim comes back with its evidence read again for the codes.
 */
function ClaimEdit({
  claim,
  onSaved,
}: {
  claim: ClaimReviewData;
  onSaved: (claim: ClaimReviewData) => void;
}) {
  const t = useTranslations("claims.edit");
  const ts = useTranslations("claims.statuses");
  const toNotice = useEventError();
  const [status, setStatus] = useState<ClaimStatus>(claim.status);
  const [days, setDays] = useState(claim.claimed_days === null ? "" : String(claim.claimed_days));
  const [codesText, setCodesText] = useState(claim.activity_codes.join(", "));
  const codes = parseActivityCodes(codesText);
  const codesChanged = !sameCodes(codes, claim.activity_codes);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const valid = days === "" || /^\d+$/.test(days);
  const changed =
    status !== claim.status ||
    days !== (claim.claimed_days === null ? "" : String(claim.claimed_days)) ||
    codesChanged;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid || !changed) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await noticesApi.updateClaim(claim.id, {
        ...(status !== claim.status ? { status } : {}),
        ...(days !== (claim.claimed_days === null ? "" : String(claim.claimed_days))
          ? { claimed_days: days === "" ? null : Number(days) }
          : {}),
        ...(codesChanged ? { activity_codes: codes } : {}),
      });
      onSaved(updated);
      setSaved(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card as="form" onSubmit={(e) => void save(e)} className="space-y-3 p-4">
      <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field
          as="select"
          label={t("status")}
          value={status}
          onChange={(e) => setStatus(e.target.value as ClaimStatus)}
        >
          {CLAIM_STATUSES.map((s) => (
            <option key={s} value={s}>
              {ts(s)}
            </option>
          ))}
        </Field>
        <Field
          label={t("days")}
          inputMode="numeric"
          value={days}
          onChange={(e) => setDays(e.target.value.trim())}
          error={valid ? undefined : t("daysInvalid")}
        />
        <Field
          label={t("codes")}
          hint={t("codesHint")}
          dir="ltr"
          autoComplete="off"
          spellCheck={false}
          value={codesText}
          onChange={(e) => setCodesText(e.target.value)}
          wrapperClassName="sm:col-span-2"
        />
      </div>
      {error && <Alert notice={error} />}
      {saved && (
        <p role="status" className="text-sm text-muted">
          {t("saved")}
        </p>
      )}
      <Button kind="brass" type="submit" disabled={busy || !valid || !changed}>
        {busy ? t("saving") : t("save")}
      </Button>
    </Card>
  );
}

/**
 * One claim to review: its timing, our clocks on it, the schedule evidence of the activities it
 * names, the contract's clause and where the reply is drafted. Dates, days late and float are
 * evidence; the page never says a claim is valid, rejected or out of time.
 */
export function ClaimReview({ projectId, claimId }: { projectId: string; claimId: string }) {
  const t = useTranslations("claims");
  const tr = useTranslations("claims.review");
  const toNotice = useEventError();
  const names = useOwnerNames();
  const { decide } = useNoticesAccess();
  // On a supervision project the user is the Engineer, not the one who asks the Engineer.
  const isEngineer = useContext(PmoProjectContext)?.project?.contract_role === "employer_agent";
  const [claim, setClaim] = useState<ClaimReviewData | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .getClaim(claimId)
      .then((c) => !cancelled && setClaim(c))
      .catch((err) => {
        if (cancelled) return;
        setError(
          err instanceof ApiError && err.status === 404
            ? { text: tr("notFound"), signInAgain: false }
            : toNotice(err),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [claimId, toNotice, tr]);

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      <div>
        <Link
          href={`${projectHref(projectId, "contract")}?tab=claims`}
          className={buttonClass("ghost")}
        >
          {tr("back")}
        </Link>
      </div>
      {error && <Alert notice={error} />}
      {!error && !claim && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {tr("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {claim && (
        <>
          <PageHeader
            title={claim.title}
            titleDir="auto"
            sub={<Pill tone={STATUS_TONE[claim.status]}>{t(`statuses.${claim.status}`)}</Pill>}
          />

          <Panel id="timing" title={tr("timing")}>
            <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <Fact label={tr("received")}>
                {claim.received_on ? <DualDate value={claim.received_on} /> : t("notStated")}
              </Fact>
              <Fact label={tr("aware")}>
                {claim.aware_on ? <DualDate value={claim.aware_on} /> : t("notStated")}
              </Fact>
              <Fact label={tr("limit")}>
                {claim.limit_date ? <DualDate value={claim.limit_date} /> : t("notStated")}
              </Fact>
              <Fact label={tr("late")}>
                {claim.late_by_days === null ? (
                  t("notStated")
                ) : claim.late_by_days > 0 ? (
                  <Pill tone="amber">{t("daysLate", { count: claim.late_by_days })}</Pill>
                ) : (
                  t("daysEarly", { count: Math.abs(claim.late_by_days) })
                )}
              </Fact>
              <Fact label={tr("claimed")}>
                {claim.claimed_days === null
                  ? t("notStated")
                  : t("days", { count: claim.claimed_days })}
              </Fact>
            </dl>
            <p data-testid="claim-evidence-line" className="text-sm text-muted">
              {tr(isEngineer ? "evidenceLineEngineer" : "evidenceLine")}
            </p>
          </Panel>

          <Panel id="clocks" title={tr("clocks")}>
            {claim.clocks.length === 0 ? (
              <p className="text-muted">{tr("noClocks")}</p>
            ) : (
              <ul className="space-y-3">
                {claim.clocks.map((clock) => (
                  <li key={clock.id} className="rounded-[var(--radius-ctl)] border border-line p-3">
                    <DeadlineSummary clock={clock} ownerName={names[clock.owner_user_id]} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel id="evidence" title={tr("evidence")}>
            {claim.evidence.length === 0 ? (
              <p className="text-muted">{tr("noActivities")}</p>
            ) : (
              <ul className="space-y-3">
                {claim.evidence.map((item) => (
                  <EvidenceRow key={item.code} item={item} awareOn={claim.aware_on} />
                ))}
              </ul>
            )}
          </Panel>

          <Panel id="basis" title={tr("basis")}>
            {claim.citations.length === 0 ? (
              <p className="text-muted">{tr("noCitations")}</p>
            ) : (
              <CitationList citations={claim.citations} openAtPage />
            )}
          </Panel>

          <Panel id="response" title={tr("response")}>
            {claim.draft_clock_id ? (
              <Link
                href={`/notices/${claim.draft_clock_id}?tab=draft`}
                className={buttonClass("brass")}
              >
                {tr("openDraft")}
              </Link>
            ) : (
              <>
                <p className="text-muted">{tr("noResponseClock")}</p>
                {/* The next due date comes from a proposed clock: it must be confirmed first. */}
                {claim.next_due && (
                  <p data-testid="claim-confirm-first" className="text-sm text-muted">
                    {tr("confirmFirst")}
                  </p>
                )}
              </>
            )}
          </Panel>

          {decide && <ClaimEdit key={claim.id} claim={claim} onSaved={setClaim} />}
        </>
      )}
    </section>
  );
}
