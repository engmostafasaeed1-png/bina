"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscrowAccess } from "@/components/licence/useAccess";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import {
  DRAW_NEXT,
  escrowApi,
  pctText,
  useEscrowError,
  type DrawChange,
  type DrawView,
  type EscrowView,
  type EvidenceIn,
} from "@/lib/escrow-api";
import { noticesApi, type ContractDocumentView } from "@/lib/notices-api";

import { ConfirmAction } from "./ConfirmAction";
import { CertificateCheckbox } from "./EscrowDraws";
import { DRAW_STATUS_TONE, escrowHref, isDecimal } from "./shared";

/** Poll the draw every 3 s after "Write with AI", for at most 2 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT = 40;

function Panel({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <Card as="section" aria-labelledby={`draw-${id}`} className="space-y-3 p-4">
      <h3 id={`draw-${id}`} className="font-display text-lg font-semibold">
        {title}
      </h3>
      {children}
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5 tabular-nums">{children}</dd>
    </div>
  );
}

type Changed = (draw: DrawView) => void;

/**
 * One escrow draw: its timeline, the suggested and requested amounts with how the suggestion was
 * worked out, its certificates and evidence, the progress report text (editable while a draft,
 * with "Write with AI"), the status buttons the flow allows from where it is, and the pack. A
 * draft's collected figure can be corrected, and a draft can be deleted (asked first).
 * Changes are for a contracts manager or admin (a UI hint: the API checks again).
 */
export function DrawDetail({
  projectId,
  drawId,
  escrow,
  onOpenDraw,
  onDeleted,
}: {
  projectId: string;
  drawId: string;
  escrow: EscrowView;
  /** Opens another draw (the new draft copied from a rejected one). */
  onOpenDraw?: (drawId: string) => void;
  /** After a draft was deleted: back to the list. */
  onDeleted?: () => void;
}) {
  const t = useTranslations("escrow.draw");
  const ts = useTranslations("escrow.draws.statuses");
  const locale = useLocale();
  const toNotice = useEscrowError();
  const { decide } = useEscrowAccess();
  const [draw, setDraw] = useState<DrawView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    escrowApi
      .getDraw(drawId)
      .then((d) => !cancelled && setDraw(d))
      .catch((err) => {
        if (cancelled) return;
        setError(
          err instanceof ApiError && err.status === 404
            ? { text: t("notFound"), signInAgain: false }
            : toNotice(err),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [drawId, toNotice, t]);

  const draft = draw?.status === "draft";
  const certificates = escrow.certificates.filter((c) => draw?.certificate_ids.includes(c.id));

  return (
    <section className="space-y-4" aria-labelledby="draw-title">
      <div>
        <Link href={escrowHref(projectId, "draws")} className={buttonClass("ghost")}>
          {t("back")}
        </Link>
      </div>
      {error && <Notice notice={error} />}
      {!error && !draw && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {draw && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <h2 id="draw-title" className="font-display text-xl font-semibold" dir="auto">
              {t("title", { stage: draw.stage_name })}
            </h2>
            <Pill tone={DRAW_STATUS_TONE[draw.status]}>{ts(draw.status)}</Pill>
          </div>

          <Panel id="timeline" title={t("timeline.title")}>
            <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {(
                [
                  ["created", draw.created_at],
                  ["submitted", draw.submitted_at],
                  ["approved", draw.approved_at],
                  ["rejected", draw.rejected_at],
                  ["paid", draw.paid_at],
                ] as const
              )
                .filter(([, at]) => at)
                .map(([key, at]) => (
                  <Fact key={key} label={t(`timeline.${key}`)}>
                    <DualDate value={at} timestamp />
                  </Fact>
                ))}
            </dl>
            {draw.decision_note && (
              <p className="text-sm" dir="auto">
                <span className="text-muted">{t("amounts.note")}: </span>
                {draw.decision_note}
              </p>
            )}
          </Panel>

          <Panel id="amounts" title={t("amounts.title")}>
            <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Fact label={t("amounts.suggested")}>
                {draw.suggested_amount === null ? (
                  t("amounts.noSuggestion")
                ) : (
                  <Money amount={draw.suggested_amount} currency="SAR" />
                )}
              </Fact>
              <Fact label={t("amounts.requested")}>
                <Money amount={draw.requested_amount} currency="SAR" />
              </Fact>
              {draw.amount_paid !== null && (
                <Fact label={t("amounts.paid")}>
                  <Money amount={draw.amount_paid} currency="SAR" />
                </Fact>
              )}
              {draw.collected_to_date !== null && (
                <Fact label={t("amounts.collected")}>
                  <Money amount={draw.collected_to_date} currency="SAR" />
                  {draw.collected_as_of && (
                    <span className="block text-xs text-muted">
                      <DualDate value={draw.collected_as_of} />
                    </span>
                  )}
                </Fact>
              )}
              {draw.expected_pct !== null && (
                <Fact label={t("amounts.expected")}>{pctText(draw.expected_pct, locale)}</Fact>
              )}
            </dl>
            <div>
              <h4 className="text-xs font-medium text-muted">{t("amounts.how")}</h4>
              <p dir="auto">{draw.suggestion_explained[locale === "ar" ? "ar" : "en"]}</p>
            </div>
            {decide && draft && <RequestedEdit draw={draw} onChanged={setDraw} />}
            {decide && draft && <CollectedEdit draw={draw} onChanged={setDraw} />}
          </Panel>

          <Panel id="certificates" title={t("certificates.title")}>
            {decide && draft ? (
              <CertificatesEdit draw={draw} escrow={escrow} onChanged={setDraw} />
            ) : certificates.length === 0 ? (
              <p className="text-muted">{t("certificates.none")}</p>
            ) : (
              <ul className="space-y-1">
                {certificates.map((c) => (
                  <li key={c.id} dir="auto">
                    {t("certificates.item", {
                      pct: pctText(c.certified_pct, locale) ?? c.certified_pct,
                      scope: c.wbs_code ?? t("certificates.wholeProject"),
                      by: c.issued_by,
                    })}
                    <span className="text-muted tabular-nums">
                      {" "}
                      · <DualDate value={c.issued_on} />
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel id="evidence" title={t("evidence.title")}>
            <EvidencePanel
              projectId={projectId}
              draw={draw}
              editable={decide && draft}
              onChanged={setDraw}
            />
          </Panel>

          <Panel id="report" title={t("report.title")}>
            <ReportPanel draw={draw} editable={decide && draft} onChanged={setDraw} />
          </Panel>

          <Panel id="actions" title={t("actions.title")}>
            <StatusActions
              draw={draw}
              decide={decide}
              onChanged={setDraw}
              onOpenDraw={onOpenDraw}
              onDeleted={onDeleted}
            />
          </Panel>
        </>
      )}
    </section>
  );
}

/** Sends one change and hands back the saved draw; `error` holds a refusal's sentence. */
function useDrawChange(drawId: string, onChanged: Changed) {
  const toNotice = useEscrowError();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [saved, setSaved] = useState(false);
  async function change(body: DrawChange): Promise<boolean> {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      onChanged(await escrowApi.updateDraw(drawId, body));
      setSaved(true);
      return true;
    } catch (err) {
      setError(toNotice(err));
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { change, busy, error, saved };
}

function RequestedEdit({ draw, onChanged }: { draw: DrawView; onChanged: Changed }) {
  const t = useTranslations("escrow.draw.amounts");
  const tn = useTranslations("escrow.draws.new");
  const plain = String(Number(draw.requested_amount));
  const [value, setValue] = useState(plain);
  const { change, busy, error } = useDrawChange(draw.id, onChanged);
  const valid = isDecimal(value, 4);
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (valid && value !== plain) void change({ requested_amount: value });
      }}
      className="flex flex-wrap items-end gap-2"
    >
      <Field
        label={t("editRequested")}
        inputMode="decimal"
        dir="ltr"
        value={value}
        onChange={(e) => setValue(e.target.value.trim())}
        error={valid ? undefined : tn("amountInvalid")}
      />
      <Button kind="ghost" type="submit" disabled={busy || !valid || value === plain}>
        {t("saveRequested")}
      </Button>
      {error && <Notice notice={error} />}
    </form>
  );
}

/**
 * A draft's collected figure and its date, corrected by hand: the suggestion is worked out again
 * from them (the requested amount stays as it was).
 */
function CollectedEdit({ draw, onChanged }: { draw: DrawView; onChanged: Changed }) {
  const t = useTranslations("escrow.draw.amounts");
  const tn = useTranslations("escrow.draws.new");
  const plain = draw.collected_to_date === null ? "" : String(Number(draw.collected_to_date));
  const plainOn = draw.collected_as_of ?? "";
  const [value, setValue] = useState(plain);
  const [on, setOn] = useState(plainOn);
  const { change, busy, error } = useDrawChange(draw.id, onChanged);
  const valid = value === "" || isDecimal(value, 4);
  const changed = (value !== plain && value !== "") || (on !== plainOn && on !== "");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!valid || !changed) return;
        void change({
          ...(value !== plain && value !== "" ? { collected_to_date: value } : {}),
          ...(on !== plainOn && on !== "" ? { collected_as_of: on } : {}),
        });
      }}
      className="flex flex-wrap items-end gap-2"
    >
      <Field
        label={t("editCollected")}
        inputMode="decimal"
        dir="ltr"
        value={value}
        onChange={(e) => setValue(e.target.value.trim())}
        error={valid ? undefined : tn("amountInvalid")}
      />
      <Field
        label={t("editCollectedAsOf")}
        type="date"
        dir="ltr"
        value={on}
        onChange={(e) => setOn(e.target.value)}
      />
      <Button kind="ghost" type="submit" disabled={busy || !valid || !changed}>
        {t("saveCollected")}
      </Button>
      {error && <Notice notice={error} />}
    </form>
  );
}

function CertificatesEdit({
  draw,
  escrow,
  onChanged,
}: {
  draw: DrawView;
  escrow: EscrowView;
  onChanged: Changed;
}) {
  const t = useTranslations("escrow.draw.certificates");
  const locale = useLocale();
  const [ids, setIds] = useState<string[]>(draw.certificate_ids);
  const { change, busy, error } = useDrawChange(draw.id, onChanged);
  const same =
    ids.length === draw.certificate_ids.length &&
    ids.every((x) => draw.certificate_ids.includes(x));
  if (escrow.certificates.length === 0) return <p className="text-muted">{t("none")}</p>;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!same) void change({ certificate_ids: ids });
      }}
      className="space-y-2"
    >
      <fieldset className="space-y-1">
        <legend className="text-sm text-muted">{t("choose")}</legend>
        {escrow.certificates.map((c) => (
          <CertificateCheckbox
            key={c.id}
            label={t("item", {
              pct: pctText(c.certified_pct, locale) ?? c.certified_pct,
              scope: c.wbs_code ?? t("wholeProject"),
              by: c.issued_by,
            })}
            date={c.issued_on}
            checked={ids.includes(c.id)}
            onChange={(on) => setIds((xs) => (on ? [...xs, c.id] : xs.filter((x) => x !== c.id)))}
          />
        ))}
      </fieldset>
      {error && <Notice notice={error} />}
      <Button kind="ghost" type="submit" disabled={busy || same}>
        {t("save")}
      </Button>
    </form>
  );
}

const sameEvidence = (a: EvidenceIn, b: EvidenceIn) =>
  (a.file_id ?? null) === (b.file_id ?? null) &&
  (a.document_id ?? null) === (b.document_id ?? null);

/**
 * The draw's evidence: files uploaded for escrow and the project's contract documents. While a
 * draft, a decider uploads a photo or document, picks documents and saves the list.
 */
function EvidencePanel({
  projectId,
  draw,
  editable,
  onChanged,
}: {
  projectId: string;
  draw: DrawView;
  editable: boolean;
  onChanged: Changed;
}) {
  const t = useTranslations("escrow.draw.evidence");
  const toNotice = useEscrowError();
  const [docs, setDocs] = useState<ContractDocumentView[] | null>(null);
  const [items, setItems] = useState<EvidenceIn[]>(draw.evidence);
  const [names, setNames] = useState<Record<string, string>>({});
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<ErrorNotice | null>(null);
  const { change, busy, error, saved } = useDrawChange(draw.id, onChanged);

  useEffect(() => setItems(draw.evidence), [draw.evidence]);
  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listContracts(projectId)
      .then((contracts) => {
        if (cancelled) return;
        const seen = new Map<string, ContractDocumentView>();
        for (const c of contracts) for (const d of c.documents) seen.set(d.document_id, d);
        setDocs([...seen.values()]);
      })
      .catch(() => !cancelled && setDocs([])); // titles fall back to "document"; uploads still work
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  const title = (e: EvidenceIn) =>
    e.document_id
      ? (docs?.find((d) => d.document_id === e.document_id)?.title ?? t("documents"))
      : names[e.file_id ?? ""]
        ? t("fileNamed", { name: names[e.file_id ?? ""] })
        : t("file");
  const changed =
    items.length !== draw.evidence.length ||
    items.some((e, i) => !sameEvidence(e, draw.evidence[i]));

  async function upload(file: File | undefined) {
    if (!file) return;
    setUploading(true);
    setUploadError(null);
    try {
      const row = await escrowApi.uploadEscrowFile(projectId, "evidence", file);
      setNames((n) => ({ ...n, [row.id]: row.filename }));
      setItems((xs) => [...xs, { file_id: row.id, document_id: null }]);
    } catch (err) {
      setUploadError(toNotice(err));
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="space-y-3">
      {items.length === 0 ? (
        <p className="text-muted">{t("none")}</p>
      ) : (
        <ul className="space-y-1">
          {items.map((e) => (
            <li
              key={`${e.file_id ?? ""}${e.document_id ?? ""}`}
              className="flex flex-wrap items-center gap-2"
            >
              <span dir="auto">{title(e)}</span>
              {e.file_id && (
                <button
                  type="button"
                  className="text-sm text-lapis underline underline-offset-2"
                  onClick={() =>
                    void escrowApi
                      .downloadFile(e.file_id!, names[e.file_id!] ?? "evidence")
                      .catch((err) => setUploadError(toNotice(err)))
                  }
                >
                  {t("download")}
                </button>
              )}
              {editable && (
                <button
                  type="button"
                  className="text-sm text-muted underline underline-offset-2"
                  onClick={() => setItems((xs) => xs.filter((x) => !sameEvidence(x, e)))}
                >
                  {t("remove")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {editable && (
        <form
          onSubmit={(ev) => {
            ev.preventDefault();
            if (changed) void change({ evidence: items });
          }}
          className="space-y-3"
        >
          <label className="flex flex-col gap-1 text-sm text-muted">
            {uploading ? t("uploading") : t("upload")}
            <input
              type="file"
              disabled={uploading}
              onChange={(e) => {
                void upload(e.target.files?.[0]);
                e.target.value = "";
              }}
              className="text-sm text-text"
            />
          </label>
          <fieldset className="space-y-1">
            <legend className="text-sm text-muted">{t("documents")}</legend>
            {docs !== null && docs.length === 0 && (
              <p className="text-sm text-muted">{t("noDocuments")}</p>
            )}
            {docs?.map((d) => {
              const on = items.some((x) => x.document_id === d.document_id);
              return (
                <label key={d.document_id} className="flex min-h-11 items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={on}
                    onChange={(e) => {
                      const pick = e.target.checked;
                      setItems((xs) =>
                        pick
                          ? [...xs, { file_id: null, document_id: d.document_id }]
                          : xs.filter((x) => x.document_id !== d.document_id),
                      );
                    }}
                    className="size-4 accent-lapis"
                  />
                  <span dir="auto">{d.title}</span>
                </label>
              );
            })}
          </fieldset>
          {uploadError && <Notice notice={uploadError} />}
          {error && <Notice notice={error} />}
          {saved && !changed && (
            <p role="status" className="text-sm text-muted">
              {t("saved")}
            </p>
          )}
          <Button kind="ghost" type="submit" disabled={busy || !changed}>
            {busy ? t("saving") : t("save")}
          </Button>
        </form>
      )}
      {!editable && uploadError && <Notice notice={uploadError} />}
    </div>
  );
}

type AiState = "idle" | "writing" | "done" | "none";

/**
 * The progress report text in English and Arabic. While a draft a decider edits it, or asks the
 * AI to write it ("Write with AI"; the job skips when the company has no usable AI and the
 * template text stays). Left empty, the pack prints the template text.
 */
function ReportPanel({
  draw,
  editable,
  onChanged,
}: {
  draw: DrawView;
  editable: boolean;
  onChanged: Changed;
}) {
  const t = useTranslations("escrow.draw.report");
  const toNotice = useEscrowError();
  const [en, setEn] = useState(draw.report_text_en ?? "");
  const [ar, setAr] = useState(draw.report_text_ar ?? "");
  const [ai, setAi] = useState<AiState>("idle");
  const [aiError, setAiError] = useState<ErrorNotice | null>(null);
  const { change, busy, error, saved } = useDrawChange(draw.id, onChanged);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Set when the panel goes away: a read already in flight then neither reports nor goes on.
  const gone = useRef(false);

  useEffect(() => setEn(draw.report_text_en ?? ""), [draw.report_text_en]);
  useEffect(() => setAr(draw.report_text_ar ?? ""), [draw.report_text_ar]);
  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  const enChanged = en !== (draw.report_text_en ?? "");
  const arChanged = ar !== (draw.report_text_ar ?? "");

  async function writeWithAi() {
    setAiError(null);
    const before = [draw.report_text_en, draw.report_text_ar, draw.report_source].join("\u0000");
    try {
      await escrowApi.requestReport(draw.id);
    } catch (err) {
      if (!gone.current) setAiError(toNotice(err));
      return;
    }
    if (gone.current) return;
    setAi("writing");
    let tries = 0;
    const poll = () => {
      timer.current = setTimeout(async () => {
        tries += 1;
        try {
          const d = await escrowApi.getDraw(draw.id);
          if (gone.current) return;
          const now = [d.report_text_en, d.report_text_ar, d.report_source].join("\u0000");
          if (d.report_source === "ai" && now !== before) {
            onChanged(d);
            setAi("done");
            return;
          }
        } catch {
          // a failed read is tried again until the limit
        }
        if (gone.current) return;
        if (tries >= POLL_LIMIT) setAi("none");
        else poll();
      }, POLL_MS);
    };
    poll();
  }

  const source =
    draw.report_source === "ai" || draw.report_source === "template" ? draw.report_source : null;

  if (!editable) {
    return (
      <div className="space-y-3">
        {source && <Pill tone={source === "ai" ? "lapis" : "grey"}>{t(`source.${source}`)}</Pill>}
        {!draw.report_text_en && !draw.report_text_ar ? (
          <p className="text-muted">{t("empty")}</p>
        ) : (
          <>
            {draw.report_text_en && (
              <div>
                <h4 className="text-xs font-medium text-muted">{t("en")}</h4>
                <p dir="ltr" lang="en" className="whitespace-pre-wrap">
                  {draw.report_text_en}
                </p>
              </div>
            )}
            {draw.report_text_ar && (
              <div>
                <h4 className="text-xs font-medium text-muted">{t("ar")}</h4>
                <p dir="rtl" lang="ar" className="whitespace-pre-wrap">
                  {draw.report_text_ar}
                </p>
              </div>
            )}
          </>
        )}
        {draw.status !== "draft" && <p className="text-sm text-muted">{t("locked")}</p>}
      </div>
    );
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (enChanged || arChanged) {
          void change({
            ...(enChanged ? { report_text_en: en } : {}),
            ...(arChanged ? { report_text_ar: ar } : {}),
          });
        }
      }}
      className="space-y-3"
    >
      {source && <Pill tone={source === "ai" ? "lapis" : "grey"}>{t(`source.${source}`)}</Pill>}
      <p className="text-sm text-muted">{t("templateNote")}</p>
      <Field
        as="textarea"
        label={t("en")}
        dir="ltr"
        lang="en"
        rows={6}
        maxLength={8000}
        value={en}
        onChange={(e) => setEn(e.target.value)}
      />
      <Field
        as="textarea"
        label={t("ar")}
        dir="rtl"
        lang="ar"
        rows={6}
        maxLength={8000}
        value={ar}
        onChange={(e) => setAr(e.target.value)}
      />
      {error && <Notice notice={error} />}
      {aiError && <Notice notice={aiError} />}
      {saved && !enChanged && !arChanged && (
        <p role="status" className="text-sm text-muted">
          {t("saved")}
        </p>
      )}
      {ai !== "idle" && (
        <p role="status" className="text-sm text-muted">
          {ai === "writing" ? t("aiWriting") : ai === "done" ? t("aiDone") : t("aiNone")}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button kind="brass" type="submit" disabled={busy || (!enChanged && !arChanged)}>
          {busy ? t("saving") : t("save")}
        </Button>
        <Button kind="ghost" disabled={ai === "writing"} onClick={() => void writeWithAi()}>
          {t("writeAi")}
        </Button>
      </div>
    </form>
  );
}

/**
 * The buttons the flow allows from the draw's status (draft → submitted → approved | rejected;
 * approved → paid, with the amount paid), "Copy to new draft" on a rejected draw, and the pack,
 * which anyone who reads the draw can download.
 */
function StatusActions({
  draw,
  decide,
  onChanged,
  onOpenDraw,
  onDeleted,
}: {
  draw: DrawView;
  decide: boolean;
  onChanged: Changed;
  onOpenDraw?: (drawId: string) => void;
  onDeleted?: () => void;
}) {
  const t = useTranslations("escrow.draw.actions");
  const ts = useTranslations("escrow.draws.statuses");
  const tn = useTranslations("escrow.draws.new");
  const toNotice = useEscrowError();
  const next = DRAW_NEXT[draw.status];
  const [amountPaid, setAmountPaid] = useState("");
  const [note, setNote] = useState("");
  const [copying, setCopying] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [ownError, setOwnError] = useState<ErrorNotice | null>(null);
  const { change, busy, error } = useDrawChange(draw.id, onChanged);
  const decision = next.includes("approved") || next.includes("rejected");
  const paidOk = isDecimal(amountPaid, 4);

  async function move(status: (typeof next)[number]) {
    const ok = await change({
      status,
      ...(status === "paid" ? { amount_paid: amountPaid } : {}),
      ...(decision && note.trim() ? { decision_note: note.trim() } : {}),
    });
    if (ok) setNote("");
  }

  async function copy() {
    setCopying(true);
    setOwnError(null);
    try {
      const fresh = await escrowApi.copyDraw(draw.id);
      onOpenDraw?.(fresh.id);
    } catch (err) {
      setOwnError(toNotice(err));
    } finally {
      setCopying(false);
    }
  }

  async function pack() {
    setDownloading(true);
    setOwnError(null);
    try {
      await escrowApi.downloadPack(draw.id, `escrow-draw-${draw.id.slice(0, 8)}.zip`);
    } catch (err) {
      setOwnError(toNotice(err));
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="space-y-3">
      {!decide && (next.length > 0 || draw.status === "rejected") && (
        <p className="text-sm text-muted">{t("readOnly")}</p>
      )}
      {decide && next.length === 0 && draw.status !== "rejected" && (
        <p className="text-sm text-muted">{t("done", { status: ts(draw.status) })}</p>
      )}
      {decide && next.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-2">
          {decision && (
            <Field
              as="textarea"
              label={t("note")}
              dir="auto"
              rows={2}
              maxLength={4000}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              wrapperClassName="sm:col-span-2"
            />
          )}
          {next.includes("paid") && (
            <Field
              label={t("amountPaid")}
              inputMode="decimal"
              dir="ltr"
              value={amountPaid}
              onChange={(e) => setAmountPaid(e.target.value.trim())}
              error={amountPaid === "" || paidOk ? undefined : tn("amountInvalid")}
            />
          )}
        </div>
      )}
      {(error || ownError) && <Notice notice={(error ?? ownError)!} />}
      <div className="flex flex-wrap gap-2">
        {decide &&
          next.map((status) => (
            <Button
              key={status}
              kind={status === "rejected" ? "ghost" : "brass"}
              disabled={busy || (status === "paid" && !paidOk)}
              onClick={() => void move(status)}
            >
              {t(`to.${status}`)}
            </Button>
          ))}
        {decide && draw.status === "rejected" && (
          <Button kind="brass" disabled={copying} onClick={() => void copy()}>
            {t("copy")}
          </Button>
        )}
        <Button kind="ghost" disabled={downloading} onClick={() => void pack()}>
          {downloading ? t("downloading") : t("pack")}
        </Button>
      </div>
      {decide && draw.status === "draft" && (
        <ConfirmAction
          id={`delete-draw-${draw.id}`}
          label={t("delete")}
          question={t("deleteConfirm")}
          confirmLabel={t("deleteYes")}
          cancelLabel={t("cancel")}
          act={async () => {
            await escrowApi.deleteDraw(draw.id);
            onDeleted?.();
          }}
        />
      )}
    </div>
  );
}
