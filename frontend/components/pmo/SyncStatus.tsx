"use client";

import { CalendarClock, FileSpreadsheet, Mail, Receipt, Workflow } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { Pill } from "@/components/ui/Pill";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { type ImportsSummary, type SourceKind, type SourceSync } from "@/lib/pmo-api";
import type { Tone } from "@/lib/status";

import { DualDate } from "./DualDate";

/** The systems a project's data comes from; P6 takes either of its two file kinds. */
export const SYSTEMS = [
  { key: "p6", kinds: ["p6_xer", "p6_xml"], icon: CalendarClock },
  { key: "aconex", kinds: ["aconex"], icon: Mail },
  { key: "unifier", kinds: ["unifier"], icon: Workflow },
  { key: "erp", kinds: ["erp"], icon: Receipt },
] as const satisfies readonly {
  key: string;
  kinds: readonly SourceKind[];
  icon: typeof FileSpreadsheet;
}[];
export type SystemKey = (typeof SYSTEMS)[number]["key"];

/** A system's sync: the newest import over its kinds, and the newest successful finish. */
export function systemSync(
  bySource: ImportsSummary["by_source"],
  kinds: readonly SourceKind[],
): SourceSync | null {
  let out: SourceSync | null = null;
  for (const k of kinds) {
    const s = bySource?.[k];
    if (!s) continue;
    if (!out) {
      out = s;
      continue;
    }
    const last: SourceSync["last"] = s.last.created_at > out.last.created_at ? s.last : out.last;
    const doneAt = [s.last_done_at, out.last_done_at]
      .filter((d): d is string => !!d)
      .sort()
      .pop();
    out = { last, last_done_at: doneAt ?? null };
  }
  return out;
}

type State = "ok" | "running" | "mapping" | "failed" | "never";

function stateOf(sync: SourceSync | null): State {
  if (!sync) return "never";
  const s = sync.last.status;
  if (s === "done") return "ok";
  if (s === "failed") return "failed";
  if (s === "needs_mapping") return "mapping";
  return "running"; // queued or reading the file
}

const TONE: Record<State, Tone> = {
  ok: "green",
  running: "lapis",
  mapping: "amber",
  failed: "red",
  never: "grey",
};

/** "3 days ago" / "منذ 3 أيام", in Latin digits; "just now" under a minute. */
export function ago(value: string, locale: "en" | "ar", now: number = Date.now()): string {
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return "";
  const seconds = Math.round((then - now) / 1000);
  const rtf = new Intl.RelativeTimeFormat(`${locale}-u-nu-latn`, { numeric: "auto" });
  const abs = Math.abs(seconds);
  if (abs < 60) return rtf.format(0, "second");
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), "minute");
  if (abs < 86_400) return rtf.format(Math.round(seconds / 3600), "hour");
  if (abs < 30 * 86_400) return rtf.format(Math.round(seconds / 86_400), "day");
  if (abs < 365 * 86_400) return rtf.format(Math.round(seconds / (30 * 86_400)), "month");
  return rtf.format(Math.round(seconds / (365 * 86_400)), "year");
}

/**
 * "Last sync" for each system the project's data comes from: its latest import (when, by whom,
 * how it ended, the row counts), when one last succeeded if the latest did not, and the way to
 * its report; a system never imported offers to start one (`onImport`).
 */
export function SyncStatus({
  projectId,
  summary,
  names,
  onImport,
}: {
  projectId: string;
  summary: ImportsSummary | null;
  names: Record<string, string>;
  /** Start an import from this system (absent for people who may not upload). */
  onImport?: (kind: SourceKind) => void;
}) {
  const t = useTranslations("pmo.sync");
  const locale = useLocale() === "ar" ? "ar" : "en";
  return (
    <section aria-labelledby="sync-title" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="sync-title" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {SYSTEMS.map(({ key, kinds, icon: Icon }) => {
          const sync = summary ? systemSync(summary.by_source, kinds) : null;
          const state = stateOf(sync);
          const last = sync?.last;
          return (
            <Card as="li" key={key} data-testid={`sync-${key}`} className="flex flex-col gap-2 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2 font-semibold text-text">
                  <span className="grid size-8 place-items-center rounded-ctl bg-tint-lapis text-lapis">
                    <Icon size={16} aria-hidden="true" />
                  </span>
                  {t(`systems.${key}`)}
                </span>
                {summary && <Pill tone={TONE[state]}>{t(`states.${state}`)}</Pill>}
              </div>
              {!summary && <p className="h-12 animate-pulse rounded-ctl bg-surface-2" />}
              {summary && last && (
                <>
                  <p className="text-sm text-text">
                    <span className="font-medium">{ago(last.created_at, locale)}</span>
                    <span className="text-muted"> · </span>
                    <span className="text-muted">
                      <DualDate value={last.created_at} timestamp />
                    </span>
                  </p>
                  <p className="text-sm text-muted">
                    {t("by", { name: names[last.created_by] ?? last.created_by })}
                  </p>
                  {last.counts && (
                    <p className="text-sm tabular-nums text-text">{t("counts", last.counts)}</p>
                  )}
                  {state !== "ok" && (
                    <p className="text-sm text-muted">
                      {sync?.last_done_at ? (
                        <>
                          {t("lastGood")} <DualDate value={sync.last_done_at} timestamp />
                        </>
                      ) : (
                        t("neverGood")
                      )}
                    </p>
                  )}
                  <Link
                    href={`${projectHref(projectId, "imports")}/${encodeURIComponent(last.id)}`}
                    className="mt-auto inline-flex min-h-11 items-center text-sm font-medium text-lapis hover:underline"
                  >
                    {t("open")}
                    <span className="sr-only">: {t(`systems.${key}`)}</span>
                  </Link>
                </>
              )}
              {summary && !last && (
                <>
                  <p className="text-sm text-muted">{t("never")}</p>
                  {onImport && (
                    <button
                      type="button"
                      onClick={() => onImport(kinds[0])}
                      className="mt-auto inline-flex min-h-11 items-center text-start text-sm font-medium text-lapis hover:underline"
                    >
                      {t("start", { system: t(`systems.${key}`) })}
                    </button>
                  )}
                </>
              )}
            </Card>
          );
        })}
      </ul>
    </section>
  );
}
