import type { DocumentKind, DocumentView } from "@/lib/api";

export const DOCUMENT_KINDS: readonly DocumentKind[] = [
  "contract",
  "tender",
  "correspondence",
  "other",
];

/** The Documents screen's filters in the address. */
export const DOCUMENT_FILTERS = {
  kind: { kind: "enum", values: DOCUMENT_KINDS },
  text: { kind: "enum", values: ["with", "none"] },
  from: { kind: "date" },
  to: { kind: "date" },
  q: { kind: "text" },
} as const;

export type DocumentFilters = {
  kind?: string;
  text?: string;
  from?: string;
  to?: string;
  q?: string;
};

export type DocumentsSummary = {
  total: number;
  byKind: Record<DocumentKind, number>;
  noText: number;
};

export function summariseDocuments(rows: readonly DocumentView[]): DocumentsSummary {
  const out: DocumentsSummary = {
    total: rows.length,
    byKind: { contract: 0, tender: 0, correspondence: 0, other: 0 },
    noText: 0,
  };
  for (const r of rows) {
    if (r.kind in out.byKind) out.byKind[r.kind as DocumentKind] += 1;
    if (!r.has_text_layer) out.noText += 1;
  }
  return out;
}

/** The day of an upload (`YYYY-MM-DD`) in the browser's time zone; "" for an unreadable date. */
export function uploadedDay(uploadedAt: string): string {
  const d = new Date(uploadedAt);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * The rows the filters keep. `skip` leaves one filter out (a card ignores its own); `matchesQ`
 * decides the search. `from`/`to` bound the upload day, both days included.
 */
export function filterDocuments(
  rows: readonly DocumentView[],
  filters: DocumentFilters,
  matchesQ: (row: DocumentView) => boolean,
  skip?: "kind" | "text",
): DocumentView[] {
  const { kind, text, from, to } = filters;
  return rows.filter((r) => {
    if (skip !== "kind" && kind && r.kind !== kind) return false;
    if (skip !== "text" && text === "none" && r.has_text_layer) return false;
    if (skip !== "text" && text === "with" && !r.has_text_layer) return false;
    if (from || to) {
      const day = uploadedDay(r.uploaded_at);
      if (!day || (from && day < from) || (to && day > to)) return false;
    }
    return matchesQ(r);
  });
}
