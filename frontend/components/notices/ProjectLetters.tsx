"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { EventCard } from "@/components/notices/EventReview";
import { LetterStatusBadge, LetterUpload } from "@/components/notices/LetterUpload";
import { ManualEvent } from "@/components/notices/ManualEvent";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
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
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

/**
 * A project's letters: upload, the list, events waiting for a decision (the Letters tab of the
 * Contract screen).
 */
export function ProjectLetters({ id }: { id: string }) {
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
  const columns: Column<LetterSummary>[] = [
    {
      key: "title",
      header: t("columns.title"),
      cell: (l) => (
        <Link href={`/letters/${l.id}`} dir="auto" className={link}>
          {l.title}
        </Link>
      ),
    },
    {
      key: "contract",
      header: t("columns.contract"),
      cell: (l) => <span dir="auto">{contractTitle(l.contract_id)}</span>,
    },
    {
      key: "uploaded",
      header: t("columns.uploaded"),
      cell: (l) => formatDualTimestamp(l.created_at, locale),
      cellClass: "tabular-nums",
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (l) => <LetterStatusBadge status={l.reading_status} />,
    },
    {
      key: "events",
      header: t("columns.events"),
      cell: (l) => (
        <>
          <span>{t("eventCount", { count: l.event_count })}</span>
          {l.proposed_count > 0 && (
            <span className="ms-2">
              <Pill tone="amber">{t("toDecide", { count: l.proposed_count })}</Pill>
            </span>
          )}
        </>
      ),
    },
  ];

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {error && <Alert notice={error} />}
      {!error && project === null && (
        <Alert notice={{ text: tp("notFound"), signInAgain: false }} />
      )}
      {!error && project === undefined && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {project && letters && (
        <>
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
            <p role="status" className={NOTICE.ok}>
              {t("upload.done")}{" "}
              <Link href={`/letters/${filed.letter_id}`} className={link}>
                {t("upload.openLetter")}
              </Link>
            </p>
          )}

          <Card className="overflow-hidden">
            <div className="p-4">
              <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
              <p dir="auto" className="mt-1 text-muted">
                {project.name}
              </p>
              {letters.length === 0 && <EmptyState compact title={t("empty")} />}
            </div>
            {letters.length > 0 && (
              <DataTable
                caption={t("tableCaption")}
                columns={columns}
                rows={letters}
                rowKey={(l) => l.id}
              />
            )}
          </Card>

          {upload && contracts.length > 0 && !logging && (
            <div>
              <Button kind="ghost" onClick={() => setLogging(true)}>
                {te("manual.open")}
              </Button>
            </div>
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
            <Card data-testid="pending-events" className="space-y-3 p-4">
              <h2 className="font-display text-lg font-semibold">{t("pendingTitle")}</h2>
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
            </Card>
          )}

          {roleDecide && contracts.length > 0 && (
            <Card className="space-y-2 p-4">
              <h2 className="font-display text-lg font-semibold">{t("contractsTitle")}</h2>
              <ul className="space-y-1 text-sm">
                {contracts.map((c) => (
                  <li key={c.id} className="flex min-h-11 flex-wrap items-center gap-3">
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
            </Card>
          )}
        </>
      )}
    </section>
  );
}
