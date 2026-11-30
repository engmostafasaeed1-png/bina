"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { formatDualDateTimeInZone, type DualLocale } from "@/lib/hijri";
import {
  SubmissionError,
  submissionApi,
  type EnvelopeKind,
  type Receipt,
  type SubmissionErrorCode,
  type SubmissionPage,
} from "@/lib/submission-api";

const ENVELOPES: readonly EnvelopeKind[] = ["technical", "commercial"];
const ACCEPT: Record<EnvelopeKind, string> = {
  technical: ".pdf,application/pdf",
  commercial: ".pdf,.xlsx,.csv,application/pdf,text/csv",
};

function codeOf(error: unknown): SubmissionErrorCode {
  return error instanceof SubmissionError ? error.code : "generic";
}

/** A point in time in both calendars, with the time where the bidder is. */
export function useDateTime(): (value: string) => string {
  const locale: DualLocale = useLocale() === "ar" ? "ar" : "en";
  return useCallback(
    (value: string) => {
      try {
        const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
        return formatDualDateTimeInZone(value, locale, zone);
      } catch {
        return value;
      }
    },
    [locale],
  );
}

/** "1.2 MB" / "34 KB", Latin digits. */
export function fileSize(bytes: number): string {
  if (bytes >= 1_048_576) return `${(bytes / 1_048_576).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/**
 * A bidder's sealed submission page, opened from the secret link (no sign-in). It shows the
 * tender's title and deadline (both calendars), an upload area per envelope while uploads are
 * open, and a receipt per file received: the server's time and the file's SHA-256.
 */
export function SubmissionScreen({ token }: { token: string }) {
  const t = useTranslations("submission");
  const [page, setPage] = useState<SubmissionPage | null>(null);
  const [failure, setFailure] = useState<SubmissionErrorCode | null>(null);
  const dateTime = useDateTime();

  useEffect(() => {
    let cancelled = false;
    submissionApi.page(token).then(
      (p) => !cancelled && setPage(p),
      (e: unknown) => !cancelled && setFailure(codeOf(e)),
    );
    return () => {
      cancelled = true;
    };
  }, [token]);

  if (failure) {
    return (
      <Shell>
        <p role="alert" className={NOTICE.error}>
          {t(`errors.${failure}`)}
        </p>
      </Shell>
    );
  }
  if (!page) {
    return (
      <Shell>
        <p className="text-sm text-muted">{t("loading")}</p>
      </Shell>
    );
  }

  const added = (receipt: Receipt) =>
    setPage((p) => (p ? { ...p, receipts: [...p.receipts, receipt] } : p));
  const closed = () => setPage((p) => (p ? { ...p, open: false } : p));

  return (
    <Shell>
      <Card as="section" className="space-y-2 p-5" aria-labelledby="submission-title">
        <p className="text-sm text-muted">{t("kicker")}</p>
        <h1 id="submission-title" dir="auto" className="font-display text-2xl font-semibold">
          {page.title}
        </h1>
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted">{t("deadline")}</span>
          {page.deadline ? (
            <time dateTime={page.deadline} data-testid="deadline">
              {dateTime(page.deadline)}
            </time>
          ) : (
            <span>{t("noDeadline")}</span>
          )}
          <Pill tone={page.open ? "green" : "grey"}>{page.open ? t("open") : t("closed")}</Pill>
        </p>
        <p className="text-sm text-muted">{t(page.open ? "openHint" : "closedHint")}</p>
      </Card>
      <div className="grid gap-4 md:grid-cols-2">
        {ENVELOPES.map((kind) => (
          <EnvelopeUpload
            key={kind}
            token={token}
            kind={kind}
            open={page.open}
            onReceived={added}
            onClosed={closed}
          />
        ))}
      </div>
      <Receipts receipts={page.receipts} />
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  const t = useTranslations("submission");
  return (
    <main className="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
      <p className="font-display text-sm font-semibold text-muted">{t("product")}</p>
      {children}
    </main>
  );
}

function EnvelopeUpload({
  token,
  kind,
  open,
  onReceived,
  onClosed,
}: {
  token: string;
  kind: EnvelopeKind;
  open: boolean;
  onReceived: (receipt: Receipt) => void;
  onClosed: () => void;
}) {
  const t = useTranslations("submission");
  const dateTime = useDateTime();
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<SubmissionErrorCode | null>(null);
  const [last, setLast] = useState<Receipt | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const receipt = await submissionApi.upload(token, kind, file);
      setLast(receipt);
      setFile(null);
      setInputKey((k) => k + 1);
      onReceived(receipt);
    } catch (err) {
      const code = codeOf(err);
      setError(code);
      if (code === "submission_closed") onClosed();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby={`envelope-${kind}`}>
      <div>
        <h2 id={`envelope-${kind}`} className="font-display text-lg font-semibold">
          {t(`envelopes.${kind}.heading`)}
        </h2>
        <p className="text-sm text-muted">{t(`envelopes.${kind}.hint`)}</p>
      </div>
      <form onSubmit={submit} className="space-y-3">
        <Field
          key={inputKey}
          label={t("file")}
          type="file"
          accept={ACCEPT[kind]}
          disabled={!open || busy}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <Button kind="brass" type="submit" disabled={!open || busy || !file}>
          {busy ? t("uploading") : t("upload")}
        </Button>
      </form>
      {last && (
        <p role="status" className={NOTICE.ok}>
          {t("received", { time: dateTime(last.received_at) })}{" "}
          <code dir="ltr" className="font-mono text-xs break-all">
            {last.sha256}
          </code>
        </p>
      )}
      {error && (
        <p role="alert" className={NOTICE.error}>
          {t(`errors.${error}`)}
        </p>
      )}
    </Card>
  );
}

function Receipts({ receipts }: { receipts: Receipt[] }) {
  const t = useTranslations("submission");
  const dateTime = useDateTime();
  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="receipts-heading">
      <h2 id="receipts-heading" className="font-display text-lg font-semibold">
        {t("receipts.heading")}
      </h2>
      {receipts.length === 0 ? (
        <p className="text-sm text-muted">{t("receipts.none")}</p>
      ) : (
        <ul className="space-y-2" aria-label={t("receipts.heading")}>
          {receipts.map((r) => (
            <li key={r.id} className="rounded-[var(--radius-ctl)] border border-line p-3 text-sm">
              <p className="flex flex-wrap items-center gap-2">
                <Pill tone={r.envelope === "technical" ? "lapis" : "amber"}>
                  {t(`envelopes.${r.envelope}.short`)}
                </Pill>
                <span dir="auto" className="font-semibold">
                  {r.filename}
                </span>
                <span className="text-muted">{fileSize(r.size_bytes)}</span>
              </p>
              <p className="text-muted">
                {t("receipts.receivedAt")}{" "}
                <time dateTime={r.received_at}>{dateTime(r.received_at)}</time>
              </p>
              <p className="text-muted">
                {t("receipts.sha256")}{" "}
                <code dir="ltr" className="font-mono text-xs break-all text-text">
                  {r.sha256}
                </code>
              </p>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted">{t("receipts.keep")}</p>
    </Card>
  );
}
