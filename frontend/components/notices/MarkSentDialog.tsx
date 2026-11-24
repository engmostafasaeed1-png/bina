"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  fileSignedCopy,
  noticesApi,
  useClockError,
  type ClockDetail,
  type SentView,
} from "@/lib/notices-api";

import { Alert, field, primary, secondary, useDualDate } from "./EventReview";

/** Today's date ("YYYY-MM-DD") on this device; the API checks it again in tenant time. */
export function localToday(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

type Props = {
  clock: ClockDetail;
  /** The clock's project: the signed copy is filed with its letters. */
  projectId: string;
  onSent: (result: SentView) => void;
  onCancel: () => void;
};

/**
 * Record that the notice went out (outside Bina): the date it was sent, which can't be in the
 * future, and the signed copy, both required. The signed copy is uploaded first, then the
 * clock is marked sent with its document id.
 */
export function MarkSentDialog({ clock, projectId, onSent, onCancel }: Props) {
  const t = useTranslations("clock.markSent");
  const ta = useTranslations("clock.actions");
  const toNotice = useClockError();
  const dual = useDualDate();
  const formId = useId();
  const today = localToday();
  const [sentOn, setSentOn] = useState("");
  const [file, setFile] = useState<File | null>(null);
  // The document id of a copy already uploaded, so a retry after an error doesn't upload twice.
  const [uploaded, setUploaded] = useState<{ file: File; id: string } | null>(null);
  const [busy, setBusy] = useState<"uploading" | "saving" | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const future = sentOn !== "" && sentOn > today;
  const ready = sentOn !== "" && !future && file !== null && busy === null;
  const sentDual = sentOn && !future ? dual(sentOn) : null;

  async function submit() {
    if (!ready || !file) return;
    setError(null);
    try {
      let documentId = uploaded?.file === file ? uploaded.id : null;
      if (!documentId) {
        setBusy("uploading");
        const title = t("signedCopyTitle", { clause: clock.clause_ref });
        documentId = await fileSignedCopy(projectId, clock.contract_id, file, title);
        setUploaded({ file, id: documentId });
      }
      setBusy("saving");
      onSent(await noticesApi.markClockSent(clock.id, sentOn, documentId));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <form
      aria-labelledby={`${formId}-legend`}
      className="flex max-w-xl flex-col gap-3 rounded-sm border border-line bg-surface p-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <p id={`${formId}-legend`} className="font-medium">
        {t("legend")}
      </p>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${formId}-date`} className="text-xs text-muted">
          {t("sentOn")}
        </label>
        <input
          id={`${formId}-date`}
          type="date"
          required
          max={today}
          value={sentOn}
          onChange={(e) => setSentOn(e.target.value)}
          aria-invalid={sentOn === "" || future}
          className={`${field} w-44 tabular-nums`}
        />
        {sentOn === "" ? (
          <p className="text-xs text-muted">{t("sentRequired")}</p>
        ) : future ? (
          <p className="text-xs text-urgent">{t("sentFuture")}</p>
        ) : (
          <p data-testid="sent-dual" className="text-xs text-muted tabular-nums">
            {sentDual}
          </p>
        )}
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${formId}-file`} className="text-xs text-muted">
          {t("signedCopy")}
        </label>
        <input
          id={`${formId}-file`}
          type="file"
          accept="application/pdf,.pdf"
          aria-required="true"
          aria-invalid={file === null}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="text-sm"
        />
        <p className="text-xs text-muted">
          {file === null ? t("signedCopyRequired") : t("signedCopyNote")}
        </p>
      </div>
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy === "uploading" ? t("uploading") : busy === "saving" ? ta("saving") : t("submit")}
        </button>
        <button type="button" className={secondary} onClick={onCancel}>
          {ta("cancel")}
        </button>
      </div>
    </form>
  );
}
