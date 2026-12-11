"use client";

import { Check, CircleAlert, CircleCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { ApiError } from "@/lib/api";
import {
  BP_CATEGORIES,
  DATE_ORDERS,
  ERP_SYSTEMS,
  erpSettingsComplete,
  isErpProfile,
  isEscrowProfile,
  pmoApi,
  profileNeeds,
  PMO_SOURCE_KINDS,
  type DateOrder,
  type ImportOptions,
  type PmoSettings,
  type ProfileView,
  type SourceKind,
} from "@/lib/pmo-api";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";

import { ProfileBadge } from "./ProfileBadge";
import { usePmoErrorNotice, usePmoText } from "./reasonText";
import { Notice } from "./ui";

const ACCEPT: Record<SourceKind, string> = {
  p6_xer: ".xer",
  p6_xml: ".xml",
  aconex: ".xlsx,.csv",
  unifier: ".xlsx,.csv",
  erp: ".xlsx,.csv",
  escrow: ".xlsx,.csv",
};

function FileInput({
  text,
  accept,
  onChange,
}: {
  text: string;
  accept: string;
  onChange: (f: File | null) => void;
}) {
  return (
    <Field
      type="file"
      label={text}
      accept={accept}
      onChange={(e) => onChange(e.target.files?.[0] ?? null)}
      className="py-2 text-sm"
    />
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
  return (
    <Field
      type={type}
      label={text}
      hint={hint}
      dir="auto"
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

/**
 * One step of the import wizard: its number (a tick once done), a line down to the next step,
 * its title and its fields.
 */
function Step({
  n,
  title,
  done,
  last = false,
  children,
}: {
  n: number;
  title: string;
  done: boolean;
  last?: boolean;
  children: React.ReactNode;
}) {
  const t = useTranslations("pmo.wizard");
  return (
    <li className="flex gap-4" data-testid={`wizard-step-${n}`} data-done={done}>
      <div className="flex flex-col items-center">
        <span
          className={`grid size-8 shrink-0 place-items-center rounded-full font-display text-sm font-semibold tabular-nums transition-colors ${
            done ? "bg-green text-white" : "bg-lapis text-white"
          }`}
        >
          {done ? <Check size={16} aria-hidden="true" /> : n}
          <span className="sr-only">{done ? t("stepDone", { n }) : t("stepTodo", { n })}</span>
        </span>
        {!last && <span aria-hidden="true" className="mt-1 w-px flex-1 bg-line" />}
      </div>
      <div className={`min-w-0 flex-1 space-y-4 ${last ? "" : "pb-6"}`}>
        <h3 className="pt-1 font-semibold text-text">{title}</h3>
        {children}
      </div>
    </li>
  );
}

/** How to get the file out of the chosen system, and whether the project is ready for it. */
function SystemHelp({
  source,
  settings,
  projectId,
}: {
  source: SourceKind;
  settings: PmoSettings | null;
  projectId: string;
}) {
  const t = useTranslations("pmo.wizard");
  const tp = useTranslations("pmo");
  const erp = settings?.erp_system;
  // Show the system's name ("SAP Business One"), not its code ("sap_b1").
  const erpName = (ERP_SYSTEMS as readonly string[]).includes(erp ?? "")
    ? tp(`erpSystems.${erp as (typeof ERP_SYSTEMS)[number]}`)
    : erp;
  const checks: { ok: boolean; text: string }[] = [];
  if (source === "erp") {
    checks.push(
      settings?.currency
        ? { ok: true, text: t("check.currency", { value: settings.currency }) }
        : { ok: false, text: t("check.noCurrency") },
      settings?.erp_system
        ? { ok: true, text: t("check.erp", { value: erpName ?? "" }) }
        : { ok: false, text: t("check.noErp") },
    );
  }
  if (source === "p6_xer" || source === "p6_xml") {
    checks.push(
      settings?.p6_project_code
        ? { ok: true, text: t("check.p6", { value: settings.p6_project_code }) }
        : { ok: true, text: t("check.p6First") },
    );
  }
  const missing = checks.some((c) => !c.ok);
  return (
    <div className="space-y-2 rounded-ctl border border-line bg-surface-2 p-3 text-sm">
      <p className="text-text">
        <span className="font-medium">{t("howTo")}</span> {t(`help.${source}`)}
      </p>
      {checks.length > 0 && (
        <ul className="space-y-1">
          {checks.map((c) => (
            <li key={c.text} className="flex items-center gap-2">
              {c.ok ? (
                <CircleCheck size={16} aria-hidden="true" className="shrink-0 text-on-green" />
              ) : (
                <CircleAlert size={16} aria-hidden="true" className="shrink-0 text-on-red" />
              )}
              <span dir="auto">{c.text}</span>
            </li>
          ))}
        </ul>
      )}
      {missing && (
        <Link
          href={projectHref(projectId, "settings")}
          className="font-medium text-lapis underline"
        >
          {t("openSettings")}
        </Link>
      )}
    </div>
  );
}

type Uploaded =
  { kind: "done"; importId: string } | { kind: "error"; notice: ErrorNotice; earlier?: string };

/**
 * The upload panel as a three-step wizard: choose the system (with how to export from it and
 * whether the project is ready for it), add the file and its details, then import. ERP waits
 * for the project's currency and ERP system and offers only the profiles of that system.
 * Shown only to users who may upload (the page decides). `initialSource` preselects a system.
 */
export function ImportUpload({
  projectId,
  settings,
  profiles,
  onUploaded,
  initialSource = "p6_xer",
  initialProfile,
  kinds = PMO_SOURCE_KINDS,
}: {
  projectId: string;
  settings: PmoSettings | null;
  profiles: ProfileView[];
  onUploaded: (importId: string) => void;
  initialSource?: SourceKind;
  /** The escrow profile to start on (from a link of the escrow screens). */
  initialProfile?: string;
  /** The systems offered (an escrow-only licence: the P6 kinds alone). */
  kinds?: readonly SourceKind[];
}) {
  const t = useTranslations("pmo");
  const tw = useTranslations("pmo.wizard");
  const toNotice = usePmoErrorNotice();
  const say = usePmoText();
  const [source, setSource] = useState<SourceKind>(initialSource);
  const [file, setFile] = useState<File | null>(null);
  const [attachments, setAttachments] = useState<File | null>(null);
  const [baseline, setBaseline] = useState(false);
  const [dataDate, setDataDate] = useState("");
  const [p6Code, setP6Code] = useState("");
  const [bpType, setBpType] = useState("");
  const [bpCategory, setBpCategory] = useState("");
  const [profileKey, setProfileKey] = useState(initialProfile ?? "");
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
  const escrowProfiles = profiles.filter(isEscrowProfile);
  const escrowProfile = escrowProfiles.find((p) => p.key === profileKey);

  const ready =
    !erpBlocked &&
    (source === "aconex" ? !!(file || attachments) : !!file) &&
    (source !== "escrow" || !!escrowProfile) &&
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
    if (source === "escrow") return { profile_key: escrowProfile?.key, date_order };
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
    <Card className="p-4">
      <form
        key={formKey}
        className="space-y-4"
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
              err instanceof ApiError && err.code === "already_imported"
                ? err.existingId
                : undefined;
            setResult({ kind: "error", notice: toNotice(err), earlier });
          } finally {
            setBusy(false);
          }
        }}
      >
        <div>
          <h2 className="font-display text-lg font-semibold">{t("upload.title")}</h2>
          <p className="text-sm text-muted">{tw("intro")}</p>
        </div>
        <ol>
          <Step n={1} title={tw("step1")} done={!erpBlocked}>
            <Field
              as="select"
              label={t("upload.source")}
              value={source}
              onChange={(e) => {
                setSource(e.target.value as SourceKind);
                setFile(null);
                setAttachments(null);
                setResult(null);
                setFormKey((k) => k + 1);
              }}
            >
              {kinds.map((s) => (
                <option key={s} value={s}>
                  {t(`sources.${s}`)}
                </option>
              ))}
            </Field>
            <SystemHelp source={source} settings={settings} projectId={projectId} />
          </Step>

          <Step n={2} title={tw("step2")} done={ready}>
            {isP6 && (
              <>
                <FileInput text={t("upload.p6File")} accept={ACCEPT[source]} onChange={setFile} />
                <label className="flex min-h-11 items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="size-5"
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
                <FileInput
                  text={t("upload.unifierFile")}
                  accept={ACCEPT.unifier}
                  onChange={setFile}
                />
                <TextInput
                  text={t("upload.bpType")}
                  hint={t("upload.bpTypeHint")}
                  value={bpType}
                  onChange={setBpType}
                />
                <Field
                  as="select"
                  label={t("upload.bpCategory")}
                  value={bpCategory}
                  onChange={(e) => setBpCategory(e.target.value)}
                >
                  <option value="">{t("upload.choose")}</option>
                  {BP_CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {t(`bpCategories.${c}`)}
                    </option>
                  ))}
                </Field>
              </>
            )}

            {source === "escrow" && (
              <>
                <p data-testid="escrow-hint" className="text-sm text-muted">
                  {t("escrowHint")}
                </p>
                {profileKey === "escrow_statement" && (
                  <p data-testid="escrow-hint-statement" className="text-sm text-muted">
                    {t("escrowHintStatement")}
                  </p>
                )}
                {escrowProfiles.length === 0 ? (
                  <p className="text-sm text-muted">{t("upload.noProfiles")}</p>
                ) : (
                  <Field
                    as="select"
                    label={t("upload.profile")}
                    value={profileKey}
                    onChange={(e) => setProfileKey(e.target.value)}
                  >
                    <option value="">{t("upload.choose")}</option>
                    {escrowProfiles.map((p) => (
                      <option key={p.key} value={p.key}>
                        {say.profile(p)}
                      </option>
                    ))}
                  </Field>
                )}
                {escrowProfile && (
                  <FileInput
                    text={t("upload.escrowFile")}
                    accept={ACCEPT.escrow}
                    onChange={setFile}
                  />
                )}
              </>
            )}

            {source === "erp" && erpBlocked && (
              <p data-testid="erp-settings-first" className={NOTICE.warn}>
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
                  <Field
                    as="select"
                    label={t("upload.profile")}
                    value={profileKey}
                    onChange={(e) => {
                      setProfileKey(e.target.value);
                      setRecordKind("");
                    }}
                  >
                    <option value="">{t("upload.choose")}</option>
                    {erpProfiles.map((p) => (
                      <option key={p.key} value={p.key}>
                        {say.profile(p)}
                      </option>
                    ))}
                  </Field>
                )}
                <ProfileBadge profile={profile} />
                {needs?.recordKinds && (
                  <Field
                    as="select"
                    label={t("upload.recordKind")}
                    value={recordKind}
                    onChange={(e) => setRecordKind(e.target.value)}
                  >
                    <option value="">{t("upload.choose")}</option>
                    {needs.recordKinds.map((k) => (
                      <option key={k} value={k}>
                        {t(`recordKinds.${k}`)}
                      </option>
                    ))}
                  </Field>
                )}
                {needs?.asOfDate && (
                  <TextInput
                    text={t("upload.asOfDate")}
                    type="date"
                    value={asOf}
                    onChange={setAsOf}
                  />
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
              <Field
                as="select"
                label={t("upload.dateOrder")}
                value={dateOrder}
                onChange={(e) => setDateOrder(e.target.value as DateOrder | "")}
              >
                <option value="">{t("upload.dateOrderUsual")}</option>
                {DATE_ORDERS.map((o) => (
                  <option key={o} value={o}>
                    {t(`upload.dateOrders.${o}`)}
                  </option>
                ))}
              </Field>
            )}
          </Step>

          <Step n={3} title={tw("step3")} done={result?.kind === "done"} last>
            {!erpBlocked && !ready && <p className="text-sm text-muted">{tw("notReady")}</p>}
            {!erpBlocked && (
              <Button kind="brass" type="submit" disabled={!ready || busy}>
                {busy ? t("upload.sending") : t("upload.submit")}
              </Button>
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
            {result?.kind === "done" && <p className="text-sm text-muted">{tw("next")}</p>}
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
          </Step>
        </ol>
      </form>
    </Card>
  );
}
