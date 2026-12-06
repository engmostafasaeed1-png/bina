"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { NOTICE } from "@/components/ui/notice";
import {
  csvRowErrors,
  useEscalationError,
  type CsvRowError,
  type Saved,
} from "@/lib/escalation-api";

/**
 * A CSV file picker that uploads at once. The API takes the whole file or none of it: when it
 * refuses (422 `csv_invalid`) the bad rows are listed here with their line number and why, and
 * nothing was saved. `onDone` runs after a file was saved, so the screen reads its figures again.
 */
export function CsvUpload({
  label,
  hint,
  upload,
  onDone,
}: {
  label: string;
  hint: string;
  upload: (file: File) => Promise<Saved>;
  onDone: () => void;
}) {
  const t = useTranslations("escalation.csv");
  const toNotice = useEscalationError();
  const inputId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [rows, setRows] = useState<CsvRowError[]>([]);
  const [done, setDone] = useState<Saved | null>(null);

  async function send(file: File) {
    setBusy(true);
    setError(null);
    setRows([]);
    setDone(null);
    try {
      setDone(await upload(file));
      onDone();
    } catch (err) {
      setError(toNotice(err));
      setRows(csvRowErrors(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-col gap-1">
        <label htmlFor={inputId} className="text-sm text-muted">
          {label}
        </label>
        <input
          id={inputId}
          type="file"
          accept=".csv,text/csv"
          disabled={busy}
          aria-describedby={`${inputId}-hint`}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = ""; // the same file can be chosen again after a fix
            if (file) void send(file);
          }}
          className="text-sm"
        />
        <p id={`${inputId}-hint`} className="text-xs text-muted">
          {hint}
        </p>
      </div>
      {busy && (
        <p role="status" className="text-sm text-muted">
          {t("uploading")}
        </p>
      )}
      {done && (
        <p role="status" className={NOTICE.ok}>
          {t("saved", { created: done.created, updated: done.updated })}
        </p>
      )}
      {error && <Notice notice={error} />}
      {rows.length > 0 && (
        <ul aria-label={t("rowsLabel")} data-testid="csv-errors" className="space-y-1 text-sm">
          {rows.slice(0, 50).map((r) => (
            <li key={r.row} className="flex gap-2">
              <span className="font-medium tabular-nums">{t("row", { row: r.row })}</span>
              <span dir="auto">{r.error}</span>
            </li>
          ))}
          {rows.length > 50 && (
            <li className="text-muted">{t("more", { count: rows.length - 50 })}</li>
          )}
        </ul>
      )}
    </div>
  );
}
