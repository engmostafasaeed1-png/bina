"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useCoreAccess, useNoticesAccess } from "@/components/licence/useAccess";
import { ChecklistGaps } from "@/components/notices/ChecklistGaps";
import { ContractDocuments } from "@/components/notices/ContractDocuments";
import { RegisterTable } from "@/components/notices/RegisterTable";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError, QUESTION_ERROR_CODES } from "@/lib/api";
import { isLicenceCode } from "@/lib/entitlements";
import {
  noticesApi,
  rememberProject,
  useNoticeError,
  type ContractView,
  type DutyView,
  type RegisterView,
} from "@/lib/notices-api";

const POLL_MS = 5000;
const KNOWN_FAILURES: readonly string[] = QUESTION_ERROR_CODES;

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-surface p-4">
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
  // Embedded in the Contract screen, whose own title is the page's <h1>
  const Title = embedded ? "h2" : "h1";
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

  const projectId = contract?.project_id;
  useEffect(() => {
    if (projectId) rememberProject(projectId);
  }, [projectId]);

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

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {contract && !embedded && (
        <Link
          href={projectHref(contract.project_id, "contract")}
          className="text-sm underline-offset-2 hover:underline"
        >
          {t("backToProject")}
        </Link>
      )}
      {error && <Alert notice={error} />}
      {!error && (!contract || !view) && <p className="text-muted">{t("loading")}</p>}
      {contract && view && (
        <>
          <header className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <Title dir="auto" className="font-display text-2xl font-medium">
                {contract.title}
              </Title>
              <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted">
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
                    <span data-testid="read-for">
                      {t("readFor", { role: tPmo(`roles.${readFor}`) })}
                    </span>
                  </>
                )}
                {view.checklist_available && !view.checklists_verified && (
                  <span
                    title={t("checklistUnverifiedHint")}
                    className="rounded-sm border border-amber px-2 py-0.5 text-xs text-text"
                  >
                    {t("checklistUnverified")}
                  </span>
                )}
              </p>
              {summary &&
                underReview &&
                view.current_version != null &&
                view.current_version !== summary.version && (
                  <p data-testid="current-version" role="status" className="mt-2 text-sm">
                    <span aria-hidden="true">ⓘ </span>
                    {t("inUse", { current: view.current_version, latest: summary.version })}
                  </p>
                )}
            </div>
            {decide && (
              <button
                type="button"
                onClick={() => void startReading()}
                disabled={starting || reading}
                className="rounded-sm bg-lapis px-4 py-2 text-sm font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:cursor-not-allowed disabled:opacity-50"
              >
                {summary ? t("reread") : t("read")}
              </button>
            )}
          </header>

          {actionError && <Alert notice={actionError} />}

          {summary && staleRole && readFor && (
            <div
              data-testid="stale-role"
              role="status"
              className="space-y-2 rounded-sm border-s-4 border-s-amber bg-surface p-4"
            >
              <p className="text-sm">
                {t("staleRole", {
                  old: tPmo(`roles.${readFor}`),
                  new: tPmo(`roles.${staleRole}`),
                })}
              </p>
              {decide && (
                <button
                  type="button"
                  onClick={() => void startReading()}
                  disabled={starting || reading}
                  className="rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {t("staleRoleRead")}
                </button>
              )}
            </div>
          )}

          {summary?.gc_missing && (
            <div
              data-testid="gc-banner"
              role="status"
              className="rounded-sm border-s-4 border-s-amber bg-surface p-4"
            >
              <p className="font-medium">{t("gcMissing.title")}</p>
              <p className="mt-1 text-sm text-muted">{t("gcMissing.body")}</p>
            </div>
          )}

          <ContractDocuments contract={contract} canEdit={core.decide} onChange={setContract} />

          {summary === null && (
            <div className="max-w-xl overflow-hidden rounded-sm bg-surface">
              <div className="p-8">
                <h2 className="font-display text-xl font-medium">{t("never.title")}</h2>
                <p className="mt-2 text-muted">{t("never.body")}</p>
              </div>
            </div>
          )}
          {reading && (
            <p role="status" className="rounded-sm bg-surface p-4 text-muted">
              {t("reading")}
            </p>
          )}
          {summary?.status === "failed" && (
            <Alert notice={{ text: failedText(summary.error_code), signInAgain: false }} />
          )}

          {summary && summary.status !== "reading" && (
            <>
              {(summary.uncited_count > 0 || summary.invalid_count > 0) && (
                <p className="text-sm text-muted">
                  {summary.uncited_count > 0 && t("dropped", { count: summary.uncited_count })}{" "}
                  {summary.invalid_count > 0 && t("invalid", { count: summary.invalid_count })}
                </p>
              )}
              {view.duties.length > 0 ? (
                <RegisterTable duties={view.duties} canDecide={decide} onDecided={onDecided} />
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
            <div className="space-y-2">
              <h2 className="font-display text-lg font-medium">{t("previousTitle")}</h2>
              <RegisterTable
                duties={view.previous_confirmed}
                canDecide={false}
                onDecided={() => {}}
                previous
              />
            </div>
          )}
        </>
      )}
    </section>
  );
}
