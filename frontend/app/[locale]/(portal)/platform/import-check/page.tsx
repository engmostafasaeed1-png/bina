"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { OwnerGate } from "@/components/platform/OwnerGate";
import { usePmoErrorNotice, usePmoText } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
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
      <PageHeader title={t("title")} sub={t("intro")} guide={{ screen: "importCheck" }} />

      <Card className="p-4">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void run();
          }}
        >
          <Field
            as="select"
            label={t("profile")}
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
          </Field>
          <Field
            type="file"
            label={t("file")}
            accept=".csv,.txt,.tsv,.xlsx,.xlsm"
            className="py-2 text-sm"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <Field label={t("sheet")} value={sheet} onChange={(e) => setSheet(e.target.value)} />
          <Button kind="brass" type="submit" disabled={busy || !profileKey || !file}>
            {t("run")}
          </Button>
          {busy && <p className="text-sm text-muted">{t("running")}</p>}
        </form>
      </Card>

      {error && <Notice notice={error} />}
      {result && <CheckResult result={result} />}
    </section>
  );
}

function CheckResult({ result }: { result: ImportCheck }) {
  const t = useTranslations("platform.importCheck");
  const pmo = usePmoText();
  if (result.refused && result.header_row === null) {
    return (
      <p role="status" className={NOTICE.warn}>
        {t("refused", { reason: pmo.code(result.refused) })}
      </p>
    );
  }
  const required = new Set(result.required);
  const mappingColumns: Column<[string, string | null]>[] = [
    { key: "field", header: t("field"), cell: ([name]) => pmo.field(name) },
    {
      key: "column",
      header: t("column"),
      cell: ([, column]) => (
        <span dir="auto">{column ?? <span className="text-muted">{t("noColumn")}</span>}</span>
      ),
    },
    {
      key: "need",
      header: t("need"),
      cell: ([name]) => (required.has(name) ? t("required") : t("optional")),
    },
  ];
  const skipColumns: Column<ImportCheck["skips"][number] & { n: number }>[] = [
    {
      key: "row",
      header: t("row"),
      cell: (skip) => skip.row ?? "—",
      cellClass: "tabular-nums",
      sortValue: (skip) => skip.row,
    },
    {
      key: "reason",
      header: t("reason"),
      cell: (skip) => (
        <>
          {pmo.code(skip.reason)}
          {skip.detail && (
            <span dir="auto" className="ms-2 text-muted">
              ({skip.detail})
            </span>
          )}
        </>
      ),
      sortValue: (skip) => pmo.code(skip.reason),
    },
  ];
  const missing = result.missing_required;
  return (
    <section className="space-y-4" data-testid="import-check-result">
      {result.header_row !== null && <p>{t("headerRow", { row: result.header_row })}</p>}
      {result.warnings.map((w) => (
        <p key={w} className="text-sm">
          {t("warning", { warning: pmo.code(w) })}
        </p>
      ))}
      <Card className="overflow-hidden">
        <h2 className="font-display p-4 pb-3 text-lg font-semibold">{t("mapping")}</h2>
        <DataTable
          caption={t("mapping")}
          columns={mappingColumns}
          rows={Object.entries(result.mapping)}
          rowKey={([name]) => name}
        />
      </Card>
      {missing.length > 0 ? (
        <div className="space-y-1">
          <p>{t("missing", { fields: pmo.list(missing.map((f) => pmo.field(f))) })}</p>
          <p className="text-muted">{t("rowsNotChecked")}</p>
        </div>
      ) : (
        <p>{t("missingNone")}</p>
      )}
      {result.refused && (
        <p role="status" className={NOTICE.warn}>
          {t("refused", { reason: pmo.code(result.refused) })}
        </p>
      )}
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
        <Card className="overflow-hidden">
          <h2 className="font-display p-4 pb-3 text-lg font-semibold">{t("skips")}</h2>
          <DataTable
            caption={t("skips")}
            columns={skipColumns}
            rows={result.skips.map((skip, n) => ({ ...skip, n }))}
            rowKey={(skip) => `${skip.row}-${skip.n}`}
          />
        </Card>
      )}
      <p className="font-medium">{result.passed ? t("passed") : t("notPassed")}</p>
    </section>
  );
}
