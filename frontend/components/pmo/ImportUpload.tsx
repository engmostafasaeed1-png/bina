"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError } from "@/lib/api";
import {
  BP_CATEGORIES,
  DATE_ORDERS,
  erpSettingsComplete,
  isErpProfile,
  pmoApi,
  profileNeeds,
  SOURCE_KINDS,
  type DateOrder,
  type ImportOptions,
  type PmoSettings,
  type ProfileView,
  type SourceKind,
} from "@/lib/pmo-api";

import { ProfileBadge } from "./ProfileBadge";
import { usePmoErrorNotice, usePmoText } from "./reasonText";
import { field, Notice, primary } from "./ui";

const ACCEPT: Record<SourceKind, string> = {
  p6_xer: ".xer",
  p6_xml: ".xml",
  aconex: ".xlsx,.csv",
  unifier: ".xlsx,.csv",
  erp: ".xlsx,.csv",
};

const label = "flex flex-col gap-1 text-xs text-muted";

function FileInput({
  text,
  accept,
  onChange,
}: {
  text: string;
  accept: string;
  onChange: (f: File | null) => void;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className={label}>
      {text}
      <input
        id={id}
        type="file"
        accept={accept}
        onChange={(e) => onChange(e.target.files?.[0] ?? null)}
        className="text-sm text-text"
      />
    </label>
  );
}

function TextInput({
  text,
  value,
  onChange,
  type = "text",
  hint,
}: {
  text: string;
  value: string;
  onChange: (v: string) => void;
  type?: "text" | "date";
  hint?: string;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className={label}>
      {text}
      <input
        id={id}
        type={type}
        dir="auto"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={field}
      />
      {hint && <span>{hint}</span>}
    </label>
  );
}

type Uploaded =
  { kind: "done"; importId: string } | { kind: "error"; notice: ErrorNotice; earlier?: string };

/**
 * The upload panel: one source picker, then the files and options that source takes. ERP waits
 * for the project's currency and ERP system and offers only the profiles of that system.
 * Shown only to users who may upload (the page decides).
 */
export function ImportUpload({
  projectId,
  settings,
  profiles,
  onUploaded,
}: {
  projectId: string;
  settings: PmoSettings | null;
  profiles: ProfileView[];
  onUploaded: (importId: string) => void;
}) {
  const t = useTranslations("pmo");
  const toNotice = usePmoErrorNotice();
  const say = usePmoText();
  const sourceId = useId();
  const [source, setSource] = useState<SourceKind>("p6_xer");
  const [file, setFile] = useState<File | null>(null);
  const [attachments, setAttachments] = useState<File | null>(null);
  const [baseline, setBaseline] = useState(false);
  const [dataDate, setDataDate] = useState("");
  const [p6Code, setP6Code] = useState("");
  const [bpType, setBpType] = useState("");
  const [bpCategory, setBpCategory] = useState("");
  const [profileKey, setProfileKey] = useState("");
  const [recordKind, setRecordKind] = useState("");
  const [asOf, setAsOf] = useState("");
  const [periodStart, setPeriodStart] = useState("");
  const [periodEnd, setPeriodEnd] = useState("");
  const [dateOrder, setDateOrder] = useState<DateOrder | "">("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Uploaded | null>(null);
  // A new form per source, so a file picked for one source is never sent as another.
  const [formKey, setFormKey] = useState(0);

  const isP6 = source === "p6_xer" || source === "p6_xml";
  const erpBlocked = source === "erp" && !erpSettingsComplete(settings);
  const erpProfiles = profiles.filter(
    (p) => isErpProfile(p) && (p.system === settings?.erp_system || p.system === "any"),
  );
  const profile = erpProfiles.find((p) => p.key === profileKey);
  const needs = profile ? profileNeeds(profile) : null;

  const ready =
    !erpBlocked &&
    (source === "aconex" ? !!(file || attachments) : !!file) &&
    (source !== "unifier" || bpType.trim() !== "") &&
    (source !== "erp" ||
      (!!profile &&
        (!needs?.recordKinds || recordKind !== "") &&
        (needs?.period !== "required" || (periodStart !== "" && periodEnd !== ""))));

  function options(): ImportOptions {
    if (isP6) {
      return { is_baseline: baseline, data_date: dataDate, p6_project_code: p6Code.trim() };
    }
    const date_order = dateOrder || undefined;
    if (source === "unifier")
      return { bp_type: bpType.trim(), bp_category: bpCategory, date_order };
    if (source === "aconex") return { date_order };
    if (source === "erp" && profile && needs) {
      return {
        date_order,
        profile_key: profile.key,
        record_kind: needs.recordKinds ? recordKind : undefined,
        as_of_date: needs.asOfDate ? asOf : undefined,
        period_start: needs.period ? periodStart : undefined,
        period_end: needs.period ? periodEnd : undefined,
      };
    }
    return {};
  }

  return (
    <form
      key={formKey}
      className="space-y-3 rounded-sm bg-surface p-4"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        setResult(null);
        try {
          const { import_id } = await pmoApi.uploadImport(
            projectId,
            source,
            file,
            source === "aconex" ? attachments : null,
            options(),
          );
          setResult({ kind: "done", importId: import_id });
          onUploaded(import_id);
        } catch (err) {
          const earlier =
            err instanceof ApiError && err.code === "already_imported" ? err.existingId : undefined;
          setResult({ kind: "error", notice: toNotice(err), earlier });
        } finally {
          setBusy(false);
        }
      }}
    >
      <h2 className="font-display text-lg font-medium">{t("upload.title")}</h2>
      <label htmlFor={sourceId} className={label}>
        {t("upload.source")}
        <select
          id={sourceId}
          value={source}
          onChange={(e) => {
            setSource(e.target.value as SourceKind);
            setFile(null);
            setAttachments(null);
            setResult(null);
            setFormKey((k) => k + 1);
          }}
          className={field}
        >
          {SOURCE_KINDS.map((s) => (
            <option key={s} value={s}>
              {t(`sources.${s}`)}
            </option>
          ))}
        </select>
      </label>

      {isP6 && (
        <>
          <FileInput text={t("upload.p6File")} accept={ACCEPT[source]} onChange={setFile} />
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={baseline}
              onChange={(e) => setBaseline(e.target.checked)}
            />
            {t("upload.baseline")}
          </label>
          <TextInput
            text={t("upload.dataDate")}
            type="date"
            value={dataDate}
            onChange={setDataDate}
          />
          <TextInput text={t("upload.p6ProjectCode")} value={p6Code} onChange={setP6Code} />
        </>
      )}

      {source === "aconex" && (
        <>
          <p className="text-sm text-muted">{t("upload.aconexHint")}</p>
          <FileInput text={t("upload.register")} accept={ACCEPT.aconex} onChange={setFile} />
          <FileInput text={t("upload.attachments")} accept=".zip" onChange={setAttachments} />
        </>
      )}

      {source === "unifier" && (
        <>
          <FileInput text={t("upload.unifierFile")} accept={ACCEPT.unifier} onChange={setFile} />
          <TextInput
            text={t("upload.bpType")}
            hint={t("upload.bpTypeHint")}
            value={bpType}
            onChange={setBpType}
          />
          <label className={label}>
            {t("upload.bpCategory")}
            <select
              value={bpCategory}
              onChange={(e) => setBpCategory(e.target.value)}
              className={field}
            >
              <option value="">{t("upload.choose")}</option>
              {BP_CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {t(`bpCategories.${c}`)}
                </option>
              ))}
            </select>
          </label>
        </>
      )}

      {source === "erp" && erpBlocked && (
        <p
          data-testid="erp-settings-first"
          className="rounded-sm border-s-4 border-s-amber p-2 text-sm"
        >
          <Link href={projectHref(projectId, "settings")} className="underline">
            {t("upload.settingsFirst")}
          </Link>
        </p>
      )}

      {source === "erp" && !erpBlocked && (
        <>
          {erpProfiles.length === 0 ? (
            <p className="text-sm text-muted">{t("upload.noProfiles")}</p>
          ) : (
            <label className={label}>
              {t("upload.profile")}
              <select
                value={profileKey}
                onChange={(e) => {
                  setProfileKey(e.target.value);
                  setRecordKind("");
                }}
                className={field}
              >
                <option value="">{t("upload.choose")}</option>
                {erpProfiles.map((p) => (
                  <option key={p.key} value={p.key}>
                    {say.profile(p)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <ProfileBadge profile={profile} />
          {needs?.recordKinds && (
            <label className={label}>
              {t("upload.recordKind")}
              <select
                value={recordKind}
                onChange={(e) => setRecordKind(e.target.value)}
                className={field}
              >
                <option value="">{t("upload.choose")}</option>
                {needs.recordKinds.map((k) => (
                  <option key={k} value={k}>
                    {t(`recordKinds.${k}`)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {needs?.asOfDate && (
            <TextInput text={t("upload.asOfDate")} type="date" value={asOf} onChange={setAsOf} />
          )}
          {needs?.period && (
            <>
              {needs.period === "optional" && (
                <p className="text-sm text-muted">{t("upload.periodOptional")}</p>
              )}
              <TextInput
                text={t("upload.periodStart")}
                type="date"
                value={periodStart}
                onChange={setPeriodStart}
              />
              <TextInput
                text={t("upload.periodEnd")}
                type="date"
                value={periodEnd}
                onChange={setPeriodEnd}
              />
            </>
          )}
          {profile && (
            <FileInput text={t("upload.erpFile")} accept={ACCEPT.erp} onChange={setFile} />
          )}
        </>
      )}

      {!isP6 && !erpBlocked && (source !== "erp" || profile) && (
        <label className={label}>
          {t("upload.dateOrder")}
          <select
            value={dateOrder}
            onChange={(e) => setDateOrder(e.target.value as DateOrder | "")}
            className={field}
          >
            <option value="">{t("upload.dateOrderUsual")}</option>
            {DATE_ORDERS.map((o) => (
              <option key={o} value={o}>
                {t(`upload.dateOrders.${o}`)}
              </option>
            ))}
          </select>
        </label>
      )}

      {!erpBlocked && (
        <button type="submit" className={primary} disabled={!ready || busy}>
          {busy ? t("upload.sending") : t("upload.submit")}
        </button>
      )}
      {result?.kind === "done" && (
        <p role="status" className="text-sm">
          {t("upload.done")}{" "}
          <Link
            href={`${projectHref(projectId, "imports")}/${encodeURIComponent(result.importId)}`}
            className="underline"
          >
            {t("upload.openImport")}
          </Link>
        </p>
      )}
      {result?.kind === "error" && (
        <>
          <Notice notice={result.notice} />
          {result.earlier && (
            <Link
              href={`${projectHref(projectId, "imports")}/${encodeURIComponent(result.earlier)}`}
              className="text-sm underline"
            >
              {t("upload.openEarlier")}
            </Link>
          )}
        </>
      )}
    </form>
  );
}
