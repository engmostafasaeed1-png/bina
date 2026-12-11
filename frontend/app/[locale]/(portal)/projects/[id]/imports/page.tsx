"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use, useCallback, useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { usePmoAccess } from "@/components/licence/useAccess";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { ImportHistory } from "@/components/pmo/ImportHistory";
import { ImportUpload } from "@/components/pmo/ImportUpload";
import { LinksPanel } from "@/components/pmo/LinksPanel";
import { SyncStatus } from "@/components/pmo/SyncStatus";
import { usePmoErrorNotice, usePmoText } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { DateRange } from "@/components/ui/DateRange";
import { FIELD_CLASS } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  BarChart,
  ChartPanel,
  MonthColumns,
  RingChart,
  countBy,
  monthBuckets,
  useMonthName,
} from "@/components/ui/Charts";
import { StackedBars } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { isReadable } from "@/lib/entitlements";
import { projectHref } from "@/lib/nav";
import { useOwnerNames } from "@/lib/notices-api";
import {
  IMPORT_RUNNING,
  importKinds,
  pmoApi,
  SOURCE_KINDS,
  type ImportFilters,
  type ImportsSummary,
  type ImportSummary,
  type PmoSettings,
  type ProfileView,
  type SourceKind,
} from "@/lib/pmo-api";
import type { Tone } from "@/lib/status";
import { IMPORT_FILTERS } from "@/lib/summaries/imports";
import { useListFilters } from "@/lib/useListFilters";

/**
 * Imports | Links, chosen by `?tab=imports|links` (imports by default). Imports: upload a file
 * (users who may upload) and the project's import history (everyone). Links: the links between
 * what the imports hold.
 *
 * An off-plan escrow licence without PMO reaches this page from the escrow setup to import a P6
 * schedule: it gets the upload with the P6 kinds only and the import history, and none of the
 * PMO parts (the Links tab, the sync cards, the settings, the profiles), which the API refuses it.
 */
export default function PmoImportsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  return (
    <Suspense fallback={null}>
      <ImportsAndLinks projectId={projectId} />
    </Suspense>
  );
}

function ImportsAndLinks({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo");
  const pmo = isReadable(useEntitlements().data, "pmo");
  const tabs = [
    { key: "imports", label: t("tabs.imports") },
    ...(pmo ? ([{ key: "links", label: t("tabs.links") }] as const) : []),
  ] as const;
  const current = pickTab(tabs, useSearchParams()?.get("tab"));
  return (
    <div className="space-y-6">
      <ToolHeader tool="imports" />
      <LinkTabs
        label={t("importsTabs.label")}
        basePath={projectHref(projectId, "imports")}
        tabs={tabs}
        current={current}
      />
      {current === "links" ? (
        <LinksPanel projectId={projectId} />
      ) : (
        <Imports projectId={projectId} pmo={pmo} />
      )}
    </div>
  );
}

/**
 * "24 Nov 2026" / "24 نوفمبر 2026": the import's day, Latin digits, in the reader's language.
 * `day` is the company's day (`YYYY-MM-DD`, as the history's dates are); an older answer without
 * it falls back to the time's day in the browser.
 */
function importDay(day: string | null | undefined, at: string, locale: "en" | "ar"): string {
  const d = day ? new Date(`${day}T00:00:00Z`) : new Date(at);
  if (Number.isNaN(d.getTime())) return day ?? at;
  return new Intl.DateTimeFormat(`${locale === "ar" ? "ar" : "en-GB"}-u-nu-latn`, {
    day: "numeric",
    month: "short",
    year: "numeric",
    ...(day ? { timeZone: "UTC" } : {}),
  }).format(d);
}

function lastTone(last: ImportSummary | null): Tone {
  if (!last) return "grey";
  if (last.status === "failed") return "red";
  if (last.status === "done") return "green";
  return IMPORT_RUNNING.includes(last.status) || last.status === "needs_mapping" ? "amber" : "grey";
}

/**
 * Upload a file (users who may upload), the cards, and the project's import history (everyone).
 * The history's status and dates live in the address (`?status=`, `?from=`, `?to=`; the Links
 * tab does not read them and its tab link drops them). The Failed card ignores the status
 * filter and follows the dates, so a click shows exactly the rows it counts.
 */
function Imports({ projectId, pmo }: { projectId: string; pmo: boolean }) {
  const t = useTranslations("pmo.history");
  const tSummary = useTranslations("summary.imports");
  const tc = useTranslations("charts.titles");
  const monthName = useMonthName();
  const tFilters = useTranslations("filters");
  const say = usePmoText();
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = usePmoErrorNotice();
  const { upload, p6Upload, escrowUpload } = usePmoAccess();
  const search = useSearchParams();
  // A link from the escrow screens: `?source=escrow&profile=escrow_units`
  const linked = search?.get("source");
  const startSource = SOURCE_KINDS.find((k) => k === linked);
  const startProfile = search?.get("profile") ?? undefined;
  const names = useOwnerNames();
  const [imports, setImports] = useState<ImportSummary[] | null>(null);
  const [settings, setSettings] = useState<PmoSettings | null>(null);
  const [profiles, setProfiles] = useState<ProfileView[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [summary, setSummary] = useState<ImportsSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  // A system picked on its "Last sync" card: the wizard starts again on it.
  const [requested, setRequested] = useState<{ kind: SourceKind; n: number } | null>(null);
  const { filters, set, clear, active } = useListFilters(IMPORT_FILTERS);
  const filterText = JSON.stringify(filters);
  const listFilters = useMemo(() => JSON.parse(filterText) as ImportFilters, [filterText]);
  const range = useMemo(
    () => ({ from: listFilters.from, to: listFilters.to }),
    [listFilters.from, listFilters.to],
  );

  const loadImports = useCallback(
    (isCancelled: () => boolean = () => false) =>
      pmoApi
        .listImports(projectId, listFilters)
        .then((list) => {
          if (isCancelled()) return;
          setImports(list);
          setError(null);
        })
        .catch((err) => !isCancelled() && setError(toNotice(err))),
    [projectId, listFilters, toNotice],
  );

  const loadSummary = useCallback(
    (isCancelled: () => boolean = () => false) =>
      pmoApi
        .getImportsSummary(projectId, range)
        .then((s) => {
          if (isCancelled()) return;
          setSummary(s);
          setSummaryFailed(false);
        })
        .catch(() => !isCancelled() && setSummaryFailed(true)),
    [projectId, range],
  );

  // The cards run beside the list and follow only the dates (PMO only).
  useEffect(() => {
    if (!pmo) return;
    let cancelled = false;
    void loadSummary(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [loadSummary, pmo]);

  useEffect(() => {
    let cancelled = false;
    void loadImports(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [loadImports]);

  useEffect(() => {
    if (!pmo) return;
    let cancelled = false;
    pmoApi
      .getPmoSettings(projectId)
      .then((s) => !cancelled && setSettings(s))
      .catch(() => {}); // the upload panel then asks for the settings first
    return () => {
      cancelled = true;
    };
  }, [projectId, pmo]);

  // The profiles: all of them with PMO, the escrow ones (which the API gives an escrow-only
  // licence too) when only the escrow files need them.
  useEffect(() => {
    if (!pmo && !escrowUpload) return;
    let cancelled = false;
    pmoApi
      .listProfiles()
      .then((list) => !cancelled && setProfiles(list))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [pmo, escrowUpload]);

  const kinds = importKinds({ pmo: upload, escrow: escrowUpload });
  const failedOn = filters.status === "failed";
  const sources = [...new Set((imports ?? []).map((i) => i.source_kind))];
  const cards: SummaryCard[] = [
    {
      key: "last",
      label: tSummary("last"),
      value: summary?.last ? say.status(summary.last.status) : tSummary("none"),
      hint: summary?.last
        ? `${say.source(summary.last.source_kind)} · ${importDay(summary.last_day, summary.last.created_at, locale)}`
        : undefined,
      tone: lastTone(summary?.last ?? null),
    },
    {
      key: "failed",
      label: tSummary("failed"),
      value: summary?.failed ?? 0,
      tone: "red",
      pressed: failedOn,
      onToggle: () => set({ status: failedOn ? null : "failed" }),
    },
    {
      key: "linksToReview",
      label: tSummary("linksToReview"),
      value: summary?.links_proposed ?? 0,
      tone: "amber",
      href: `${projectHref(projectId, "imports")}?tab=links&status=proposed`,
    },
  ];

  return (
    <div className="space-y-6">
      {pmo && !summaryFailed && (
        <SyncStatus
          projectId={projectId}
          summary={summary}
          names={names}
          onImport={
            upload
              ? (kind) => {
                  setRequested((r) => ({ kind, n: (r?.n ?? 0) + 1 }));
                  requestAnimationFrame(() =>
                    document
                      .getElementById("import-wizard")
                      ?.scrollIntoView?.({ behavior: "smooth", block: "start" }),
                  );
                }
              : undefined
          }
        />
      )}
      {(p6Upload || escrowUpload) && (
        <div id="import-wizard" className="scroll-mt-4">
          <ImportUpload
            key={requested?.n ?? 0}
            initialSource={
              requested?.kind ??
              (startSource && kinds.includes(startSource) ? startSource : undefined)
            }
            initialProfile={requested ? undefined : startProfile}
            kinds={kinds}
            projectId={projectId}
            settings={settings}
            profiles={profiles}
            onUploaded={() => {
              void loadImports();
              void loadSummary();
            }}
          />
        </div>
      )}
      {pmo && !summaryFailed && (
        <SummaryStrip cards={cards} loading={summary === null} label={t("summaryLabel")} />
      )}
      {imports && imports.length > 0 && (
        <ChartPanel screen="imports">
          <RingChart
            title={tc("importsByStatus")}
            testId="chart-import-status"
            items={[...countBy(imports, (i) => i.status)].map(([status, value]) => ({
              key: status,
              label: say.status(status as (typeof imports)[number]["status"]),
              value,
              tone:
                status === "failed"
                  ? ("red" as const)
                  : status === "done"
                    ? ("green" as const)
                    : ("amber" as const),
              ...(status === "failed"
                ? { pressed: failedOn, onSelect: () => set({ status: failedOn ? null : "failed" }) }
                : {}),
            }))}
          />
          <MonthColumns title={tc("importsPerMonth")} dates={imports.map((i) => i.created_at)} />
          <StackedBars
            title={tc("importsMonthBySource")}
            testId="chart-imports-sources"
            series={sources.map((kind, i) => ({
              key: kind,
              label: say.source(kind),
              tone: (["lapis", "green", "amber", "grey"] as const)[i % 4],
            }))}
            rows={monthBuckets([], 6).map((m) => ({
              key: m.key,
              label: monthName(m.key),
              values: sources.map(
                (kind) =>
                  imports.filter(
                    (i) => i.source_kind === kind && i.created_at.slice(0, 7) === m.key,
                  ).length,
              ),
            }))}
          />
          <BarChart
            title={tc("importMinutes")}
            testId="chart-import-minutes"
            additive={false}
            items={imports
              .filter((i) => i.finished_at)
              .slice(0, 8)
              .map((i) => {
                const seconds = Math.max(
                  0,
                  (Date.parse(i.finished_at as string) - Date.parse(i.created_at)) / 1000,
                );
                return {
                  key: i.id,
                  label: `${say.source(i.source_kind)} · ${importDay(null, i.created_at, locale)}`,
                  value: seconds,
                  text:
                    seconds < 120
                      ? tc("seconds", { n: Math.round(seconds) })
                      : tc("minutes", { n: Math.round(seconds / 60) }),
                  tone: i.status === "failed" ? ("red" as const) : ("lapis" as const),
                };
              })}
          />
        </ChartPanel>
      )}
      <Card className="overflow-hidden">
        <div className="space-y-3 p-4">
          <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
          <FilterBar
            active={active}
            onClear={clear}
            views={{ screen: "imports", keys: [...Object.keys(IMPORT_FILTERS), "sort"] }}
          >
            <label className="flex flex-col gap-1 text-sm text-muted">
              {t("filters.status")}
              <select
                className={FIELD_CLASS}
                value={filters.status ?? ""}
                onChange={(e) => set({ status: e.target.value || null })}
              >
                <option value="">{tFilters("any")}</option>
                {IMPORT_FILTERS.status.values.map((v) => (
                  <option key={v} value={v}>
                    {say.status(v)}
                  </option>
                ))}
              </select>
            </label>
            <DateRange
              label={t("filters.created")}
              from={filters.from}
              to={filters.to}
              onChange={(r) => set(r)}
            />
          </FilterBar>
          {error && <Notice notice={error} />}
          {imports === null && !error && (
            <>
              <p role="status" className="sr-only">
                {t("loading")}
              </p>
              <Skeleton lines={4} />
            </>
          )}
        </div>
        {imports && (
          <ImportHistory projectId={projectId} imports={imports} names={names} filtered={active} />
        )}
      </Card>
    </div>
  );
}
