"use client";

import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import type { ImportSummary } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { usePmoText } from "./reasonText";

/** The project's imports, newest first: source, files, status in words, counts, who and when. */
export function ImportHistory({
  projectId,
  imports,
  names,
  filtered = false,
}: {
  projectId: string;
  imports: ImportSummary[];
  /** User names by id; an unknown id is shown as it is. */
  names: Record<string, string>;
  /** A filter is set: an empty list then says nothing matches, not that there are no imports. */
  filtered?: boolean;
}) {
  const t = useTranslations("pmo.history");
  const say = usePmoText();
  if (imports.length === 0)
    return <EmptyState compact title={t(filtered ? "emptyFiltered" : "empty")} />;
  const columns: Column<ImportSummary>[] = [
    {
      key: "source",
      header: t("columns.source"),
      cell: (i) => say.source(i.source_kind),
      sortValue: (i) => say.source(i.source_kind),
    },
    {
      key: "file",
      header: t("columns.file"),
      cell: (i) => <span dir="auto">{say.list(i.filenames)}</span>,
      sortValue: (i) => say.list(i.filenames),
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (i) => (
        <>
          <p className="font-medium">{say.status(i.status)}</p>
          {i.status === "failed" && i.error_code && (
            <p className="text-xs text-muted">{say.code(i.error_code)}</p>
          )}
        </>
      ),
      sortValue: (i) => say.status(i.status),
    },
    {
      key: "counts",
      header: t("columns.counts"),
      cell: (i) => i.counts && t("counts", i.counts),
      cellClass: "tabular-nums",
    },
    {
      key: "created",
      header: t("columns.created"),
      cell: (i) => (
        <>
          <p dir="auto">{names[i.created_by] ?? i.created_by}</p>
          <p className="text-xs text-muted">
            <DualDate value={i.created_at} timestamp />
          </p>
        </>
      ),
      sortValue: (i) => i.created_at,
    },
    {
      key: "open",
      header: <span className="sr-only">{t("open")}</span>,
      cell: (i) => (
        <Link
          href={`${projectHref(projectId, "imports")}/${encodeURIComponent(i.id)}`}
          className="inline-flex min-h-11 items-center text-lapis underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {t("open")}
        </Link>
      ),
    },
  ];
  return (
    <DataTable
      caption={t("tableCaption")}
      columns={columns}
      rows={imports}
      rowKey={(i) => i.id}
      rowTestId="import-row"
    />
  );
}
