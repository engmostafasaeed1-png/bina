"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useCoreAccess, useNoticesAccess } from "@/components/licence/useAccess";
import { ChecklistGaps } from "@/components/notices/ChecklistGaps";
import { VerifiedQuotesLabel } from "@/components/documents/VerifiedQuotesLabel";
import { ContractDocuments } from "@/components/notices/ContractDocuments";
import { RegisterDuties } from "@/components/notices/RegisterDuties";
import { RegisterTable } from "@/components/notices/RegisterTable";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError, QUESTION_ERROR_CODES } from "@/lib/api";
import { isLicenceCode } from "@/lib/entitlements";
import {
  noticesApi,
  useNoticeError,
  type ContractView,
  type DutyView,
  type RegisterView,
} from "@/lib/notices-api";

const POLL_MS = 5000;
const KNOWN_FAILURES: readonly string[] = QUESTION_ERROR_CODES;

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

/**
 * A contract's register: the duties read from it, for review. `embedded` (the Register tab of the
 * Contract screen) leaves out the link back to the project, which the screen's tabs replace.
 */
export function ContractRegister({ id, embedded = false }: { id: string; embedded?: boolean }) {
  const t = useTranslations("register");
  const tp = useTranslations("projects");
  const tPmo = useTranslations("pmo");
  const tAsk = useTranslations("ask");
  const tCodes = useTranslations("documents.errors.codes");
  const toNotice = useNoticeError();
  const { decide } = useNoticesAccess();
  const core = useCoreAccess(); // attaching a document is a Core write
  const [contract, setContract] = useState<ContractView | null>(null);
  const [view, setView] = useState<RegisterView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [actionError, setActionError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);

  const loadRegister = useCallback(async () => {
    try {
      setView(await noticesApi.getRegister(id));
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    }
  }, [id, toNotice]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([noticesApi.getContract(id), noticesApi.getRegister(id)])
      .then(([c, v]) => {
        if (cancelled) return;
        setContract(c);
        setView(v);
      })
      .catch((err) => {
        if (cancelled) return;
        const missing = err instanceof ApiError && err.status === 404;
        setError(missing ? { text: t("notFound"), signInAgain: false } : toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [id, toNotice, t]);

  const reading = view?.register?.status === "reading";
  useEffect(() => {
    if (!reading) return;
    const timer = setTimeout(() => void loadRegister(), POLL_MS);
    return () => clearTimeout(timer);
  }, [reading, view, loadRegister]);

  async function startReading() {
    setStarting(true);
    setActionError(null);
    try {
      await noticesApi.startRegister(id);
      await loadRegister();
    } catch (err) {
      setActionError(toNotice(err));
    } finally {
      setStarting(false);
    }
  }

  function onDecided(duty: DutyView) {
    setView((v) => v && { ...v, duties: v.duties.map((d) => (d.id === duty.id ? duty : d)) });
    void loadRegister(); // a rejection can change the "not found" checklist items
  }

  const summary = view?.register ?? null;
  // The side the duties were read for; when the project's role has changed since, the duties
  // are another side's view and the contract should be read again.
  const readFor = view?.read_for_role ?? null;
  const projectRole = view?.project_role ?? null;
  const staleRole = readFor && projectRole && projectRole !== readFor ? projectRole : null;
  // An older version stays in use only while the latest one still has duties to review; once
  // every one is decided (or all were rejected), the note would be untrue.
  const underReview = view?.duties.some((d) => d.status === "proposed") ?? false;
  // Why reading failed, in the user's language when the code has a sentence (Plan 01 codes).
  const failedText = (code: string | null) =>
    isLicenceCode(code)
      ? tCodes(code as string)
      : code && KNOWN_FAILURES.includes(code)
        ? tAsk(`notices.${code}`)
        : t("failed");

  const meta = contract && view && (
    <span className="flex flex-wrap items-center gap-2">
      <span>{t("title")}</span>
      <span aria-hidden="true">·</span>
      <span>{tp(`forms.${contract.form}`)}</span>
      {summary && (
        <>
          <span aria-hidden="true">·</span>
          <span>{t("version", { version: summary.version })}</span>
        </>
      )}
      {summary && readFor && (
        <>
          <span aria-hidden="true">·</span>
          <span data-testid="read-for">{t("readFor", { role: tPmo(`roles.${readFor}`) })}</span>
        </>
      )}
    </span>
  );
  const unverified =
    view && view.checklist_available && !view.checklists_verified ? (
      <span title={t("checklistUnverifiedHint")}>
        <Pill tone="amber">{t("checklistUnverified")}</Pill>
      </span>
    ) : null;
  const versionNote =
    summary &&
    underReview &&
    view?.current_version != null &&
    view.current_version !== summary.version ? (
      <p data-testid="current-version" role="status" className="mt-2 text-sm text-text">
        <span aria-hidden="true">ⓘ </span>
        {t("inUse", { current: view.current_version, latest: summary.version })}
      </p>
    ) : null;
  const readButton = decide ? (
    <Button kind="brass" onClick={() => void startReading()} disabled={starting || reading}>
      {summary ? t("reread") : t("read")}
    </Button>
  ) : undefined;

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {contract && !embedded && (
        <div>
          <Link
            href={projectHref(contract.project_id, "contract")}
            className={buttonClass("ghost")}
          >
            {t("backToProject")}
          </Link>
        </div>
      )}
      {error && <Alert notice={error} />}
      {!error && (!contract || !view) && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={5} />
        </Card>
      )}
      {contract && view && (
        <>
          {embedded ? (
            <DetailHeader
              title={<span dir="auto">{contract.title}</span>}
              titleText={contract.title}
              pills={unverified}
              meta={meta}
              actions={readButton}
            >
              {versionNote}
            </DetailHeader>
          ) : (
            <>
              <PageHeader
                title={contract.title}
                titleDir="auto"
                guide={{ screen: "register" }}
                sub={
                  <>
                    {meta}
                    {unverified && <span className="ms-2">{unverified}</span>}
                    {versionNote}
                  </>
                }
                actions={readButton}
              />
            </>
          )}

          {actionError && <Alert notice={actionError} />}

          {summary && staleRole && readFor && (
            <div data-testid="stale-role" role="status" className={`space-y-2 ${NOTICE.warn}`}>
              <p className="text-sm">
                {t("staleRole", {
                  old: tPmo(`roles.${readFor}`),
                  new: tPmo(`roles.${staleRole}`),
                })}
              </p>
              {decide && (
                <Button
                  kind="ghost"
                  onClick={() => void startReading()}
                  disabled={starting || reading}
                >
                  {t("staleRoleRead")}
                </Button>
              )}
            </div>
          )}

          {summary?.gc_missing && (
            <div data-testid="gc-banner" role="status" className={NOTICE.warn}>
              <p className="font-medium">{t("gcMissing.title")}</p>
              <p className="mt-1">{t("gcMissing.body")}</p>
            </div>
          )}

          <ContractDocuments contract={contract} canEdit={core.decide} onChange={setContract} />

          {summary === null && <EmptyState title={t("never.title")} body={t("never.body")} />}
          {reading && (
            <Card className="p-4">
              <p role="status" className="text-muted">
                {t("reading")}
              </p>
            </Card>
          )}
          {summary?.status === "failed" && (
            <Alert notice={{ text: failedText(summary.error_code), signInAgain: false }} />
          )}

          {summary && summary.status !== "reading" && (
            <>
              {/* Where the duties came from: a ready reading only, never a failed one. */}
              {summary.status === "ready" && summary.ai_verification === "quotes" && (
                <p>
                  <VerifiedQuotesLabel
                    verification={summary.ai_verification}
                    provider={summary.ai_provider}
                  />
                </p>
              )}
              {(summary.uncited_count > 0 || summary.invalid_count > 0) && (
                <p className="text-sm text-muted">
                  {summary.uncited_count > 0 && t("dropped", { count: summary.uncited_count })}{" "}
                  {summary.invalid_count > 0 && t("invalid", { count: summary.invalid_count })}
                </p>
              )}
              {view.duties.length > 0 ? (
                <RegisterDuties duties={view.duties} canDecide={decide} onDecided={onDecided} />
              ) : (
                summary.status === "ready" && <p className="text-muted">{t("noDuties")}</p>
              )}
              <ChecklistGaps gaps={view.unmatched_checklist} />
              {!view.checklist_available && (
                <p className="text-sm text-muted">{t("noChecklist")}</p>
              )}
            </>
          )}

          {view.previous_confirmed.length > 0 && (
            <Card as="section" aria-labelledby="register-previous" className="space-y-2 p-4">
              <h2 id="register-previous" className="font-display text-lg font-semibold">
                {t("previousTitle")}
              </h2>
              <RegisterTable
                duties={view.previous_confirmed}
                canDecide={false}
                onDecided={() => {}}
                previous
              />
            </Card>
          )}
        </>
      )}
    </section>
  );
}
