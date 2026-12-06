"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscalationAccess } from "@/components/licence/useAccess";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useMonthName } from "@/components/ui/Charts";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { Pill } from "@/components/ui/Pill";
import {
  COUNTRIES,
  escalationApi,
  useEscalationError,
  type CatalogueEntry,
  type Country,
  type SeriesIn,
  type SeriesView,
  type ValueStatus,
  type ValueView,
} from "@/lib/escalation-api";

import { CsvUpload } from "./CsvUpload";
import { seriesName, useSeries } from "./useEscalation";

const VALUE = /^\d+(\.\d{1,6})?$/;
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

/**
 * The tenant's index library: every series with its latest value and status, a way to add one
 * from the catalogue (names and publishers only, no values: always verify the official source) or
 * by hand, and the monthly values of the chosen series, typed in or uploaded as a CSV. A final
 * value replaces a provisional one (the old figure is shown beside it); a final value never goes
 * back to provisional.
 */
export function EscalationIndices() {
  const t = useTranslations("escalation.indices");
  const locale = useLocale();
  const monthName = useMonthName();
  const { decide } = useEscalationAccess();
  const { series, error, reload } = useSeries();
  const [selected, setSelected] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<ErrorNotice | null>(null);
  const toNotice = useEscalationError();

  async function remove(id: string) {
    setDeleteError(null);
    try {
      await escalationApi.deleteSeries(id);
      setAsking(null);
      if (selected === id) setSelected(null);
      reload();
    } catch (err) {
      setAsking(null);
      setDeleteError(toNotice(err));
    }
  }

  const columns: Column<SeriesView>[] = [
    {
      key: "name",
      header: t("col.name"),
      cell: (s) => (
        <button
          type="button"
          className="text-start underline underline-offset-2"
          aria-pressed={selected === s.id}
          onClick={() => setSelected(s.id)}
        >
          <bdi>{seriesName(s, locale)}</bdi>
        </button>
      ),
    },
    { key: "country", header: t("col.country"), cell: (s) => t(`countries.${s.country}`) },
    { key: "unit", header: t("col.unit"), cell: (s) => (s.unit ? <bdi>{s.unit}</bdi> : "—") },
    {
      key: "latest",
      header: t("col.latest"),
      cell: (s) =>
        s.latest_value === null || s.latest_month === null ? (
          <span className="text-muted">{t("noValues")}</span>
        ) : (
          <span>
            <span dir="ltr">{s.latest_value}</span>{" "}
            <span className="text-muted">({monthName(s.latest_month.slice(0, 7))})</span>
          </span>
        ),
      cellClass: "tabular-nums",
    },
    {
      key: "status",
      header: t("col.status"),
      cell: (s) =>
        s.latest_status === null ? (
          <Pill tone="grey">{t("statusNone")}</Pill>
        ) : (
          <Pill tone={s.latest_status === "final" ? "green" : "amber"}>
            {t(`status.${s.latest_status}`)}
          </Pill>
        ),
    },
    {
      key: "actions",
      header: <span className="sr-only">{t("col.actions")}</span>,
      cell: (s) =>
        !decide ? null : asking === s.id ? (
          <span
            role="alertdialog"
            aria-label={t("deleteQuestion")}
            className="flex flex-wrap items-center gap-2 text-sm"
          >
            <span>{t("deleteQuestion")}</span>
            <Button kind="ghost" onClick={() => void remove(s.id)}>
              {t("deleteConfirm")}
            </Button>
            <Button kind="ghost" onClick={() => setAsking(null)}>
              {t("deleteCancel")}
            </Button>
          </span>
        ) : (
          <button
            type="button"
            className="text-sm text-muted underline underline-offset-2"
            aria-label={t("deleteSeries", { name: seriesName(s, locale) })}
            onClick={() => setAsking(s.id)}
          >
            {t("delete")}
          </button>
        ),
    },
  ];

  const current = series?.find((s) => s.id === selected) ?? null;

  return (
    <div className="space-y-6">
      <Card as="section" aria-labelledby="escalation-series" className="overflow-hidden">
        <div className="space-y-1 p-4">
          <h2 id="escalation-series" className="font-display text-lg font-semibold">
            {t("title")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {error && (
          <div className="px-4 pb-3">
            <Notice notice={error} />
          </div>
        )}
        {deleteError && (
          <div className="px-4 pb-3">
            <Notice notice={deleteError} />
          </div>
        )}
        {series === null ? null : series.length === 0 ? (
          <EmptyState compact title={t("empty")} body={decide ? t("emptyBody") : undefined} />
        ) : (
          <DataTable
            caption={t("caption")}
            columns={columns}
            rows={series}
            rowKey={(s) => s.id}
            rowTestId={(s) => `series-${s.catalogue_key ?? s.id}`}
          />
        )}
      </Card>

      {decide && <Catalogue series={series ?? []} onAdded={reload} />}
      {decide && (
        <NewSeries
          onAdded={(s) => {
            reload();
            setSelected(s.id);
          }}
        />
      )}
      {current && <Values key={current.id} series={current} onChanged={reload} />}
    </div>
  );
}

/** The catalogue: names and where each is published. It never has a value: check the source. */
function Catalogue({ series, onAdded }: { series: SeriesView[]; onAdded: () => void }) {
  const t = useTranslations("escalation.indices.catalogue");
  const locale = useLocale();
  const toNotice = useEscalationError();
  const [entries, setEntries] = useState<CatalogueEntry[] | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!open || entries) return;
    let cancelled = false;
    escalationApi
      .getCatalogue()
      .then((list) => !cancelled && setEntries(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [open, entries, toNotice]);

  const have = new Set(series.map((s) => s.catalogue_key).filter(Boolean));

  async function add(e: CatalogueEntry) {
    setBusy(e.key);
    setError(null);
    try {
      await escalationApi.saveSeries({
        name_en: e.name_en,
        name_ar: e.name_ar,
        country: e.country,
        source: e.source,
        unit: e.unit,
        catalogue_key: e.key,
      });
      onAdded();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card as="section" aria-labelledby="escalation-catalogue" className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="escalation-catalogue" className="font-display text-lg font-semibold">
            {t("title")}
          </h2>
          <p className="mt-1 text-sm text-muted">{t("intro")}</p>
        </div>
        <Button kind="ghost" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? t("hide") : t("show")}
        </Button>
      </div>
      {error && <Notice notice={error} />}
      {open && entries && (
        <ul aria-label={t("title")} className="space-y-2">
          {entries.map((e) => (
            <li
              key={e.key}
              data-testid="catalogue-entry"
              className="flex flex-wrap items-center gap-3 rounded-[var(--radius-ctl)] border border-line p-3"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <p className="font-medium">
                  <bdi>{seriesName(e, locale)}</bdi>
                </p>
                <p className="text-sm text-muted">
                  <bdi>{e.source}</bdi>
                </p>
                {e.verify_source && <p className="text-xs text-on-amber">{t("verify")}</p>}
              </div>
              <Button
                kind="ghost"
                disabled={have.has(e.key) || busy === e.key}
                onClick={() => void add(e)}
              >
                {have.has(e.key) ? t("added") : t("add")}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** A series of your own: its names in both languages, where it is published and its unit. */
function NewSeries({ onAdded }: { onAdded: (s: SeriesView) => void }) {
  const t = useTranslations("escalation.indices.newSeries");
  const tc = useTranslations("escalation.indices");
  const toNotice = useEscalationError();
  const [nameEn, setNameEn] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [country, setCountry] = useState<Country>("SA");
  const [source, setSource] = useState("");
  const [unit, setUnit] = useState("");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    if (!nameEn.trim() || !nameAr.trim()) return;
    setBusy(true);
    setError(null);
    const body: SeriesIn = {
      name_en: nameEn.trim(),
      name_ar: nameAr.trim(),
      country,
      source: source.trim(),
      unit: unit.trim(),
      catalogue_key: null,
    };
    try {
      onAdded(await escalationApi.saveSeries(body));
      setNameEn("");
      setNameAr("");
      setSource("");
      setUnit("");
      setTried(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      as="form"
      aria-labelledby="escalation-new-series"
      onSubmit={(e) => void save(e)}
      className="space-y-3 p-4"
    >
      <h2 id="escalation-new-series" className="font-display text-lg font-semibold">
        {t("title")}
      </h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field
          label={t("nameEn")}
          dir="ltr"
          maxLength={200}
          value={nameEn}
          onChange={(e) => setNameEn(e.target.value)}
          error={tried && !nameEn.trim() ? t("required") : undefined}
        />
        <Field
          label={t("nameAr")}
          dir="rtl"
          maxLength={200}
          value={nameAr}
          onChange={(e) => setNameAr(e.target.value)}
          error={tried && !nameAr.trim() ? t("required") : undefined}
        />
        <Field
          as="select"
          label={t("country")}
          value={country}
          onChange={(e) => setCountry(e.target.value as Country)}
        >
          {COUNTRIES.map((c) => (
            <option key={c} value={c}>
              {tc(`countries.${c}`)}
            </option>
          ))}
        </Field>
        <Field
          label={t("unit")}
          maxLength={100}
          dir="auto"
          value={unit}
          onChange={(e) => setUnit(e.target.value)}
        />
        <Field
          label={t("source")}
          maxLength={500}
          dir="auto"
          wrapperClassName="sm:col-span-2"
          value={source}
          onChange={(e) => setSource(e.target.value)}
          hint={t("sourceHint")}
        />
      </div>
      {error && <Notice notice={error} />}
      <Button type="submit" kind="brass" disabled={busy}>
        {t("save")}
      </Button>
    </Card>
  );
}

/** One series' monthly values, with a form to add or change a month and a CSV upload. */
function Values({ series, onChanged }: { series: SeriesView; onChanged: () => void }) {
  const t = useTranslations("escalation.indices.values");
  const tc = useTranslations("escalation.indices");
  const locale = useLocale();
  const monthName = useMonthName();
  const { decide, upload } = useEscalationAccess();
  const toNotice = useEscalationError();
  const [rows, setRows] = useState<ValueView[] | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);
  const [version, setVersion] = useState(0);
  const [month, setMonth] = useState("");
  const [value, setValue] = useState("");
  const [status, setStatus] = useState<ValueStatus>("final");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    escalationApi
      .getValues(series.id)
      .then((list) => {
        if (cancelled) return;
        setRows(list);
        setLoadError(null);
      })
      .catch((err) => !cancelled && setLoadError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [series.id, version, toNotice]);

  const refresh = () => {
    setVersion((v) => v + 1);
    onChanged();
  };

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setSaved(false);
    if (!MONTH.test(month) || !VALUE.test(value) || Number(value) <= 0) return;
    setBusy(true);
    setError(null);
    try {
      await escalationApi.saveValues(series.id, [{ month: `${month}-01`, value, status }]);
      setSaved(true);
      setTried(false);
      setValue("");
      refresh();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  const columns: Column<ValueView>[] = [
    { key: "month", header: t("col.month"), cell: (v) => monthName(v.month.slice(0, 7)) },
    {
      key: "value",
      header: t("col.value"),
      cell: (v) => (
        <span className="space-x-2 rtl:space-x-reverse">
          <span dir="ltr">{v.value}</span>
          {v.provisional_value !== null && (
            <span className="text-xs text-muted">
              {t("replaced", { value: v.provisional_value })}
            </span>
          )}
        </span>
      ),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "status",
      header: t("col.status"),
      cell: (v) => (
        <Pill tone={v.status === "final" ? "green" : "amber"}>{tc(`status.${v.status}`)}</Pill>
      ),
    },
    { key: "note", header: t("col.note"), cell: (v) => (v.note ? <bdi>{v.note}</bdi> : "—") },
  ];

  return (
    <Card as="section" aria-labelledby="escalation-values" className="space-y-4 p-4">
      <div>
        <h2 id="escalation-values" className="font-display text-lg font-semibold">
          {t("title", { name: seriesName(series, locale) })}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("intro")}</p>
      </div>
      {loadError && <Notice notice={loadError} />}
      {rows !== null &&
        (rows.length === 0 ? (
          <EmptyState compact title={t("empty")} />
        ) : (
          <div className="-mx-4 overflow-hidden">
            <DataTable
              caption={t("caption", { name: seriesName(series, locale) })}
              columns={columns}
              rows={rows}
              rowKey={(v) => v.month}
            />
          </div>
        ))}

      {decide && (
        <form onSubmit={(e) => void save(e)} className="space-y-3" aria-label={t("formLabel")}>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field
              label={t("month")}
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              error={tried && !MONTH.test(month) ? t("monthInvalid") : undefined}
            />
            <Field
              label={t("value")}
              inputMode="decimal"
              dir="ltr"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              error={
                tried && (!VALUE.test(value) || Number(value) <= 0) ? t("valueInvalid") : undefined
              }
            />
            <Field
              as="select"
              label={t("statusLabel")}
              value={status}
              onChange={(e) => setStatus(e.target.value as ValueStatus)}
              hint={t("statusHint")}
            >
              <option value="final">{tc("status.final")}</option>
              <option value="provisional">{tc("status.provisional")}</option>
            </Field>
          </div>
          {error && <Notice notice={error} />}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" kind="brass" disabled={busy}>
              {t("save")}
            </Button>
            {saved && (
              <span role="status" className="text-sm text-on-green">
                {t("saved")}
              </span>
            )}
          </div>
        </form>
      )}

      {upload && (
        <CsvUpload
          label={t("csv")}
          hint={t("csvHint")}
          upload={(file) => escalationApi.uploadValuesCsv(series.id, file)}
          onDone={refresh}
        />
      )}
    </Card>
  );
}
