"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { TABLE_CLASS, TD_CLASS, TH_CLASS } from "@/components/ui/DataTable";
import { Link } from "@/i18n/navigation";
import {
  DRAFT_ROW_FIELDS,
  tendersApi,
  useTenderError,
  type DraftRowField,
  type DraftRowIn,
  type DraftRowView,
  type ExtractionConfirmed,
  type ExtractionDraftView,
} from "@/lib/tenders-api";

const INPUT_CLASS =
  "w-full min-w-16 rounded-[var(--radius-ctl)] border border-line bg-surface px-2 py-1 text-sm focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-lapis";
const NUMERIC: readonly DraftRowField[] = ["qty", "rate", "amount"];

type Row = DraftRowView;

function asInput(row: Row): DraftRowIn {
  return {
    id: row.id,
    ref: row.ref,
    description: row.description,
    unit: row.unit,
    qty: row.qty,
    rate: row.rate,
    amount: row.amount,
  };
}

/**
 * The rows the AI read from a bidder's priced BOQ (a PDF), for a person to review before any of
 * them becomes a bid. Each row links to the page it was read from. A row whose quantity x rate
 * is not its amount (the rules' arithmetic tolerance, worked out by the API on the saved rows)
 * is tinted amber. An editor edits cells, removes rows, saves, then confirms (the rows go
 * through the bid import) or discards the extraction. Other users read the table only.
 */
export function ExtractionReview({
  draft,
  bidderName,
  canEdit,
  onSaved,
  onConfirmed,
  onDiscarded,
}: {
  draft: ExtractionDraftView;
  bidderName: string;
  canEdit: boolean;
  onSaved: (draft: ExtractionDraftView) => void;
  onConfirmed: (result: ExtractionConfirmed) => void;
  onDiscarded: (draft: ExtractionDraftView) => void;
}) {
  const t = useTranslations("tenders.extraction");
  const toNotice = useTenderError();
  const [rows, setRows] = useState<Row[]>(draft.rows);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"save" | "confirm" | "discard" | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const editable = canEdit && draft.status === "draft";
  const flagged = rows.filter((r) => r.check).length;
  const blank = rows.some((r) => !(r.description ?? "").trim());

  // Show the server's rows again only when the draft itself changed (another draft, or a save:
  // a new `updated_at`), never while this reviewer has unsaved edits. A list re-read that hands
  // over the same draft as a new object changes nothing here.
  const version = `${draft.id}|${draft.updated_at ?? ""}`;
  const [shown, setShown] = useState(version);
  if (version !== shown && !dirty) {
    setShown(version);
    setRows(draft.rows);
  }

  const change = (rowId: string, field: DraftRowField, value: string) => {
    setRows((current) => current.map((r) => (r.id === rowId ? { ...r, [field]: value } : r)));
    setDirty(true);
  };
  const remove = (rowId: string) => {
    setRows((current) => current.filter((r) => r.id !== rowId));
    setDirty(true);
  };

  const save = async (): Promise<boolean> => {
    setBusy("save");
    setError(null);
    try {
      const saved = await tendersApi.editExtractionDraft(draft.id, rows.map(asInput));
      setDirty(false);
      onSaved(saved);
      return true;
    } catch (err) {
      setError(toNotice(err));
      return false;
    } finally {
      setBusy(null);
    }
  };
  const confirm = async () => {
    // Unsaved edits are saved first: the API imports the rows it holds.
    if (dirty && !(await save())) return;
    setBusy("confirm");
    setError(null);
    try {
      onConfirmed(await tendersApi.confirmExtractionDraft(draft.id));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(null);
    }
  };
  const discard = async () => {
    setBusy("discard");
    setError(null);
    try {
      onDiscarded(await tendersApi.discardExtractionDraft(draft.id));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section
      className="space-y-3"
      aria-labelledby={`draft-${draft.id}`}
      data-testid="extraction-draft"
    >
      <div className="space-y-1">
        <h3 id={`draft-${draft.id}`} className="font-semibold" dir="auto">
          {t("reviewHeading", { name: bidderName })}
        </h3>
        <p className="text-sm text-muted" dir="auto">
          {t("reviewIntro", { title: draft.document_title })}
        </p>
        <p className={`text-sm ${flagged > 0 ? "text-on-amber" : "text-muted"}`} role="status">
          {flagged > 0 ? t("flagged", { count: flagged }) : t("noFlags")}
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className={TABLE_CLASS} data-testid="extraction-table">
          <caption className="sr-only">{t("caption", { name: bidderName })}</caption>
          <thead>
            <tr>
              <th scope="col" className={TH_CLASS}>
                {t("columns.page")}
              </th>
              {DRAFT_ROW_FIELDS.map((field) => (
                <th
                  key={field}
                  scope="col"
                  className={`${TH_CLASS} ${NUMERIC.includes(field) ? "text-end" : ""}`}
                >
                  {t(`columns.${field}`)}
                </th>
              ))}
              <th scope="col" className={TH_CLASS}>
                {t("columns.check")}
              </th>
              {editable && (
                <th scope="col" className={TH_CLASS}>
                  <span className="sr-only">{t("columns.remove")}</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr
                key={row.id}
                className={row.check ? "bg-tint-amber" : undefined}
                data-testid="extraction-row"
                data-check={row.check ? "true" : "false"}
              >
                <td className={`${TD_CLASS} whitespace-nowrap`}>
                  <Link
                    href={`/documents/${encodeURIComponent(row.document_id)}?page=${row.page}`}
                    title={row.cited_text}
                    className="text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
                  >
                    {t("page", { page: row.page })}
                  </Link>
                </td>
                {DRAFT_ROW_FIELDS.map((field) => (
                  <td
                    key={field}
                    className={`${TD_CLASS} ${NUMERIC.includes(field) ? "text-end tabular-nums" : ""}`}
                  >
                    {editable ? (
                      <input
                        className={`${INPUT_CLASS} ${NUMERIC.includes(field) ? "text-end" : ""}`}
                        value={row[field] ?? ""}
                        onChange={(e) => change(row.id, field, e.target.value)}
                        aria-label={t("cellLabel", {
                          column: t(`columns.${field}`),
                          row: index + 1,
                        })}
                        dir="auto"
                        required={field === "description"}
                        maxLength={field === "description" ? 2000 : 200}
                      />
                    ) : (
                      <span dir="auto">{row[field] ?? ""}</span>
                    )}
                  </td>
                ))}
                <td className={`${TD_CLASS} text-sm`}>
                  {row.check ? <span className="text-on-amber">{t("checkFlag")}</span> : null}
                </td>
                {editable && (
                  <td className={TD_CLASS}>
                    <Button
                      kind="ghost"
                      onClick={() => remove(row.id)}
                      aria-label={t("removeRow", { row: index + 1 })}
                    >
                      {t("remove")}
                    </Button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editable && (
        <div className="flex flex-wrap items-center gap-2">
          <Button kind="ghost" onClick={save} disabled={busy !== null || !dirty || blank}>
            {busy === "save" ? t("saving") : t("save")}
          </Button>
          <Button
            kind="brass"
            onClick={confirm}
            disabled={busy !== null || rows.length === 0 || blank}
          >
            {busy === "confirm" ? t("confirming") : t("confirm")}
          </Button>
          <Button kind="ghost" onClick={discard} disabled={busy !== null}>
            {busy === "discard" ? t("discarding") : t("discard")}
          </Button>
          {dirty && <span className="text-sm text-muted">{t("unsaved")}</span>}
          {blank && (
            <span role="alert" className="text-sm text-on-red">
              {t("emptyDescription")}
            </span>
          )}
        </div>
      )}
      {!canEdit && <p className="text-sm text-muted">{t("readOnly")}</p>}
      {error && <Notice notice={error} />}
    </section>
  );
}
