"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ChartPanel, MonthColumns, RingChart } from "@/components/ui/Charts";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { projectHref } from "@/lib/nav";
import { formatDualTimestamp } from "@/lib/hijri";
import { noticesApi, useNoticeError, type ProjectView } from "@/lib/notices-api";
import { overviewApi, isUnavailable } from "@/lib/overview-api";
import type { ContractRole } from "@/lib/pmo-api";
import {
  PROJECT_FILTERS,
  filterProjects,
  sideOf,
  searchProjects,
  summariseProjects,
} from "@/lib/summaries/projects";
import { useListFilters } from "@/lib/useListFilters";

type FormProps = { onCreated: (p: ProjectView) => void; onCancel: () => void };

function NewProjectForm({ onCreated, onCancel }: FormProps) {
  const t = useTranslations("projects");
  const tRoles = useTranslations("projectOverview");
  const toNotice = useNoticeError();
  const formId = useId();
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [role, setRole] = useState<ContractRole>("employer");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const ready = name.trim() !== "" && code.trim() !== "";

  return (
    <Card className="p-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!ready) return;
          setBusy(true);
          setError(null);
          try {
            onCreated(
              await noticesApi.createProject({
                name: name.trim(),
                code: code.trim(),
                contract_role: role,
              }),
            );
          } catch (err) {
            setError(toNotice(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field
          id={`${formId}-name`}
          label={t("form.name")}
          dir="auto"
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
          wrapperClassName="min-w-48 flex-1"
        />
        <Field
          id={`${formId}-code`}
          label={t("form.code")}
          dir="auto"
          maxLength={50}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          wrapperClassName="min-w-48 flex-1"
        />
        <Field
          as="select"
          id={`${formId}-role`}
          label={t("form.role")}
          value={role}
          onChange={(e) => setRole(e.target.value as ContractRole)}
          wrapperClassName="min-w-48"
        >
          <option value="employer">{tRoles("roles.employer")}</option>
          <option value="employer_agent">{tRoles("roles.employer_agent")}</option>
          <option value="contractor">{tRoles("roles.contractor")}</option>
        </Field>
        <Button kind="brass" type="submit" disabled={!ready || busy}>
          {busy ? t("form.saving") : t("form.submit")}
        </Button>
        <Button kind="ghost" onClick={onCancel}>
          {t("form.cancel")}
        </Button>
        {error && (
          <div className="w-full">
            <Notice notice={error} />
          </div>
        )}
      </form>
    </Card>
  );
}

export default function ProjectsPage() {
  const t = useTranslations("projects");
  const tPmo = useTranslations("pmo");
  const tRoles = useTranslations("projectOverview");
  const tSummary = useTranslations("summary.projects");
  const tFilters = useTranslations("filters");
  const tCharts = useTranslations("charts.titles");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useNoticeError();
  const { decide } = useCoreAccess();
  const [projects, setProjects] = useState<ProjectView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [creating, setCreating] = useState(false);
  // The late projects arrive on their own request; the list never waits for them.
  // "loading" until known, null when not licensed (or the request failed): then no card.
  const [late, setLate] = useState<ReadonlySet<string> | null | "loading">("loading");
  const { filters, set, clear, active } = useListFilters(PROJECT_FILTERS);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listProjects()
      .then((list) => !cancelled && setProjects(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  useEffect(() => {
    let cancelled = false;
    overviewApi
      .getLateProjects()
      .then((r) => !cancelled && setLate(isUnavailable(r) ? null : new Set(r.project_ids)))
      .catch(() => !cancelled && setLate(null));
    return () => {
      cancelled = true;
    };
  }, []);

  const lateIds = late === "loading" ? null : late;
  const all = projects ?? [];
  const shown = filterProjects(all, filters, lateIds);
  // A card ignores its own filter and follows the others: the role cards ignore the role,
  // "Behind schedule" follows the role and the search.
  const bySearch = summariseProjects(
    filterProjects(all, { q: filters.q, behind: filters.behind }, lateIds),
    lateIds,
  );
  const byRole = searchProjects(all, filters.q).filter(
    (p) => !filters.role || sideOf(p) === filters.role,
  );
  const behind = summariseProjects(byRole, lateIds).behind;
  const cards: SummaryCard[] = [
    { key: "total", label: tSummary("total"), value: bySearch.total, tone: "lapis" },
    {
      key: "contractor",
      label: tSummary("contractor"),
      value: bySearch.contractor,
      tone: "lapis",
      pressed: filters.role === "contractor",
      onToggle: () => set({ role: filters.role === "contractor" ? null : "contractor" }),
    },
    {
      key: "developer",
      label: tSummary("developer"),
      value: bySearch.developer,
      tone: "lapis",
      pressed: filters.role === "developer",
      onToggle: () => set({ role: filters.role === "developer" ? null : "developer" }),
    },
  ];
  if (late === "loading" || behind !== null) {
    cards.push({
      key: "behind",
      label: tSummary("behind"),
      value: behind ?? "…",
      tone: "red",
      pressed: filters.behind === "1",
      onToggle:
        behind === null ? undefined : () => set({ behind: filters.behind === "1" ? null : "1" }),
    });
  }
  // A link with `behind=1` must not show every project while the late ones are unknown: the
  // table, the cards and the charts wait for them.
  const waitingForLate = late === "loading" && filters.behind === "1";

  const columns: Column<ProjectView>[] = [
    {
      key: "name",
      header: t("columns.name"),
      cell: (p) => (
        <span dir="auto" className="font-medium">
          {p.name}
        </span>
      ),
      sortValue: (p) => p.name,
    },
    {
      key: "code",
      header: t("columns.code"),
      cell: (p) => <span dir="auto">{p.code}</span>,
      cellClass: "tabular-nums",
      sortValue: (p) => p.code,
    },
    {
      key: "role",
      header: tPmo("projects.columns.role"),
      cell: (p) => <Pill tone="grey">{tRoles(`roles.${p.contract_role ?? "contractor"}`)}</Pill>,
      sortValue: (p) => tRoles(`roles.${p.contract_role ?? "contractor"}`),
    },
    {
      key: "created",
      header: t("columns.created"),
      cell: (p) => formatDualTimestamp(p.created_at, locale),
      sortValue: (p) => p.created_at,
    },
  ];

  return (
    <section className="space-y-6">
      <PageHeader
        title={t("title")}
        guide={{ screen: "projects" }}
        actions={
          decide && !creating ? (
            <Button kind="brass" onClick={() => setCreating(true)}>
              {t("create")}
            </Button>
          ) : undefined
        }
      />
      {decide && creating && (
        <NewProjectForm
          onCreated={(p) => {
            setProjects((list) => [p, ...(list ?? [])]);
            setCreating(false);
          }}
          onCancel={() => setCreating(false)}
        />
      )}
      {error && <Notice notice={error} />}
      {projects === null && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={5} />
        </Card>
      )}
      {projects !== null && (
        <SummaryStrip cards={cards} loading={waitingForLate} label={t("summaryLabel")} />
      )}
      {projects !== null && projects.length > 0 && !waitingForLate && (
        <ChartPanel screen="projects">
          <RingChart
            title={tCharts("projectsByRole")}
            centre={tSummary("total")}
            items={cards
              .filter((c) => c.key === "contractor" || c.key === "developer")
              .map((c, i) => ({
                key: c.key,
                label: c.label,
                value: typeof c.value === "number" ? c.value : 0,
                tone: i === 0 ? "lapis" : "green",
                pressed: c.pressed,
                onSelect: c.onToggle,
              }))}
          />
          {typeof behind === "number" && (
            <RingChart
              title={tCharts("projectsOnSchedule")}
              items={[
                {
                  key: "behind",
                  label: tSummary("behind"),
                  value: behind,
                  tone: "red",
                  pressed: filters.behind === "1",
                  onSelect: () => set({ behind: filters.behind === "1" ? null : "1" }),
                },
                {
                  key: "rest",
                  label: tCharts("notBehind"),
                  value: Math.max(0, byRole.length - behind),
                  tone: "green",
                },
              ]}
            />
          )}
          <MonthColumns
            title={tCharts("projectsPerMonth")}
            dates={shown.map((p) => p.created_at)}
            months={12}
          />
        </ChartPanel>
      )}
      {projects !== null && projects.length > 0 && (
        <FilterBar
          active={active}
          onClear={clear}
          views={{ screen: "projects", keys: [...Object.keys(PROJECT_FILTERS), "sort"] }}
        >
          <ListSearch
            label={t("filters.search")}
            value={filters.q ?? ""}
            onChange={(q) => set({ q: q || null })}
          />
          <Field
            as="select"
            label={t("filters.role")}
            value={filters.role ?? ""}
            onChange={(e) => set({ role: e.target.value || null })}
          >
            <option value="">{tFilters("any")}</option>
            <option value="contractor">{tRoles("roles.contractor")}</option>
            <option value="developer">{tRoles("roles.employer")}</option>
          </Field>
        </FilterBar>
      )}
      {projects !== null && projects.length === 0 && (
        <EmptyState title={t("empty.title")} body={t("empty.body")} />
      )}
      {projects !== null && projects.length > 0 && waitingForLate && (
        <Card className="p-4">
          <Skeleton lines={5} />
        </Card>
      )}
      {projects !== null && projects.length > 0 && !waitingForLate && (
        <Card>
          <h2 className="font-display px-4 pt-4 text-lg font-semibold">
            {t("count", { count: shown.length })}
          </h2>
          {shown.length === 0 ? (
            <p className="px-4 pb-4 pt-3 text-muted">{t("noMatch")}</p>
          ) : (
            <div className="mt-3">
              <DataTable
                caption={t("tableCaption")}
                columns={columns}
                rows={shown}
                rowKey={(p) => p.id}
                rowHref={(p) => projectHref(p.id, "overview")}
              />
            </div>
          )}
        </Card>
      )}
    </section>
  );
}
