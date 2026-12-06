"use client";

import { useLocale, useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ConfirmAction } from "@/components/escrow/ConfirmAction";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useEscrowAccess, usePmoAccess } from "@/components/licence/useAccess";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { ImportReport } from "@/components/pmo/ImportReport";
import { MappingEditor } from "@/components/pmo/MappingEditor";
import { usePmoErrorNotice, usePmoText } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { isReadable } from "@/lib/entitlements";
import { projectHref } from "@/lib/nav";
import { useOwnerNames } from "@/lib/notices-api";
import { escrowApi, type UndoView } from "@/lib/escrow-api";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  IMPORT_RUNNING,
  pmoApi,
  POLL_LIMIT_MS,
  POLL_MS,
  type ImportView,
  type ProfileView,
} from "@/lib/pmo-api";

/**
 * One import. While it is queued or parsing the page asks again every 3 s; it stops when the
 * import ends (done, failed, needs_mapping), when the page closes, and after 15 minutes. An
 * escrow-only licence (a P6 import from the escrow setup) reads it too; the mapping stays PMO's,
 * except for the escrow files, whose mapping the escrow licence confirms. An escrow import that
 * finished loading can be undone by a decider (asked first): its rows go, and the import then
 * reads failed / undone.
 */
export default function PmoImportPage({
  params,
}: {
  params: Promise<{ id: string; importId: string }>;
}) {
  const { id: projectId, importId } = use(params);
  const t = useTranslations("pmo.detail");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const say = usePmoText();
  const toNotice = usePmoErrorNotice();
  const { upload, escrowUpload } = usePmoAccess();
  const { decide: escrowDecide } = useEscrowAccess();
  const tEscrow = useTranslations("escrow.import");
  const [undone, setUndone] = useState<UndoView | null>(null);
  const pmo = isReadable(useEntitlements().data, "pmo");
  const names = useOwnerNames();
  const [view, setView] = useState<ImportView | null>(null);
  const [profiles, setProfiles] = useState<ProfileView[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [stopped, setStopped] = useState(false);
  const [pollFailed, setPollFailed] = useState(false);
  // Bumped after the mapping is confirmed: the import is queued again, so polling restarts.
  const [round, setRound] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    setStopped(false);
    setPollFailed(false);
    const poll = async () => {
      try {
        const found = await pmoApi.getImport(importId);
        if (cancelled) return;
        setView(found);
        setError(null);
        if (!IMPORT_RUNNING.includes(found.status)) return;
      } catch (err) {
        if (cancelled) return;
        setError(toNotice(err));
        setPollFailed(true); // polling ends here: the page must not say it is still checking
        return;
      }
      if (Date.now() - started >= POLL_LIMIT_MS) {
        setStopped(true);
        return;
      }
      timer = setTimeout(poll, POLL_MS);
    };
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [importId, round, toNotice]);

  // The mapping of PMO imports is PMO's; the one of an escrow file is the escrow licence's.
  const escrowFile = escrowUpload && view?.source_kind === "escrow";
  useEffect(() => {
    if (!pmo && !escrowFile) return;
    let cancelled = false;
    pmoApi
      .listProfiles()
      .then((list) => !cancelled && setProfiles(list))
      .catch(() => {}); // the editor then lists the fields the proposal maps
    return () => {
      cancelled = true;
    };
  }, [pmo, escrowFile]);

  const running = !!view && IMPORT_RUNNING.includes(view.status);
  const proposal = view?.mapping_proposal;

  return (
    <div className="space-y-6">
      <ToolHeader tool="imports" guide={false} />
      <div>
        <Link href={projectHref(projectId, "imports")} className={buttonClass("ghost")}>
          {t("back")}
        </Link>
      </div>
      {error && <Notice notice={error} />}
      {!view && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {view && (
        <>
          <Card className="space-y-1 p-4">
            <h2 className="font-display text-lg font-semibold">
              {t("title")}: {say.source(view.source_kind)}
            </h2>
            <p data-testid="import-status" className="font-medium">
              {say.status(view.status)}
            </p>
            {running && !stopped && !pollFailed && (
              <p className="text-sm text-muted">{t("running")}</p>
            )}
            {running && pollFailed && (
              <p role="status" data-testid="poll-failed" className="text-sm">
                {t("pollFailed")}
              </p>
            )}
            {running && stopped && (
              <p role="status" className="text-sm">
                {t("stopped")}
              </p>
            )}
            <p className="text-sm text-muted" dir="auto">
              {t("created", {
                name: names[view.created_by] ?? view.created_by,
                date: formatDualTimestamp(view.created_at, locale),
              })}
            </p>
            {view.filenames.length > 0 && (
              <p className="text-sm">
                {t("files")}: <span dir="auto">{say.list(view.filenames)}</span>
              </p>
            )}
          </Card>
          {view.source_kind === "escrow" && view.status === "done" && escrowDecide && (
            <Card className="space-y-2 p-4">
              <p className="text-sm text-muted">{tEscrow("undoIntro")}</p>
              <ConfirmAction
                id={`undo-${view.id}`}
                label={tEscrow("undo")}
                question={tEscrow("undoConfirm")}
                confirmLabel={tEscrow("undoYes")}
                cancelLabel={tEscrow("cancel")}
                act={async () => {
                  setUndone(await escrowApi.undoImport(view.id));
                  setRound((r) => r + 1);
                }}
              />
            </Card>
          )}
          {undone && (
            <p role="status" className="text-sm">
              {tEscrow("undone", {
                units: undone.units,
                payments: undone.payments,
                lines: undone.statement_lines,
              })}
            </p>
          )}
          {(view.report || view.status === "failed") && (
            <ImportReport
              report={view.report}
              errorCode={view.status === "failed" ? view.error_code : null}
            />
          )}
          {view.status === "needs_mapping" && proposal && (upload || escrowFile) && (
            <MappingEditor
              importId={view.id}
              proposal={proposal}
              profile={profiles.find((p) => p.key === proposal.profile_key)}
              report={view.report}
              onConfirmed={() => setRound((r) => r + 1)}
            />
          )}
        </>
      )}
    </div>
  );
}
