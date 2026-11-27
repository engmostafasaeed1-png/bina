"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { OwnerGate } from "@/components/platform/OwnerGate";
import { usePmoErrorNotice, usePmoText } from "@/components/pmo/reasonText";
import { cell, field, Notice, primary } from "@/components/pmo/ui";
import { platformApi, type CheckProfile, type ImportCheck } from "@/lib/platform-api";

/** Check a mapping profile against a real export: the mapping it proposes and the rows it
 * cannot read. The file is read once by the API and not stored. */
export default function ImportCheckPage() {
  return (
    <OwnerGate>
      <ImportCheckScreen />
    </OwnerGate>
  );
}

function ImportCheckScreen() {
  const t = useTranslations("platform.importCheck");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const tp = useTranslations("pmo");
  const pmo = usePmoText();
  const toNotice = usePmoErrorNotice();
  const [profiles, setProfiles] = useState<CheckProfile[] | null>(null);
  const [profileKey, setProfileKey] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [sheet, setSheet] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ImportCheck | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    platformApi
      .listProfiles()
      .then((list) => !cancelled && setProfiles(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const run = async () => {
    if (!profileKey || !file) return;
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      setResult(await platformApi.checkImport(profileKey, file, sheet));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="max-w-4xl space-y-6">
      <header className="space-y-1">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="text-muted">{t("intro")}</p>
      </header>

      <form
        className="space-y-3 rounded-sm bg-surface p-4"
        onSubmit={(e) => {
          e.preventDefault();
          void run();
        }}
      >
        <label className="block space-y-1 text-sm">
          <span className="block font-medium">{t("profile")}</span>
          <select
            className={`${field} w-full`}
            value={profileKey}
            onChange={(e) => setProfileKey(e.target.value)}
          >
            <option value="">{t("chooseProfile")}</option>
            {(profiles ?? []).map((p) => (
              <option key={p.key} value={p.key}>
                {pmo.profile(p)}
                {p.status === "draft" ? ` (${tp("profileDraft")})` : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="block space-y-1 text-sm">
          <span className="block font-medium">{t("file")}</span>
          <input
            type="file"
            accept=".csv,.txt,.tsv,.xlsx,.xlsm"
            className="block text-sm"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </label>
        <label className="block space-y-1 text-sm">
          <span className="block font-medium">{t("sheet")}</span>
          <input className={field} value={sheet} onChange={(e) => setSheet(e.target.value)} />
        </label>
        <button type="submit" className={primary} disabled={busy || !profileKey || !file}>
          {t("run")}
        </button>
        {busy && <p className="text-sm text-muted">{t("running")}</p>}
      </form>

      {error && <Notice notice={error} />}
      {result && <CheckResult result={result} />}
    </section>
  );
}

function CheckResult({ result }: { result: ImportCheck }) {
  const t = useTranslations("platform.importCheck");
  const pmo = usePmoText();
  if (result.refused && result.header_row === null) {
    return <p role="status">{t("refused", { reason: pmo.code(result.refused) })}</p>;
  }
  const required = new Set(result.required);
  const missing = result.missing_required;
  return (
    <section className="space-y-4" data-testid="import-check-result">
      {result.header_row !== null && <p>{t("headerRow", { row: result.header_row })}</p>}
      {result.warnings.map((w) => (
        <p key={w} className="text-sm">
          {t("warning", { warning: pmo.code(w) })}
        </p>
      ))}
      <div className="overflow-x-auto rounded-sm bg-surface">
        <table className="w-full text-sm">
          <caption className="p-3 text-start font-display text-lg font-medium">
            {t("mapping")}
          </caption>
          <thead className="border-b border-line text-muted">
            <tr>
              <th className={cell}>{t("field")}</th>
              <th className={cell}>{t("column")}</th>
              <th className={cell}>{t("need")}</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(result.mapping).map(([name, column]) => (
              <tr key={name} className="border-b border-line last:border-0">
                <td className={cell}>{pmo.field(name)}</td>
                <td className={cell} dir="auto">
                  {column ?? <span className="text-muted">{t("noColumn")}</span>}
                </td>
                <td className={cell}>{required.has(name) ? t("required") : t("optional")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {missing.length > 0 ? (
        <div className="space-y-1">
          <p>{t("missing", { fields: pmo.list(missing.map((f) => pmo.field(f))) })}</p>
          <p className="text-muted">{t("rowsNotChecked")}</p>
        </div>
      ) : (
        <p>{t("missingNone")}</p>
      )}
      {result.refused && <p role="status">{t("refused", { reason: pmo.code(result.refused) })}</p>}
      {missing.length === 0 && !result.refused && (
        <p className="tabular-nums">
          {t("rows", {
            read: result.rows_read,
            readable: result.rows_read - result.rows_skipped,
            skipped: result.rows_skipped,
          })}
        </p>
      )}
      {result.skips.length > 0 && (
        <div className="overflow-x-auto rounded-sm bg-surface">
          <table className="w-full text-sm">
            <caption className="p-3 text-start font-display text-lg font-medium">
              {t("skips")}
            </caption>
            <thead className="border-b border-line text-muted">
              <tr>
                <th className={cell}>{t("row")}</th>
                <th className={cell}>{t("reason")}</th>
              </tr>
            </thead>
            <tbody>
              {result.skips.map((skip, n) => (
                <tr key={`${skip.row}-${n}`} className="border-b border-line last:border-0">
                  <td className={`${cell} tabular-nums`}>{skip.row ?? "—"}</td>
                  <td className={cell}>
                    {pmo.code(skip.reason)}
                    {skip.detail && (
                      <span dir="auto" className="ms-2 text-muted">
                        ({skip.detail})
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="font-medium">{result.passed ? t("passed") : t("notPassed")}</p>
    </section>
  );
}
