"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import { VerifiedQuotesLabel } from "@/components/documents/VerifiedQuotesLabel";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Card } from "@/components/ui/Card";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { isLicenceCode } from "@/lib/entitlements";
import {
  DRAFT_FAILURE_CODES,
  DRAFTABLE,
  isTheirs,
  noticesApi,
  useDraftError,
  type ClockDetail,
  type DraftLanguage,
  type DraftView,
} from "@/lib/notices-api";

import { useZonedTimestamp } from "./ClockTabs";
import { Alert, field, fieldTextarea, primary, secondary } from "./EventReview";

/** Poll the drafts every 3 s while one is being drafted, for at most 15 minutes. */
const POLL_MS = 3000;
const POLL_LIMIT_MS = 15 * 60 * 1000;
const KNOWN_FAILURES: readonly string[] = DRAFT_FAILURE_CODES;
const LANGUAGES: readonly DraftLanguage[] = ["ar", "en"];

type Props = {
  clock: ClockDetail;
  /** The contract's governing language, the default letter language; null while loading. */
  governingLanguage: DraftLanguage | null;
  /** Drafting is for contracts managers (a UI hint: the API checks the role again). */
  canDecide: boolean;
};

/**
 * The Letter draft tab: draft the notice letter in the contract's language or the other one,
 * edit a ready draft into a new version, and download it as a Word file. Bina never sends it.
 */
export function DraftEditor({ clock, governingLanguage, canDecide }: Props) {
  const t = useTranslations("draft");
  // The API refuses drafts on a watching clock (not_our_notice): there is no letter of ours.
  if (isTheirs(clock)) return <p className="text-sm text-muted">{t("watching")}</p>;
  if (!canDecide) return <p className="text-sm text-muted">{t("readOnly")}</p>;
  if (clock.status === "withdrawn") return <p className="text-sm text-muted">{t("withdrawn")}</p>;
  if (!DRAFTABLE.includes(clock.status)) {
    return <p className="text-sm text-muted">{t("unavailable")}</p>;
  }
  return <Drafts clock={clock} governingLanguage={governingLanguage} />;
}

function Drafts({ clock, governingLanguage }: Omit<Props, "canDecide">) {
  const t = useTranslations("draft");
  const toNotice = useDraftError();
  const formId = useId();
  const [drafts, setDrafts] = useState<DraftView[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [language, setLanguage] = useState<DraftLanguage | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [busy, setBusy] = useState(false);
  // Bumped after every load, so the next poll is scheduled even when nothing changed.
  const [loads, setLoads] = useState(0);
  const [gaveUp, setGaveUp] = useState(false);
  const pollingSince = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      setDrafts(await noticesApi.listDrafts(clock.id));
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setLoads((n) => n + 1);
    }
  }, [clock.id, toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  const generating = !!drafts?.some((d) => d.status === "generating");
  useEffect(() => {
    if (!generating) {
      pollingSince.current = null; // ready or failed: stop, and start afresh next time
      return;
    }
    if (gaveUp) return;
    pollingSince.current ??= Date.now();
    const since = pollingSince.current;
    const timer = setTimeout(() => {
      if (Date.now() - since >= POLL_LIMIT_MS) setGaveUp(true);
      else void load();
    }, POLL_MS);
    return () => clearTimeout(timer); // also on unmount
  }, [generating, gaveUp, loads, load]);

  function checkAgain() {
    pollingSince.current = Date.now();
    setGaveUp(false);
    void load();
  }

  function added(draft: DraftView) {
    setDrafts((list) => [draft, ...(list ?? []).filter((d) => d.id !== draft.id)]);
    setSelected(draft.id);
  }

  const chosenLanguage = language ?? governingLanguage;
  async function generate() {
    if (!chosenLanguage) return;
    setBusy(true);
    setError(null);
    try {
      added(await noticesApi.requestDraft(clock.id, chosenLanguage));
      pollingSince.current = Date.now();
      setGaveUp(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  const current = drafts?.find((d) => d.id === selected) ?? drafts?.[0] ?? null;
  const languageName = (l: DraftLanguage) => t(`languages.${l}`);

  return (
    <div className="space-y-4" data-testid="draft-editor">
      <p className="text-sm text-muted">{t("neverSends")}</p>
      <div className="flex flex-wrap items-end gap-2">
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-language`} className="text-xs text-muted">
            {t("language")}
          </label>
          <select
            id={`${formId}-language`}
            value={chosenLanguage ?? ""}
            disabled={!chosenLanguage}
            onChange={(e) => setLanguage(e.target.value as DraftLanguage)}
            className={field}
          >
            {LANGUAGES.map((l) => (
              <option key={l} value={l}>
                {l === governingLanguage
                  ? t("contractLanguage", { language: languageName(l) })
                  : languageName(l)}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          className={primary}
          disabled={!chosenLanguage || busy || drafts === null}
          onClick={generate}
        >
          {t("generate")}
        </button>
      </div>
      {error && <Alert notice={error} />}
      {drafts === null && !error && <p className="text-sm text-muted">{t("loading")}</p>}
      {drafts?.length === 0 && <p className="text-sm text-muted">{t("empty")}</p>}
      {drafts && drafts.length > 0 && (
        <div className="grid gap-4 md:grid-cols-[14rem_1fr]">
          <VersionList
            drafts={drafts}
            current={current}
            timeZone={clock.timezone}
            onSelect={setSelected}
          />
          {current && (
            <DraftPanel
              key={current.id}
              draft={current}
              clock={clock}
              gaveUp={gaveUp}
              onCheckAgain={checkAgain}
              onSaved={added}
            />
          )}
        </div>
      )}
    </div>
  );
}

function VersionList({
  drafts,
  current,
  timeZone,
  onSelect,
}: {
  drafts: DraftView[];
  current: DraftView | null;
  timeZone: string;
  onSelect: (id: string) => void;
}) {
  const t = useTranslations("draft");
  const when = useZonedTimestamp(timeZone);
  return (
    <nav aria-label={t("versions")}>
      <h3 className="mb-2 text-sm font-medium">{t("versions")}</h3>
      <ul className="space-y-1" data-testid="draft-versions">
        {drafts.map((d) => (
          <li key={d.id}>
            <button
              type="button"
              aria-current={d.id === current?.id ? "true" : undefined}
              onClick={() => onSelect(d.id)}
              className="min-h-11 w-full rounded-[var(--radius-ctl)] border border-line px-3 py-1 text-start text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-lapis aria-[current]:border-ink aria-[current]:bg-page"
            >
              <span className="block font-medium">
                {t("version", { version: d.version, language: t(`languages.${d.language}`) })}
              </span>
              <span className="block text-xs text-muted">
                {t(`statuses.${d.status}`)} · {d.model === null ? t("byPerson") : t("byAi")}
              </span>
              <span className="block text-xs text-muted tabular-nums">{when(d.created_at)}</span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

type PanelProps = {
  draft: DraftView;
  clock: ClockDetail;
  gaveUp: boolean;
  onCheckAgain: () => void;
  onSaved: (draft: DraftView) => void;
};

function DraftPanel({ draft, clock, gaveUp, onCheckAgain, onSaved }: PanelProps) {
  const t = useTranslations("draft");
  const tCodes = useTranslations("documents.errors.codes");
  const toNotice = useDraftError();
  const [editing, setEditing] = useState(false);
  const [downloadError, setDownloadError] = useState<ErrorNotice | null>(null);

  if (draft.status === "generating") {
    return gaveUp ? (
      <p role="status" className={`flex flex-wrap items-center gap-3 ${NOTICE.info}`}>
        <span>{t("stillGenerating")}</span>
        <button type="button" className={secondary} onClick={onCheckAgain}>
          {t("checkAgain")}
        </button>
      </p>
    ) : (
      <p role="status" className={NOTICE.info}>
        {t("generating")}
      </p>
    );
  }
  if (draft.status === "failed") {
    const code = draft.error_code;
    return (
      <Alert
        notice={{
          text: isLicenceCode(code)
            ? tCodes(code as string)
            : code && KNOWN_FAILURES.includes(code)
              ? t(`failed.${code}`)
              : t("failed.generic"),
          signInAgain: false,
        }}
      />
    );
  }
  if (editing) {
    return (
      <DraftEditForm
        draft={draft}
        onCancel={() => setEditing(false)}
        onSaved={(saved) => {
          setEditing(false);
          onSaved(saved);
        }}
      />
    );
  }

  const sent = draft.sent || clock.status === "sent";
  return (
    <Card as="article" className="space-y-3 p-4" dir="auto">
      <p className="flex flex-wrap items-center gap-2">
        {sent ? (
          <Pill tone="green">{t("markedSent")}</Pill>
        ) : (
          <Pill tone="red" data-testid="draft-not-sent">
            {t("notSent")}
          </Pill>
        )}
        {draft.status === "ready" && (
          <VerifiedQuotesLabel verification={draft.ai_verification} provider={draft.ai_provider} />
        )}
      </p>
      <dl className="space-y-2 text-sm">
        {draft.reference && <Field label={t("reference")} value={draft.reference} />}
        <Field label={t("addressee")} value={draft.addressee ?? ""} />
        <Field label={t("subject")} value={draft.subject ?? ""} />
        <div>
          <dt className="text-xs text-muted">{t("body")}</dt>
          <dd data-testid="draft-body" className="whitespace-pre-line" dir="auto">
            {draft.body}
          </dd>
        </div>
      </dl>
      <p className="text-xs text-muted">
        {t("clause", { clause: draft.clause_ref, title: draft.clause_title })}
      </p>
      {draft.citations.length > 0 && <CitationList citations={draft.citations} openAtPage />}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={secondary} onClick={() => setEditing(true)}>
          {t("edit")}
        </button>
        <a
          href={`/api${noticesApi.draftDocxPath(draft.id)}`}
          onClick={(e) => {
            e.preventDefault(); // the API needs the session token, so fetch it with one
            setDownloadError(null);
            noticesApi
              .downloadDraft(draft)
              .catch((err: unknown) => setDownloadError(toNotice(err)));
          }}
          className={secondary}
        >
          {t("download")}
        </a>
      </div>
      {downloadError && <Alert notice={downloadError} />}
    </Card>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd dir="auto">{value}</dd>
    </div>
  );
}

/** Edits are plain text; saving creates the next version and keeps this one. */
function DraftEditForm({
  draft,
  onCancel,
  onSaved,
}: {
  draft: DraftView;
  onCancel: () => void;
  onSaved: (draft: DraftView) => void;
}) {
  const t = useTranslations("draft");
  const toNotice = useDraftError();
  const formId = useId();
  const [addressee, setAddressee] = useState(draft.addressee ?? "");
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const ready = !!addressee.trim() && !!subject.trim() && !!body.trim() && !busy;
  const dir = draft.language === "ar" ? "rtl" : "ltr";

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        setError(null);
        noticesApi
          .editDraft(draft.id, { addressee, subject, body })
          .then(onSaved)
          .catch((err: unknown) => setError(toNotice(err)))
          .finally(() => setBusy(false));
      }}
    >
      {(
        [
          ["addressee", addressee, setAddressee, 3, 1000],
          ["subject", subject, setSubject, 1, 300],
          ["body", body, setBody, 14, 20000],
        ] as const
      ).map(([name, value, set, rows, max]) => (
        <div key={name} className="flex flex-col gap-1">
          <label htmlFor={`${formId}-${name}`} className="text-xs text-muted">
            {t(name)}
          </label>
          <textarea
            id={`${formId}-${name}`}
            dir={dir}
            required
            rows={rows}
            maxLength={max}
            value={value}
            onChange={(e) => set(e.target.value)}
            aria-invalid={!value.trim()}
            className={fieldTextarea}
          />
        </div>
      ))}
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy ? t("saving") : t("save")}
        </button>
        <button type="button" className={secondary} onClick={onCancel}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}
