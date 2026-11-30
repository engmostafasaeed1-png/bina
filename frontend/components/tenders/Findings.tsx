"use client";

import { useTranslations } from "next-intl";
import { useEffect, useMemo, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { Pill } from "@/components/ui/Pill";
import { SkeletonCards } from "@/components/ui/Skeleton";
import {
  FINDING_KINDS,
  HIDDEN_FIGURES,
  LIBRARY_SOURCES,
  tendersApi,
  useTenderError,
  type BoqItemView,
  type FindingStatus,
  type FindingView,
  type LibrarySource,
  type RankingCheck,
  type TenderView,
} from "@/lib/tenders-api";
import { useListFilters } from "@/lib/useListFilters";

import { ExplainOutliers } from "./ExplainOutliers";
import { BenchmarkSource, SeverityPill, useNumber } from "./parts";

const FINDING_STATUSES = ["open", "accepted", "dismissed"] as const;
const FINDING_SOURCES = ["rule", "ai"] as const;
const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 } as const;

/** The Findings tab's filters in the address (screen `tender-findings`). */
export const FINDING_FILTERS = {
  kind: { kind: "enum", values: FINDING_KINDS },
  bid: { kind: "text" },
  status: { kind: "enum", values: FINDING_STATUSES },
  source: { kind: "enum", values: FINDING_SOURCES },
} as const;
const SORT_PARAM = "findingSort";

/**
 * Every finding on the tender, rule and AI, most severe first, filtered by kind, bidder,
 * status and source (kept in the address, with the saved views of the screen
 * `tender-findings`). A rule finding shows the figures it was found from; an AI finding the
 * text it cites. An editor accepts or dismisses an open finding, or reopens a decided one.
 */
export function FindingsTab({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.findings");
  const tKinds = useTranslations("tenders.kinds");
  const tStatus = useTranslations("tenders.findingStatus");
  const toNotice = useTenderError();
  const { filters, set, clear, active } = useListFilters(FINDING_FILTERS);
  const [findings, setFindings] = useState<FindingView[] | null>(null);
  const [items, setItems] = useState<BoqItemView[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Bumped when an outlier explanation finishes: the findings are read again with their notes.
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listFindings(tender.id)
      .then((list) => !cancelled && setFindings(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tender.id, toNotice, version]);

  useEffect(() => {
    let cancelled = false;
    // Only to name the item a finding is on; the findings show without it.
    tendersApi
      .getBoq(tender.id)
      .then((list) => !cancelled && setItems(list))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [tender.id]);

  const bidders = useMemo(
    () =>
      new Map(
        tender.bidders.filter((b) => b.bid).map((b) => [b.bid!.id, b.name] as [string, string]),
      ),
    [tender.bidders],
  );
  const itemOf = useMemo(() => new Map(items.map((i) => [i.id, i])), [items]);

  const shown = (findings ?? []).filter(
    (f) =>
      (!filters.kind || f.kind === filters.kind) &&
      (!filters.bid || f.bid_id === filters.bid) &&
      (!filters.status || f.status === filters.status) &&
      (!filters.source || f.source === filters.source),
  );

  const decide = async (finding: FindingView, status: FindingStatus) => {
    setBusy(finding.id);
    setError(null);
    try {
      const next = await tendersApi.decideFinding(finding.id, status);
      setFindings((all) => (all ?? []).map((f) => (f.id === next.id ? next : f)));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(null);
    }
  };

  const columns: Column<FindingView>[] = [
    {
      key: "severity",
      header: t("columns.severity"),
      cell: (f) => <SeverityPill severity={f.severity} />,
      sortValue: (f) => SEVERITY_ORDER[f.severity],
    },
    {
      key: "kind",
      header: t("columns.kind"),
      cell: (f) => tKinds(f.kind),
      sortValue: (f) => tKinds(f.kind),
    },
    {
      key: "bidder",
      header: t("columns.bidder"),
      cell: (f) =>
        f.bid_id ? (
          <span dir="auto">{bidders.get(f.bid_id) ?? ""}</span>
        ) : (
          <span className="text-muted">{t("wholeTender")}</span>
        ),
      sortValue: (f) => (f.bid_id ? (bidders.get(f.bid_id) ?? "") : ""),
    },
    {
      key: "finding",
      header: t("columns.finding"),
      cell: (f) => (
        <FindingBody
          finding={f}
          bidder={f.bid_id ? bidders.get(f.bid_id) : undefined}
          item={f.boq_item_id ? itemOf.get(f.boq_item_id) : undefined}
        />
      ),
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (f) => (
        <span className="flex flex-col gap-1">
          <Pill tone={f.status === "open" ? "amber" : f.status === "accepted" ? "green" : "grey"}>
            {tStatus(f.status)}
          </Pill>
          {f.decided_at && (
            <span className="text-xs text-muted">
              <DualDate value={f.decided_at} timestamp />
            </span>
          )}
        </span>
      ),
      sortValue: (f) => FINDING_STATUSES.indexOf(f.status),
    },
  ];
  if (canEdit) {
    columns.push({
      key: "actions",
      header: <span className="sr-only">{t("columns.actions")}</span>,
      cell: (f) =>
        f.status === "open" ? (
          <span className="flex flex-wrap gap-2">
            <Button kind="ghost" disabled={busy === f.id} onClick={() => decide(f, "accepted")}>
              {t("accept")}
            </Button>
            <Button kind="ghost" disabled={busy === f.id} onClick={() => decide(f, "dismissed")}>
              {t("dismiss")}
            </Button>
          </span>
        ) : (
          <Button kind="ghost" disabled={busy === f.id} onClick={() => decide(f, "open")}>
            {t("reopen")}
          </Button>
        ),
    });
  }

  return (
    <div className="space-y-4">
      <ExplainOutliers tender={tender} canEdit={canEdit} onDone={() => setVersion((v) => v + 1)} />
      <Card as="section" className="space-y-4 p-5" aria-labelledby="findings-heading">
        <div className="max-w-prose space-y-1">
          <h2 id="findings-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        <FilterBar
          active={active}
          onClear={clear}
          views={{ screen: "tender-findings", keys: [...Object.keys(FINDING_FILTERS), SORT_PARAM] }}
        >
          <Field
            as="select"
            label={t("filters.kind")}
            value={filters.kind ?? ""}
            onChange={(e) => set({ kind: e.target.value || null })}
            wrapperClassName="min-w-48"
          >
            <option value="">{t("filters.all")}</option>
            {FINDING_KINDS.map((k) => (
              <option key={k} value={k}>
                {tKinds(k)}
              </option>
            ))}
          </Field>
          <Field
            as="select"
            label={t("filters.bidder")}
            value={filters.bid ?? ""}
            onChange={(e) => set({ bid: e.target.value || null })}
            wrapperClassName="min-w-48"
          >
            <option value="">{t("filters.all")}</option>
            {[...bidders].map(([bidId, name]) => (
              <option key={bidId} value={bidId}>
                {name}
              </option>
            ))}
          </Field>
          <Field
            as="select"
            label={t("filters.status")}
            value={filters.status ?? ""}
            onChange={(e) => set({ status: e.target.value || null })}
            wrapperClassName="min-w-40"
          >
            <option value="">{t("filters.all")}</option>
            {FINDING_STATUSES.map((s) => (
              <option key={s} value={s}>
                {tStatus(s)}
              </option>
            ))}
          </Field>
          <Field
            as="select"
            label={t("filters.source")}
            value={filters.source ?? ""}
            onChange={(e) => set({ source: e.target.value || null })}
            wrapperClassName="min-w-40"
          >
            <option value="">{t("filters.all")}</option>
            {FINDING_SOURCES.map((s) => (
              <option key={s} value={s}>
                {t(`sources.${s}`)}
              </option>
            ))}
          </Field>
        </FilterBar>
        {error && <Notice notice={error} />}
        {findings === null && !error && (
          <>
            <p role="status" className="sr-only">
              {t("loading")}
            </p>
            <SkeletonCards />
          </>
        )}
        {findings !== null &&
          (findings.length === 0 ? (
            <p className="text-sm text-muted">{t("none")}</p>
          ) : shown.length === 0 ? (
            <p className="text-sm text-muted">{t("noMatches")}</p>
          ) : (
            <DataTable
              caption={t("caption")}
              columns={columns}
              rows={shown}
              rowKey={(f) => f.id}
              rowTestId="finding-row"
              sortParam={SORT_PARAM}
            />
          ))}
      </Card>
    </div>
  );
}

/**
 * A rule finding's title in the reader's language, built from its kind and figures (ruling
 * R12): the backend's English title is kept for the recommendation's figures, never shown.
 */
export function useRuleTitle(): (
  finding: FindingView,
  bidder: string | undefined,
  item: BoqItemView | undefined,
) => string {
  const t = useTranslations("tenders.ruleTitles");
  const tKinds = useTranslations("tenders.kinds");
  const tPattern = useTranslations("tenders.figures.patterns");
  const tSource = useTranslations("tenders.benchmark");
  const number = useNumber();
  return (finding, bidder, item) => {
    const f = finding.figures ?? {};
    const who = bidder ?? "…";
    const label = item ? (item.ref ?? `#${number(item.seq)}`) : "…";
    const below = (v: unknown) => typeof v === "string" && v.trim().startsWith("-");
    switch (finding.kind) {
      case "missing_rate":
        return t("missing_rate", { bidder: who, item: label });
      case "arithmetic":
        return t(below(f.rate) || below(f.amount) ? "arithmetic_negative" : "arithmetic", {
          bidder: who,
          item: label,
        });
      case "outlier_bidders":
      case "outlier_benchmark": {
        const pct = String(f.deviation_pct ?? "").replace(/^\s*-/, "");
        const source =
          typeof f.source === "string" && tSource.has(f.source)
            ? tSource(f.source as "market")
            : String(f.source ?? "");
        const key = `${finding.kind}_${below(f.deviation_pct) ? "below" : "above"}` as const;
        return t(key, { bidder: who, item: label, pct: number(pct), source });
      }
      case "unbalanced": {
        const pattern =
          typeof f.pattern === "string" && tPattern.has(f.pattern)
            ? tPattern(f.pattern as "front_loaded")
            : "";
        return t("unbalanced", { bidder: who, pattern });
      }
      default:
        return tKinds(finding.kind);
    }
  };
}

function FindingBody({
  finding,
  bidder,
  item,
}: {
  finding: FindingView;
  bidder?: string;
  item?: BoqItemView;
}) {
  const t = useTranslations("tenders.findings");
  const ruleTitle = useRuleTitle();
  return (
    <div className="space-y-2">
      <p dir="auto" className="font-medium" data-testid="finding-title">
        {finding.source === "rule" ? ruleTitle(finding, bidder, item) : finding.title}
      </p>
      {item && (
        <p className="text-xs text-muted">
          {t("item")}:{" "}
          <span dir="auto">
            {item.ref ? `${item.ref} · ` : ""}
            {item.description}
          </span>
        </p>
      )}
      {finding.detail && (
        <p dir="auto" className="text-sm text-muted">
          {finding.detail}
        </p>
      )}
      {finding.source === "rule" && finding.figures && <Figures figures={finding.figures} />}
      {finding.source === "ai" && (
        <>
          <p className="text-xs text-muted">{t("aiLabel")}</p>
          {finding.citations.length > 0 ? (
            <CitationList citations={finding.citations} openAtPage />
          ) : null}
        </>
      )}
      {finding.ai_note && <AiNote finding={finding} />}
    </div>
  );
}

/** The model's explanation of an outlier: beside the rule's figures, never one of them. */
function AiNote({ finding }: { finding: FindingView }) {
  const t = useTranslations("tenders.deep.outliers");
  return (
    <div
      className="space-y-1 rounded-[var(--radius-ctl)] border border-line p-3"
      data-testid="ai-note"
    >
      <p className="text-xs text-muted">
        {t("noteLabel")}
        {finding.ai_note_at && (
          <>
            {" · "}
            <DualDate value={finding.ai_note_at} timestamp />
          </>
        )}
      </p>
      <p dir="auto" className="text-sm whitespace-pre-line">
        {finding.ai_note}
      </p>
      {finding.ai_note_citations && finding.ai_note_citations.length > 0 && (
        <CitationList citations={finding.ai_note_citations} openAtPage />
      )}
    </div>
  );
}

/** Figures shown as they were stored; ids are left out. */
const HIDDEN = new Set<string>(HIDDEN_FIGURES);

function Figures({ figures }: { figures: Record<string, unknown> }) {
  const t = useTranslations("tenders.figures");
  const tBasis = useTranslations("tenders.plugBasis");
  const tRank = useTranslations("tenders.rankingCheck");
  const number = useNumber();
  const label = (key: string) =>
    t.has(`labels.${key}`) ? t(`labels.${key}` as "labels.rate") : key;
  const value = (key: string, v: unknown) => {
    if (key === "source" && LIBRARY_SOURCES.includes(v as LibrarySource)) {
      return <BenchmarkSource source={v as LibrarySource} />;
    }
    if (key === "as_of" && typeof v === "string") return <DualDate value={v} />;
    if (key === "pattern" && typeof v === "string" && t.has(`patterns.${v}`)) {
      return t(`patterns.${v}` as "patterns.front_loaded");
    }
    if (key === "deviation_pct") return `${number(v as string)}%`;
    if (key === "rerank" && v && typeof v === "object") {
      // The ranking check as of the run (the Recommendation tab has it on the current scores).
      const check = v as Partial<RankingCheck>;
      if (typeof check.changed !== "boolean") return null;
      return (
        <span data-testid="figure-rerank" className="tabular-nums">
          {tRank(check.changed ? "changedShort" : "holdsShort", {
            from: number(check.rank_now ?? null) || "—",
            to: number(check.rank_at_median ?? null) || "—",
            now: number(check.total_now ?? null),
            atMedian: number(check.total_at_median ?? null),
          })}
        </span>
      );
    }
    if (key === "plugged" && v && typeof v === "object") {
      // A reviewer's plug on a missing rate: its rate and basis, never the bid's rate.
      const plug = v as { rate?: string; basis?: string };
      const basis =
        plug.basis && tBasis.has(plug.basis) ? tBasis(plug.basis as "median") : plug.basis;
      return (
        <span data-testid="figure-plugged">
          <span className="italic tabular-nums">{number(plug.rate ?? null)}</span> ({basis})
        </span>
      );
    }
    if (typeof v === "number" || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v))) {
      return <span className="tabular-nums">{number(v)}</span>;
    }
    return <span dir="auto">{String(v)}</span>;
  };
  const entries = Object.entries(figures).filter(
    ([k, v]) => v !== null && v !== undefined && !HIDDEN.has(k),
  );
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs" data-testid="figures">
      {entries.map(([k, v]) =>
        k === "sections" && Array.isArray(v) ? (
          <div key={k} className="col-span-2">
            <dt className="text-muted">{label(k)}</dt>
            <dd>
              <ul>
                {v.map((s: { section?: string | null; ratio?: string | null }, i) => (
                  <li key={i}>
                    <span dir="auto">{s.section ?? t("noSection")}</span>:{" "}
                    <span className="tabular-nums">{number(s.ratio ?? null)}</span>
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        ) : (
          <div key={k} className="contents">
            <dt className="text-muted">{label(k)}</dt>
            <dd>{value(k, v)}</dd>
          </div>
        ),
      )}
    </dl>
  );
}
