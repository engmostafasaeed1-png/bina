"use client";

import { useTranslations } from "next-intl";

import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import type { ImportSummary } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { usePmoText } from "./reasonText";
import { cell } from "./ui";

/** The project's imports, newest first: source, files, status in words, counts, who and when. */
export function ImportHistory({
  projectId,
  imports,
  names,
}: {
  projectId: string;
  imports: ImportSummary[];
  /** User names by id; an unknown id is shown as it is. */
  names: Record<string, string>;
}) {
  const t = useTranslations("pmo.history");
  const say = usePmoText();
  if (imports.length === 0) return <p className="text-muted">{t("empty")}</p>;
  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start text-sm">
        <thead>
          <tr className="border-b border-line text-muted">
            {(["source", "file", "status", "counts", "created"] as const).map((c) => (
              <th key={c} scope="col" className={`${cell} font-medium`}>
                {t(`columns.${c}`)}
              </th>
            ))}
            <th scope="col" className={cell}>
              <span className="sr-only">{t("open")}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {imports.map((i) => (
            <tr
              key={i.id}
              data-testid="import-row"
              className="border-b border-line last:border-b-0"
            >
              <td className={cell}>{say.source(i.source_kind)}</td>
              <td className={cell} dir="auto">
                {say.list(i.filenames)}
              </td>
              <td className={cell}>
                <p className="font-medium">{say.status(i.status)}</p>
                {i.status === "failed" && i.error_code && (
                  <p className="text-xs text-muted">{say.code(i.error_code)}</p>
                )}
              </td>
              <td className={`${cell} tabular-nums`}>{i.counts && t("counts", i.counts)}</td>
              <td className={cell}>
                <p dir="auto">{names[i.created_by] ?? i.created_by}</p>
                <p className="text-xs text-muted">
                  <DualDate value={i.created_at} timestamp />
                </p>
              </td>
              <td className={cell}>
                <Link
                  href={`${projectHref(projectId, "imports")}/${encodeURIComponent(i.id)}`}
                  className="underline"
                >
                  {t("open")}
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
