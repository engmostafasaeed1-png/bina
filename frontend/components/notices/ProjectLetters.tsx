"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { EventCard, secondary } from "@/components/notices/EventReview";
import { LetterStatusBadge, LetterUpload } from "@/components/notices/LetterUpload";
import { ManualEvent } from "@/components/notices/ManualEvent";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  noticesApi,
  rememberProject,
  useEventError,
  type ClockView,
  type ContractView,
  type EventView,
  type LetterFiledView,
  type LetterSummary,
  type ProjectView,
} from "@/lib/notices-api";

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-surface p-4">
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis";

/**
 * A project's letters: upload, the list, events waiting for a decision. `embedded` (the Letters
 * tab of the Contract screen) leaves out the link back to the project, which the screen's own
 * header and tabs replace.
 */
export function ProjectLetters({ id, embedded = false }: { id: string; embedded?: boolean }) {
  const t = useTranslations("letters");
  const tp = useTranslations("projects");
  const te = useTranslations("events");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useEventError();
  const { decide, upload, roleDecide } = useNoticesAccess();
  const [project, setProject] = useState<ProjectView | null | undefined>(undefined);
  const [contracts, setContracts] = useState<ContractView[]>([]);
  const [letters, setLetters] = useState<LetterSummary[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [actionError, setActionError] = useState<ErrorNotice | null>(null);
  const [filed, setFiled] = useState<LetterFiledView | null>(null);
  const [logging, setLogging] = useState(false);
  const [logged, setLogged] = useState(false);
  // Events waiting for a decision (from letters or logged by hand), and those decided here.
  const [pending, setPending] = useState<{ event: EventView; clock?: ClockView }[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      noticesApi.listProjects(),
      noticesApi.listContracts(id),
      noticesApi.listLetters(id),
    ])
      .then(([projects, contractList, letterList]) => {
        if (cancelled) return;
        setProject(projects.find((p) => p.id === id) ?? null);
        setContracts(contractList);
        setLetters(letterList);
        return Promise.all(contractList.map((c) => noticesApi.listEvents(c.id, "proposed")))
          .then((lists) => {
            if (cancelled) return;
            const events = lists.flat().sort((a, b) => b.created_at.localeCompare(a.created_at));
            setPending(events.map((event) => ({ event })));
          })
          .catch((err) => !cancelled && setActionError(toNotice(err)));
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) setProject(null);
        else setError(toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [id, toNotice]);

  useEffect(() => {
    if (project) rememberProject(project.id);
  }, [project]);

  const reloadLetters = useCallback(async () => {
    try {
      setLetters(await noticesApi.listLetters(id));
    } catch (err) {
      setActionError(toNotice(err));
    }
  }, [id, toNotice]);

  async function downloadCsv(e: React.MouseEvent, contractId: string) {
    e.preventDefault(); // the API needs the session token, which a plain link can't send
    setActionError(null);
    try {
      await noticesApi.downloadDismissedCsv(contractId);
    } catch (err) {
      setActionError(toNotice(err));
    }
  }

  const contractTitle = (contractId: string) =>
    contracts.find((c) => c.id === contractId)?.title ?? "";

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {!embedded && (
        <Link href={`/projects/${id}`} className="text-sm underline-offset-2 hover:underline">
          {t("backToProject")}
        </Link>
      )}
      {error && <Alert notice={error} />}
      {!error && project === null && (
        <Alert notice={{ text: tp("notFound"), signInAgain: false }} />
      )}
      {!error && project === undefined && <p className="text-muted">{t("loading")}</p>}
      {project && letters && (
        <>
          <header>
            <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
            <p dir="auto" className="mt-1 text-muted">
              {project.name}
            </p>
          </header>

          {actionError && <Alert notice={actionError} />}

          {upload && contracts.length > 0 && (
            <LetterUpload
              projectId={id}
              contracts={contracts}
              onUploaded={(f) => {
                setFiled(f);
                void reloadLetters();
              }}
            />
          )}
          {filed && (
            <p
              role="status"
              className="rounded-sm border-s-4 border-s-green bg-surface p-3 text-sm"
            >
              {t("upload.done")}{" "}
              <Link href={`/letters/${filed.letter_id}`} className={link}>
                {t("upload.openLetter")}
              </Link>
            </p>
          )}

          {letters.length === 0 ? (
            <p className="text-muted">{t("empty")}</p>
          ) : (
            <div className="overflow-x-auto rounded-sm bg-surface">
              <table className="w-full text-start text-sm">
                <thead>
                  <tr className="border-b border-line text-muted">
                    {(["title", "contract", "uploaded", "status", "events"] as const).map((c) => (
                      <th key={c} scope="col" className="px-4 py-3 text-start font-medium">
                        {t(`columns.${c}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {letters.map((l) => (
                    <tr key={l.id} className="border-b border-line last:border-b-0">
                      <td className="px-4 py-3">
                        <Link href={`/letters/${l.id}`} dir="auto" className={link}>
                          {l.title}
                        </Link>
                      </td>
                      <td dir="auto" className="px-4 py-3">
                        {contractTitle(l.contract_id)}
                      </td>
                      <td className="px-4 py-3 tabular-nums">
                        {formatDualTimestamp(l.created_at, locale)}
                      </td>
                      <td className="px-4 py-3">
                        <LetterStatusBadge status={l.reading_status} />
                      </td>
                      <td className="px-4 py-3">
                        <span>{t("eventCount", { count: l.event_count })}</span>
                        {l.proposed_count > 0 && (
                          <span className="ms-2 rounded-sm border border-amber px-1.5 text-xs text-text">
                            {t("toDecide", { count: l.proposed_count })}
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {upload && contracts.length > 0 && !logging && (
            <button type="button" className={secondary} onClick={() => setLogging(true)}>
              {te("manual.open")}
            </button>
          )}
          {upload && logging && (
            <ManualEvent
              contracts={contracts}
              onCreated={(event) => {
                setLogged(true);
                setPending((list) => [{ event }, ...(list ?? [])]);
              }}
              onCancel={() => setLogging(false)}
            />
          )}
          {logged && (
            <p role="status" className="text-sm text-muted">
              {te("manual.added")}
            </p>
          )}
          {pending && (
            <div data-testid="pending-events" className="space-y-3">
              <h2 className="font-display text-lg font-medium">{t("pendingTitle")}</h2>
              {pending.length === 0 ? (
                <p className="text-muted">{t("pendingEmpty")}</p>
              ) : (
                <ul className="space-y-3">
                  {pending.map(({ event, clock }) => (
                    <EventCard
                      key={event.id}
                      event={event}
                      canDecide={decide}
                      clock={clock}
                      showLetter
                      onDecided={(decided, started) =>
                        setPending((list) =>
                          (list ?? []).map((item) =>
                            item.event.id === decided.id
                              ? { event: decided, clock: started }
                              : item,
                          ),
                        )
                      }
                    />
                  ))}
                </ul>
              )}
            </div>
          )}

          {roleDecide && contracts.length > 0 && (
            <div className="space-y-2">
              <h2 className="font-display text-lg font-medium">{t("contractsTitle")}</h2>
              <ul className="space-y-1 text-sm">
                {contracts.map((c) => (
                  <li key={c.id} className="flex flex-wrap items-center gap-3">
                    <span dir="auto">{c.title}</span>
                    <a
                      href={`/api${noticesApi.dismissedCsvPath(c.id)}`}
                      onClick={(e) => void downloadCsv(e, c.id)}
                      className={link}
                    >
                      {t("dismissedCsv")}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
