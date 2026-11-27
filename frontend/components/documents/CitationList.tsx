"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Link } from "@/i18n/navigation";
import type { Citation } from "@/lib/api";

type Props = {
  citations: Citation[];
  /** Number shown on the first chip, so numbering continues across answer parts. */
  startNumber?: number;
  /** Also offer a link that opens the cited document at the cited page. */
  openAtPage?: boolean;
};

/** Numbered page chips; each expands to the exact text the answer relied on. */
export function CitationList({ citations, startNumber = 1, openAtPage = false }: Props) {
  const t = useTranslations("ask");
  const baseId = useId();
  const [open, setOpen] = useState<number | null>(null);

  const pageLabel = (c: Citation) =>
    c.end_page > c.start_page
      ? t("pages", { start: c.start_page, end: c.end_page })
      : t("page", { page: c.start_page });

  const active = open === null ? undefined : citations[open];

  return (
    <div className="mt-2">
      <ul className="flex flex-wrap gap-2" aria-label={t("sources")}>
        {citations.map((c, i) => (
          <li key={i}>
            <button
              type="button"
              aria-expanded={open === i}
              aria-controls={open === i ? `${baseId}-${i}` : undefined}
              onClick={() => setOpen(open === i ? null : i)}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-[var(--radius-ctl)] border border-line bg-surface px-3 py-1 text-sm text-text hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis aria-expanded:border-ink aria-expanded:bg-page"
            >
              <span className="font-medium tabular-nums">{startNumber + i}</span>
              <span>{pageLabel(c)}</span>
            </button>
          </li>
        ))}
      </ul>
      {active && open !== null && (
        <div
          id={`${baseId}-${open}`}
          role="region"
          aria-label={t("citedTextFrom", { title: active.document_title })}
          className="mt-2 border-s-4 border-s-lapis bg-page p-3 text-sm"
        >
          <p dir="auto" className="whitespace-pre-line">
            {active.cited_text}
          </p>
          {openAtPage && (
            <Link
              href={`/documents/${encodeURIComponent(active.document_id)}?page=${active.start_page}`}
              dir="auto"
              className="mt-2 inline-block text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
            >
              {t("openAtPage", { title: active.document_title, page: active.start_page })}
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
