"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import {
  ENVELOPE_KINDS,
  tendersApi,
  useTenderError,
  type BidderSubmissionView,
  type CommercialImportView,
  type EnvelopeKind,
  type EnvelopeView,
  type LinkIssued,
  type SubmissionsView,
  type TenderView,
} from "@/lib/tenders-api";

import { fileSize, useDateTime } from "./SubmissionScreen";

/** "2027-03-10T15:00" for a datetime-local input, in the user's zone. */
function localInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}`
  );
}

/**
 * Sealed submission on the Bids tab: the deadline, each bidder's secret link (shown once when
 * made, with a copy button) and its envelopes. Until a kind is opened the API gives only how
 * many files came and when; an editor opens the technical envelopes after the deadline, then
 * the commercial ones (with a reason when technical scores are missing), which imports the
 * priced BOQs.
 */
export function SubmissionPanel({
  tender,
  canEdit,
  onReload,
}: {
  tender: TenderView;
  canEdit: boolean;
  /** Read the tender again (the deadline moved, or bids were imported). */
  onReload: () => void;
}) {
  const t = useTranslations("tenders.submission");
  const toNotice = useTenderError();
  const dateTime = useDateTime();
  const [view, setView] = useState<SubmissionsView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [issued, setIssued] = useState<{ name: string; link: LinkIssued } | null>(null);
  const [imports, setImports] = useState<CommercialImportView[] | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    tendersApi.getSubmissions(tender.id).then(setView, (e: unknown) => setError(toNotice(e)));
  }, [tender.id, toNotice]);

  useEffect(load, [load]);

  const act = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  const issue = (bidder: BidderSubmissionView) =>
    act(async () => {
      const link = await tendersApi.issueSubmissionLink(bidder.bidder_id);
      setIssued({ name: bidder.name, link });
      load();
    });
  const revoke = (bidder: BidderSubmissionView) =>
    act(async () => {
      await tendersApi.revokeSubmissionLink(bidder.bidder_id);
      if (issued?.link.bidder_id === bidder.bidder_id) setIssued(null);
      load();
    });
  const openTechnical = () =>
    act(async () => {
      setView(await tendersApi.openTechnical(tender.id));
    });
  const openCommercial = (reason: string | null) =>
    act(async () => {
      const opened = await tendersApi.openCommercial(tender.id, reason);
      setView(opened.submissions);
      setImports(opened.imports);
      onReload();
    });

  const names = new Map((view?.bidders ?? []).map((b) => [b.bidder_id, b.name]));

  return (
    <Card as="section" className="space-y-4 p-5" aria-labelledby="submission-heading">
      <div>
        <h2 id="submission-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      <DeadlineRow
        tender={tender}
        view={view}
        canEdit={canEdit}
        onSaved={() => {
          load();
          onReload();
        }}
      />
      {issued && <ShownOnce name={issued.name} link={issued.link} onDone={() => setIssued(null)} />}
      {error && <Notice notice={error} />}
      {!view ? (
        <p className="text-sm text-muted">{t("loading")}</p>
      ) : view.bidders.length === 0 ? (
        <p className="text-sm text-muted">{t("noBidders")}</p>
      ) : (
        <ul className="space-y-3" aria-label={t("biddersLabel")}>
          {view.bidders.map((b) => (
            <li
              key={b.bidder_id}
              className="space-y-2 rounded-[var(--radius-ctl)] border border-line p-3"
              data-testid={`submission-${b.bidder_id}`}
            >
              <div className="flex flex-wrap items-center gap-2">
                <span dir="auto" className="font-semibold">
                  {b.name}
                </span>
                <Pill tone={b.link.active ? "green" : "grey"}>
                  {b.link.active ? t("linkActive") : t("noLink")}
                </Pill>
                {canEdit && (
                  <span className="ms-auto flex flex-wrap gap-2">
                    <Button kind="ghost" disabled={busy} onClick={() => issue(b)}>
                      {b.link.active
                        ? t("rotate", { name: b.name })
                        : t("generate", { name: b.name })}
                    </Button>
                    {b.link.active && (
                      <Button kind="ghost" disabled={busy} onClick={() => revoke(b)}>
                        {t("revoke", { name: b.name })}
                      </Button>
                    )}
                  </span>
                )}
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {ENVELOPE_KINDS.map((kind) => (
                  <Envelope key={kind} kind={kind} envelope={b[kind]} dateTime={dateTime} />
                ))}
              </div>
            </li>
          ))}
        </ul>
      )}
      {view && canEdit && (
        <OpenActions
          view={view}
          busy={busy}
          onTechnical={openTechnical}
          onCommercial={openCommercial}
        />
      )}
      {view?.commercial_override_reason && (
        <p className={NOTICE.warn} dir="auto">
          {t("overrideUsed", { reason: view.commercial_override_reason })}
        </p>
      )}
      {imports && (
        <div className="space-y-1" data-testid="commercial-imports">
          <h3 className="font-semibold">{t("importsHeading")}</h3>
          <ul className="list-disc space-y-1 ps-5 text-sm">
            {imports.map((i) => (
              <li key={i.bidder_id} dir="auto">
                {i.result
                  ? t("imported", {
                      name: names.get(i.bidder_id) ?? "",
                      matched: i.result.matched,
                    })
                  : t("notImported", {
                      name: names.get(i.bidder_id) ?? "",
                      reason: t(
                        `importCodes.${KNOWN_IMPORT_CODES.includes(i.code ?? "") ? i.code : "other"}`,
                      ),
                    })}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

const KNOWN_IMPORT_CODES: readonly string[] = [
  "no_priced_bid",
  "wrong_file_type",
  "not_tabular",
  "no_header",
  "no_description",
  "no_rate",
];

function DeadlineRow({
  tender,
  view,
  canEdit,
  onSaved,
}: {
  tender: TenderView;
  view: SubmissionsView | null;
  canEdit: boolean;
  onSaved: () => void;
}) {
  const t = useTranslations("tenders.submission");
  const toNotice = useTenderError();
  const dateTime = useDateTime();
  const [value, setValue] = useState(localInput(tender.submission_deadline));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const deadline = view?.deadline ?? tender.submission_deadline;
  const final = Boolean(view?.technical_opened_at);

  useEffect(() => setValue(localInput(tender.submission_deadline)), [tender.submission_deadline]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!value) return;
    setBusy(true);
    setError(null);
    try {
      // The input is the user's local time; the API gets the instant, with its zone (UTC).
      await tendersApi.setSubmissionDeadline(tender.id, new Date(value).toISOString());
      onSaved();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted">{t("deadline")}</span>
        {deadline ? (
          <time dateTime={deadline} data-testid="submission-deadline">
            {dateTime(deadline)}
          </time>
        ) : (
          <span>{t("noDeadline")}</span>
        )}
        {view && (
          <Pill tone={view.open ? "green" : "grey"}>{view.open ? t("open") : t("closed")}</Pill>
        )}
      </p>
      {canEdit && !final && (
        <form onSubmit={save} className="flex flex-wrap items-end gap-3">
          <Field
            label={t("deadlineInput")}
            type="datetime-local"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            hint={t("deadlineHint")}
          />
          <Button kind="ghost" type="submit" disabled={busy || !value}>
            {busy ? t("saving") : t("saveDeadline")}
          </Button>
        </form>
      )}
      {error && <Notice notice={error} />}
    </div>
  );
}

function ShownOnce({ name, link, onDone }: { name: string; link: LinkIssued; onDone: () => void }) {
  const t = useTranslations("tenders.submission");
  const locale = useLocale();
  const [copied, setCopied] = useState(false);
  const url = `${window.location.origin}/${locale}${link.path}`;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false); // no clipboard (an insecure origin): the link stays selectable
    }
  };
  return (
    <div className={`${NOTICE.info} space-y-2`} role="status" data-testid="shown-once">
      <p dir="auto">{t("shownOnce", { name })}</p>
      <code dir="ltr" className="block font-mono text-xs break-all" data-testid="submission-url">
        {url}
      </code>
      <span className="flex flex-wrap gap-2">
        <Button kind="ghost" onClick={copy}>
          {copied ? t("copied") : t("copy")}
        </Button>
        <Button kind="ghost" onClick={onDone}>
          {t("done")}
        </Button>
      </span>
    </div>
  );
}

function Envelope({
  kind,
  envelope,
  dateTime,
}: {
  kind: EnvelopeKind;
  envelope: EnvelopeView;
  dateTime: (value: string) => string;
}) {
  const t = useTranslations("tenders.submission");
  const toNotice = useTenderError();
  const [error, setError] = useState<ErrorNotice | null>(null);
  return (
    <div className="space-y-1 rounded-[var(--radius-ctl)] bg-surface-2 p-2 text-sm">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{t(`kinds.${kind}`)}</span>
        <Pill tone={envelope.files ? "lapis" : "grey"}>
          {envelope.files ? t("opened") : t("sealed")}
        </Pill>
      </p>
      <p className="text-muted">
        {envelope.count === 0
          ? t("nothingReceived")
          : t("received", {
              count: envelope.count,
              time: envelope.last_received_at ? dateTime(envelope.last_received_at) : "",
            })}
      </p>
      {envelope.files && envelope.files.length > 0 && (
        <ul className="space-y-1">
          {envelope.files.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className="text-lapis underline"
                dir="auto"
                onClick={() =>
                  tendersApi.downloadEnvelopeFile(f).catch((e: unknown) => setError(toNotice(e)))
                }
              >
                {f.filename}
              </button>
              <span className="text-muted">{fileSize(f.size_bytes)}</span>
              <code dir="ltr" className="font-mono text-xs break-all text-muted" title={f.sha256}>
                {f.sha256.slice(0, 16)}…
              </code>
            </li>
          ))}
        </ul>
      )}
      {error && <Notice notice={error} />}
    </div>
  );
}

function OpenActions({
  view,
  busy,
  onTechnical,
  onCommercial,
}: {
  view: SubmissionsView;
  busy: boolean;
  onTechnical: () => void;
  onCommercial: (reason: string | null) => void;
}) {
  const t = useTranslations("tenders.submission");
  const separator = useLocale() === "ar" ? "، " : ", ";
  const [overriding, setOverriding] = useState(false);
  const [reason, setReason] = useState("");
  const submitters = view.bidders.filter((b) => b.technical.count + b.commercial.count > 0);
  const missing = submitters.filter((b) => b.technical_score === null);

  if (view.commercial_opened_at) return null;
  return (
    <div className="space-y-2 border-t border-line pt-3">
      <h3 className="font-semibold">{t("openHeading")}</h3>
      {!view.technical_opened_at ? (
        <Button kind="brass" disabled={busy} onClick={onTechnical}>
          {t("openTechnical")}
        </Button>
      ) : (
        <div className="space-y-2">
          {missing.length > 0 && (
            <p className={NOTICE.warn} dir="auto">
              {t("scoresMissing", { names: missing.map((b) => b.name).join(separator) })}
            </p>
          )}
          <span className="flex flex-wrap gap-2">
            <Button
              kind="brass"
              disabled={busy || missing.length > 0}
              onClick={() => onCommercial(null)}
            >
              {t("openCommercial")}
            </Button>
            {missing.length > 0 && !overriding && (
              <Button kind="ghost" disabled={busy} onClick={() => setOverriding(true)}>
                {t("override")}
              </Button>
            )}
          </span>
          {overriding && (
            <form
              className="space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (reason.trim()) onCommercial(reason.trim());
              }}
            >
              <Field
                as="textarea"
                label={t("overrideReason")}
                hint={t("overrideHint")}
                value={reason}
                maxLength={1000}
                required
                dir="auto"
                onChange={(e) => setReason(e.target.value)}
              />
              <Button kind="brass" type="submit" disabled={busy || !reason.trim()}>
                {t("overrideConfirm")}
              </Button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
