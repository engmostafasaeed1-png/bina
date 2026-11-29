"use client";

import { useLocale, useTranslations } from "next-intl";
import { Suspense, useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { CopyCommand, OwnerGate } from "@/components/platform/OwnerGate";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton, SkeletonCards } from "@/components/ui/Skeleton";
import { BarChart } from "@/components/ui/Charts";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { formatDual } from "@/lib/hijri";
import { COMMANDS, platformApi, wipeCommand, type CompanyRow } from "@/lib/platform-api";
import { todayIso } from "@/lib/pmo-api";
import {
  COMPANY_FILTERS,
  filterCompanies,
  summariseCompanies,
  type CompanyStatus,
} from "@/lib/summaries/companies";
import { useListFilters } from "@/lib/useListFilters";

/** The companies of this installation, read-only, and the commands that change them. */
export default function PlatformCompaniesPage() {
  return (
    <OwnerGate>
      <Suspense fallback={<SkeletonCards />}>
        <CompaniesScreen />
      </Suspense>
    </OwnerGate>
  );
}

const COMMAND_KEYS = ["create", "addUser", "list", "wipe", "cleanup"] as const;

function CompaniesScreen() {
  const t = useTranslations("platform.companies");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const [rows, setRows] = useState<CompanyRow[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const tSummary = useTranslations("summary.companies");
  const tc = useTranslations("charts.titles");
  const { filters, set, clear, active } = useListFilters(COMPANY_FILTERS);

  useEffect(() => {
    let cancelled = false;
    platformApi
      .listCompanies()
      .then((list) => !cancelled && setRows(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const today = todayIso();
  const shown = filterCompanies(rows ?? [], filters, today);
  // The status cards ignore the status filter and follow the search, so each shows the number of
  // rows the table holds once it is chosen; the total and the users describe the rows shown.
  const counts = summariseCompanies(filterCompanies(rows ?? [], filters, today, "status"), today);
  const figures = summariseCompanies(shown, today);
  const statusCard = (status: Exclude<CompanyStatus, "active">, tone: "amber" | "red") =>
    ({
      key: status,
      label: tSummary(status),
      value: counts[status],
      tone,
      pressed: filters.status === status,
      onToggle: () => set({ status: filters.status === status ? null : status }),
    }) satisfies SummaryCard;
  const cards: SummaryCard[] = [
    { key: "total", label: tSummary("total"), value: figures.total, tone: "lapis" },
    statusCard("ending", "amber"),
    statusCard("ended", "red"),
    { key: "users", label: tSummary("users"), value: figures.users, tone: "grey" },
  ];

  const usersUnknown = rows?.some((r) => r.users === null) ?? false;
  const columns: Column<CompanyRow>[] = [
    {
      key: "name",
      header: t("name"),
      cell: (row) => (
        <>
          <span dir="auto">{row.name}</span>
          {row.label && (
            <span className="ms-2">
              <Pill tone="grey">{t(`labels.${row.label}`)}</Pill>
            </span>
          )}
        </>
      ),
      sortValue: (row) => row.name,
    },
    {
      key: "tenantId",
      header: t("tenantId"),
      cell: (row) => (
        <span dir="ltr" className="font-mono text-xs">
          {row.tenant_id}
        </span>
      ),
    },
    {
      key: "users",
      header: t("users"),
      cell: (row) => row.users ?? t("usersUnknown"),
      cellClass: "tabular-nums",
      sortValue: (row) => row.users,
    },
    {
      key: "projects",
      header: t("projects"),
      cell: (row) => row.projects,
      cellClass: "tabular-nums",
      sortValue: (row) => row.projects,
    },
    {
      key: "licence",
      header: t("licence"),
      cell: (row) =>
        row.licence_ends_on
          ? t("licenceTo", { date: formatDual(row.licence_ends_on, locale) })
          : t("noLicence"),
      sortValue: (row) => row.licence_ends_on,
    },
    {
      key: "wipe",
      header: t("wipeThis"),
      // The Platform and demo companies are never wiped with this command.
      cell: (row) => (row.label === "" ? <CopyCommand command={wipeCommand(row.name)} /> : null),
    },
  ];
  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="space-y-6">
      <PageHeader title={t("title")} sub={t("intro")} guide={{ screen: "companies" }} />

      {error && <Notice notice={error} />}
      {rows === null && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {rows?.length === 0 && (
        <Card className="p-4">
          <EmptyState compact title={t("empty")} />
        </Card>
      )}
      {rows && (
        <>
          <SummaryStrip
            cards={cards}
            label={t("summaryLabel")}
            charts={{
              screen: "companies",
              title: tc("companiesByLicence"),
              kind: "bars",
              exclude: ["total", "users"],
              extra: (
                <>
                  <BarChart
                    title={tc("projectsPerCompany")}
                    testId="chart-company-projects"
                    items={[...shown]
                      .sort((a, b) => b.projects - a.projects)
                      .slice(0, 8)
                      .map((r) => ({
                        key: r.tenant_id,
                        label: r.name,
                        value: r.projects,
                        tone: "lapis" as const,
                      }))}
                  />
                  <BarChart
                    title={tc("usersPerCompany")}
                    testId="chart-company-users"
                    items={shown
                      .filter((r) => r.users !== null)
                      .sort((a, b) => (b.users ?? 0) - (a.users ?? 0))
                      .slice(0, 8)
                      .map((r) => ({
                        key: r.tenant_id,
                        label: r.name,
                        value: r.users ?? 0,
                        tone: "green" as const,
                      }))}
                  />
                </>
              ),
            }}
          />
          {rows.length > 0 && (
            <FilterBar
              active={active}
              onClear={clear}
              views={{ screen: "companies", keys: [...Object.keys(COMPANY_FILTERS), "sort"] }}
            >
              <ListSearch
                label={t("find")}
                value={filters.q ?? ""}
                onChange={(q) => set({ q: q || null })}
              />
            </FilterBar>
          )}
        </>
      )}
      {rows && rows.length > 0 && shown.length === 0 && (
        <p className="text-muted">{t("noMatches")}</p>
      )}
      {rows && shown.length > 0 && (
        <Card className="overflow-hidden">
          <DataTable
            caption={t("tableCaption")}
            columns={columns}
            rows={shown}
            rowKey={(row) => row.tenant_id}
          />
        </Card>
      )}
      {usersUnknown && <p className="text-sm text-muted">{t("usersUnknownNote")}</p>}

      <Card className="max-w-4xl space-y-3 p-4">
        <section aria-labelledby="platform-commands" className="space-y-3">
          <h2 id="platform-commands" className="font-display text-lg font-semibold">
            {t("commands.title")}
          </h2>
          <p className="text-sm text-muted">{t("commands.intro")}</p>
          <ul className="space-y-3">
            {COMMAND_KEYS.map((key) => (
              <li key={key} className="space-y-1 text-sm">
                <span className="block">{t(`commands.${key}`)}</span>
                <CopyCommand command={COMMANDS[key]} />
              </li>
            ))}
          </ul>
        </section>
      </Card>
    </section>
  );
}
