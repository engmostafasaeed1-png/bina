"use client";

import { FileText } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/EmptyState";
import { ListCard } from "@/components/ui/ListCard";
import { matchesSearch } from "@/components/ui/ListSearch";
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

/** The document's type in words (an unknown type as the API wrote it). */
export function useKindText(): (kind: string) => string {
  const t = useTranslations("documents");
  return (kind) => (KINDS.includes(kind) ? t(`kinds.${kind}`) : kind);
}

/**
 * The documents as selectable cards, in the API's order: title, then type, pages and upload
 * date, with the Scanned tag on scanned ones. `search` keeps the cards whose words match.
 */
export function DocumentList({
  documents,
  selectedId,
  selectedWide = false,
  search,
  query = "",
}: {
  documents: DocumentView[];
  selectedId?: string | null;
  /** The selection is the default first one, shown beside the list on wide screens only. */
  selectedWide?: boolean;
  search: string;
  /** The list's query (`?q=…`), kept by each card's link. */
  query?: string;
}) {
  const t = useTranslations("documents");
  const tl = useTranslations("listDetail");
  const format = useFormatter();
  const kindText = useKindText();

  if (documents.length === 0) {
    return <EmptyState title={t("empty.title")} body={t("empty.body")} />;
  }

  const shown = documents.filter((d) =>
    matchesSearch(search, d.title, kindText(d.kind), d.has_text_layer ? null : t("scanned")),
  );
  if (shown.length === 0) return <p className="text-sm text-muted">{tl("noMatches")}</p>;

  return (
    <ul className="flex flex-col gap-2" data-testid="document-list">
      {shown.map((d) => (
        <ListCard
          key={d.id}
          href={`/documents/${d.id}${query}`}
          selected={d.id === selectedId && (selectedWide ? "wide" : true)}
          leading={
            <span
              aria-hidden="true"
              className="flex size-9 items-center justify-center rounded-[var(--radius-ctl)] bg-tint-lapis text-on-lapis"
            >
              <FileText className="size-4" />
            </span>
          }
          title={d.title}
          sub={
            <>
              {kindText(d.kind)} ·{" "}
              <span className="tabular-nums">{t("pageCount", { count: d.page_count })}</span> ·{" "}
              {format.dateTime(new Date(d.uploaded_at), { dateStyle: "medium" })}
            </>
          }
          trailing={d.has_text_layer ? null : <ScannedTag />}
        />
      ))}
    </ul>
  );
}
