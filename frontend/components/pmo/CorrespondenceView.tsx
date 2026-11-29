"use client";

import { useTranslations } from "next-intl";
import { Suspense, useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { EmptyState } from "@/components/ui/EmptyState";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { BarChart, ChartPanel, RingChart, cardsAsItems } from "@/components/ui/Charts";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  MAIL_CATEGORIES,
  MAIL_DIRECTIONS,
  MAIL_DUE,
  MAIL_STATUSES,
  PAGE_SIZE,
  pmoApi,
  todayIso,
  type MailFilters as Filters,
  type MailSummary,
  type MailView,
  type Page,
} from "@/lib/pmo-api";
import { useFormKey } from "@/lib/useFormKey";
import { cleanFilters, type FilterSpec } from "@/lib/useListFilters";
import { useQueryState } from "@/lib/useQueryState";

import { MailDetail } from "./MailDetail";
import { MailFilters } from "./MailFilters";
import { MailList } from "./MailList";
import { usePmoErrorNotice } from "./reasonText";
import { ToolHeader } from "./ToolHeader";
import { Notice, Pager } from "./ui";

/** What the address may carry for each filter; any other value is ignored as if absent. */
const SPEC = {
  category: { kind: "enum", values: MAIL_CATEGORIES },
  direction: { kind: "enum", values: MAIL_DIRECTIONS },
  from_org: { kind: "text" },
  sent_from: { kind: "date" },
  sent_to: { kind: "date" },
  q: { kind: "text" },
  status: { kind: "enum", values: MAIL_STATUSES },
  due: { kind: "enum", values: MAIL_DUE },
} as const satisfies FilterSpec;
const FILTER_KEYS = Object.keys(SPEC) as (keyof typeof SPEC)[];
const KEYS = [...FILTER_KEYS, "offset"] as const;
/** What the cards' figures follow: the other filters are the cards' own. */
const SUMMARY_KEYS = ["category", "from_org", "q"] as const;

type Props = { projectId: string; selectedId?: string };

/**
 * The project's Aconex mail register, filtered and a page at a time, newest first, beside the
 * chosen mail (`selectedId`, from the mail's address), or beside the page's first mail on the
 * list's address (wide screens only: narrow ones show the list alone). The filters, the search
 * and the page live in the address's query, which every card and the way back carry, so
 * choosing a mail keeps the list as it was.
 */
export function CorrespondenceView(props: Props) {
  return (
    <section className="space-y-3">
      <ToolHeader tool="correspondence" />
      <Suspense fallback={<SkeletonCards />}>
        <Correspondence {...props} />
      </Suspense>
    </section>
  );
}

function Correspondence({ projectId, selectedId }: Props) {
  const t = useTranslations("pmo.mail");
  const tSummary = useTranslations("summary.mail");
  const tc = useTranslations("charts.titles");
  const toNotice = usePmoErrorNotice();
  const { values, set, query } = useQueryState(KEYS);
  const [page, setPage] = useState<Page<MailView> | null>(null);
  const [summary, setSummary] = useState<MailSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const clean = cleanFilters(SPEC, values, ["sent_from", "sent_to"]);
  const filterText = JSON.stringify(FILTER_KEYS.map((k) => clean[k] ?? ""));
  // The form is drawn again from the address on Back and Forward, not after its own Apply.
  const form = useFormKey(filterText);
  const filters = useMemo<Filters>(() => {
    const list = JSON.parse(filterText) as string[];
    return Object.fromEntries(
      FILTER_KEYS.flatMap((k, i) => (list[i] ? [[k, list[i]]] : [])),
    ) as Filters;
  }, [filterText]);
  const offset = Number(values.offset ?? 0) || 0;
  const summaryFilters = useMemo<Filters>(
    () => Object.fromEntries(SUMMARY_KEYS.flatMap((k) => (filters[k] ? [[k, filters[k]]] : []))),
    [filters],
  );

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listMail(projectId, filters, offset)
      .then((p) => {
        if (cancelled) return;
        setPage(p);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, filters, offset, toNotice]);

  // The cards run beside the list and follow only the filters they do not own.
  useEffect(() => {
    let cancelled = false;
    pmoApi
      .getMailSummary(projectId, summaryFilters)
      .then((s) => {
        if (cancelled) return;
        setSummary(s);
        setSummaryFailed(false);
      })
      .catch(() => !cancelled && setSummaryFailed(true));
    return () => {
      cancelled = true;
    };
  }, [projectId, summaryFilters]);

  // A card sets exactly its own filters and clears the other cards', so the list shows its figure.
  const CARD_KEYS = ["status", "due", "direction", "sent_from", "sent_to"] as const;
  const choose = (own: Record<string, string>) => () => {
    const pressed = Object.entries(own).every(([k, v]) => filters[k as keyof Filters] === v);
    set({
      ...Object.fromEntries(CARD_KEYS.map((k) => [k, null])),
      ...(pressed ? {} : own),
      offset: null,
    });
  };
  const monthOwn = (direction: string): Record<string, string> => ({
    direction,
    ...(summary ? { sent_from: summary.month_from, sent_to: summary.month_to } : {}),
  });
  const isPressed = (own: Record<string, string>) =>
    CARD_KEYS.every((k) => (filters[k] ?? "") === (own[k] ?? ""));
  const card = (
    key: string,
    value: number | undefined,
    tone: SummaryCard["tone"],
    own: Record<string, string>,
  ): SummaryCard => ({
    key,
    label: tSummary(key),
    value: value ?? 0,
    tone,
    // Not a button until the summary is in: a month card needs the month's dates.
    ...(summary === null ? {} : { pressed: isPressed(own), onToggle: choose(own) }),
  });
  const cards: SummaryCard[] = [
    card("awaiting", summary?.awaiting, "amber", { status: "awaiting" }),
    card("due7d", summary?.due_7d, "amber", { due: "7d" }),
    card("inMonth", summary?.in_month, "lapis", monthOwn("incoming")),
    card("outMonth", summary?.out_month, "lapis", monthOwn("outgoing")),
  ];

  const listHref = projectHref(projectId, "correspondence");
  const detailId = selectedId ?? page?.items[0]?.id ?? null;
  const emptyList = page !== null && page.items.length === 0 && !selectedId;

  return (
    <>
      {/* The list's filters: on a mail's address, narrow screens show the mail alone. */}
      <div className={selectedId && !emptyList ? "hidden lg:block" : ""}>
        {/* Keyed by the address's filters: Back and Forward re-read them into the form. */}
        <MailFilters
          key={form.key}
          initial={filters}
          onApply={(f) => {
            form.markApplied(JSON.stringify(FILTER_KEYS.map((k) => f[k] || "")));
            set({ ...Object.fromEntries(FILTER_KEYS.map((k) => [k, f[k] ?? null])), offset: null });
          }}
        />
      </div>
      {!summaryFailed && (
        <SummaryStrip cards={cards} loading={summary === null} label={t("summaryLabel")} />
      )}
      {!summaryFailed && summary !== null && (
        <ChartPanel screen="correspondence">
          <RingChart
            title={tc("mailThisMonth")}
            testId="chart-mail-month"
            items={cardsAsItems(
              cards.filter((c) => c.key === "inMonth" || c.key === "outMonth"),
            ).map((item, i) => ({ ...item, tone: i === 0 ? "lapis" : "green" }))}
          />
          <BarChart
            title={tc("mailReplies")}
            additive={false}
            items={cardsAsItems(cards.filter((c) => c.key === "awaiting" || c.key === "due7d"))}
          />
        </ChartPanel>
      )}
      {error && <Notice notice={error} />}
      {emptyList && <EmptyState title={t("empty")} />}
      {/* A failed reload keeps the list last loaded, under the notice. */}
      {!emptyList && (selectedId || page !== null || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link
              href={`${listHref}${query}`}
              className="text-sm underline-offset-2 hover:underline"
            >
              {t("detail.back")}
            </Link>
          }
          list={
            page === null ? (
              !error && (
                <>
                  <p role="status" className="sr-only">
                    {t("loading")}
                  </p>
                  <SkeletonCards />
                </>
              )
            ) : (
              <>
                <MailList
                  mails={page.items}
                  today={todayIso()}
                  selectedId={detailId}
                  selectedWide={!selectedId}
                  hrefFor={(id) => `${listHref}/${encodeURIComponent(id)}${query}`}
                />
                <Pager
                  total={page.total}
                  offset={offset}
                  pageSize={PAGE_SIZE}
                  onChange={(o) => set({ offset: o ? String(o) : null })}
                />
              </>
            )
          }
          detail={
            detailId ? <MailDetail key={detailId} projectId={projectId} mailId={detailId} /> : null
          }
        />
      )}
    </>
  );
}
