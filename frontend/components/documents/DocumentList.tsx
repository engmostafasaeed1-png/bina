"use client";

import { useFormatter, useTranslations } from "next-intl";

import { HazardBand } from "@/components/shell/HazardBand";
import { Link } from "@/i18n/navigation";
import type { DocumentView } from "@/lib/api";

const KINDS = ["contract", "tender", "correspondence", "other"];

export function ScannedTag() {
  const t = useTranslations("documents");
  return (
    <span className="rounded-sm border border-line px-2 py-0.5 text-xs text-muted">
      {t("scanned")}
    </span>
  );
}

export function DocumentList({ documents }: { documents: DocumentView[] }) {
  const t = useTranslations("documents");
  const format = useFormatter();

  if (documents.length === 0) {
    return (
      <div className="max-w-xl overflow-hidden rounded-sm bg-surface">
        <HazardBand height={6} />
        <div className="p-8">
          <h2 className="font-display text-2xl font-medium">{t("empty.title")}</h2>
          <p className="mt-2 text-muted">{t("empty.body")}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start">
        <thead>
          <tr className="border-b border-line text-sm text-muted">
            {(["title", "kind", "pages", "uploaded"] as const).map((c) => (
              <th key={c} scope="col" className="px-4 py-3 text-start font-medium">
                {t(`columns.${c}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {documents.map((d) => (
            <tr key={d.id} className="border-b border-line last:border-b-0">
              <td className="px-4 py-3">
                <Link
                  href={`/documents/${d.id}`}
                  dir="auto"
                  className="font-medium underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-steel"
                >
                  {d.title}
                </Link>
                {!d.has_text_layer && (
                  <span className="ms-2">
                    <ScannedTag />
                  </span>
                )}
              </td>
              <td className="px-4 py-3">
                {KINDS.includes(d.kind) ? t(`kinds.${d.kind}`) : d.kind}
              </td>
              <td className="px-4 py-3 tabular-nums">{format.number(d.page_count)}</td>
              <td className="px-4 py-3">
                {format.dateTime(new Date(d.uploaded_at), { dateStyle: "medium" })}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
