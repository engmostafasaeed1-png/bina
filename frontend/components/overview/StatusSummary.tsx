"use client";

import { useTranslations } from "next-intl";
import { useCallback, useContext, useEffect, useId, useRef, useState } from "react";

import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { DualDate } from "@/components/pmo/DualDate";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FIELD_BASE } from "@/components/ui/Field";
import { Pill } from "@/components/ui/Pill";
import { ApiError } from "@/lib/api";
import { canDecide, useRoles } from "@/lib/notices-api";
import type { Tone } from "@/lib/status";
import {
  ARABIC_LANG,
  ARABIC_STYLES,
  statusSummaryApi,
  type ArabicStyle,
  type Headline,
  type SectionKey,
  type SummaryDetail,
  type SummaryItem,
} from "@/lib/status-summary-api";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";

const POLL_MS = 3000;
const SECTIONS: SectionKey[] = ["headline", "schedule_cost", "contract", "changes"];
const HEADLINE_TONE: Record<Headline, Tone> = {
  on_track: "green",
  at_risk: "amber",
  late: "red",
  not_available: "grey",
};
const isRunning = (item: SummaryItem | undefined) =>
  item?.status === "queued" || item?.status === "running";

/**
 * The AI status summary of the project: write one (contracts managers and admins), the history
 * of earlier ones, and the open one in English and Arabic side by side. The writer picks how the
 * Arabic is written (formal, Saudi or Egyptian) before writing. The list is re-read
 * every 3 s while the newest summary is queued or running. Printing shows the open summary only
 * (the rest of the page is `print:hidden`).
 */
export function StatusSummary({ projectId }: { projectId: string }) {
  const t = useTranslations("statusSummary");
  const toNotice = usePmoErrorNotice();
  const mayWrite = canDecide(useRoles());
  const [items, setItems] = useState<SummaryItem[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SummaryDetail | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);
  const [arabicStyle, setArabicStyle] = useState<ArabicStyle>("msa");
  const styleId = useId();

  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(
    () =>
      statusSummaryApi
        .list(projectId)
        .then((list) => mounted.current && setItems(list))
        .catch((err) => mounted.current && setError(toNotice(err))),
    [projectId, toNotice],
  );

  useEffect(() => {
    let cancelled = false;
    statusSummaryApi
      .list(projectId)
      .then((list) => !cancelled && setItems(list))
      .catch((err) => {
        if (cancelled) return;
        setItems([]);
        setError(toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  const running = isRunning(items?.[0]);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [running, refresh]);

  useEffect(() => {
    setError(null); // an error belongs to the summary that was open when it happened
    if (!openId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    statusSummaryApi
      .get(projectId, openId)
      .then((d) => !cancelled && setDetail(d))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, openId, toNotice]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      const created = await statusSummaryApi.request(projectId, arabicStyle);
      setItems((list) => [created, ...(list ?? [])]);
    } catch (err) {
      if (err instanceof ApiError && err.code === "summary_in_progress") {
        setError({ text: t("inProgress"), signInAgain: false });
        void refresh();
      } else {
        setError(toNotice(err));
      }
    } finally {
      setStarting(false);
    }
  };

  const shown = detail && detail.id === openId ? detail : null;
  return (
    <Card
      as="section"
      aria-labelledby="status-summary-heading"
      className={`mt-10 space-y-4 p-5 ${openId ? "" : "print:hidden"}`}
      data-testid="status-summary"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 print:hidden">
        <div className="max-w-prose space-y-1">
          <h2 id="status-summary-heading" className="font-display text-lg font-semibold">
            {t("title")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {mayWrite && (
          <div className="flex flex-wrap items-end gap-2">
            <label htmlFor={styleId} className="flex flex-col gap-1 text-xs text-muted">
              {t("arabicStyle")}
              <select
                id={styleId}
                value={arabicStyle}
                onChange={(e) => setArabicStyle(e.target.value as ArabicStyle)}
                disabled={running || starting}
                className={FIELD_BASE}
              >
                {ARABIC_STYLES.map((style) => (
                  <option key={style} value={style}>
                    {t(`arabicStyles.${style}`)}
                  </option>
                ))}
              </select>
            </label>
            <Button kind="brass" onClick={start} disabled={running || starting}>
              {t("write")}
            </Button>
          </div>
        )}
      </div>
      <div role="status" className="text-sm print:hidden">
        {items?.[0]?.status === "queued" && <p>{t("queued")}</p>}
        {items?.[0]?.status === "running" && <p>{t("running")}</p>}
      </div>
      {error && (
        <div className="print:hidden">
          <Notice notice={error} />
        </div>
      )}
      {items && items.length === 0 && !error && (
        <p className="text-sm text-muted print:hidden">{t("none")}</p>
      )}
      {items && items.length > 0 && (
        <ul aria-label={t("history")} className="divide-y divide-line print:hidden">
          {items.map((item) => (
            <HistoryRow
              key={item.id}
              item={item}
              open={item.id === openId}
              onToggle={() => setOpenId(item.id === openId ? null : item.id)}
            />
          ))}
        </ul>
      )}
      {shown && <Detail detail={shown} />}
    </Card>
  );
}

function HeadlinePill({ item }: { item: SummaryItem }) {
  const t = useTranslations("statusSummary");
  return (
    <>
      {item.headline && (
        <Pill tone={HEADLINE_TONE[item.headline]}>{t(`headline.${item.headline}`)}</Pill>
      )}
      {item.needs_review && <Pill tone="amber">{t("needsReview")}</Pill>}
    </>
  );
}

function HistoryRow({
  item,
  open,
  onToggle,
}: {
  item: SummaryItem;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useTranslations("statusSummary");
  const failed = item.status === "failed" || item.status === "skipped";
  const content = (
    <span className="flex flex-wrap items-center gap-2">
      <DualDate value={item.created_at} timestamp />
      {item.status === "done" && <HeadlinePill item={item} />}
      {item.arabic_style && item.arabic_style !== "msa" && (
        <span className="text-xs text-muted">{t(`arabicStyles.${item.arabic_style}`)}</span>
      )}
      {failed && (
        <span className="text-sm text-on-red">
          {t("failed")}
          {item.error_code && <> {t("failedCode", { code: item.error_code })}</>}
        </span>
      )}
    </span>
  );
  return (
    <li className="py-2">
      {item.status === "done" ? (
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          className="min-h-11 w-full cursor-pointer rounded-[var(--radius-ctl)] px-2 text-start hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {content}
        </button>
      ) : (
        <div className="min-h-11 px-2 py-2">{content}</div>
      )}
    </li>
  );
}

function Detail({ detail }: { detail: SummaryDetail }) {
  const t = useTranslations("statusSummary");
  const reviewId = useId();
  const project = useContext(PmoProjectContext)?.project;
  const source = (code: string) => (t.has(`sources.${code}`) ? t(`sources.${code}`) : code);
  // A decision's figure key (e.g. "contract.letters_overdue", "status.because.0") as a label:
  // the last named part that has one; null hides the line rather than show a raw key.
  const arabicLang = ARABIC_LANG[detail.arabic_style] ?? "ar";
  const figureLabel = (key: string): string | null => {
    const parts = key.split(".").filter((part) => part && !/^\d+$/.test(part));
    const known = parts.reverse().find((part) => t.has(`figureLabels.${part}`));
    return known ? t(`figureLabels.${known}`) : null;
  };
  return (
    <article className="space-y-4 border-t border-line pt-4" data-testid="status-summary-detail">
      <header className="hidden space-y-1 print:block" data-testid="status-summary-print-heading">
        {project?.name && <p className="text-sm">{project.name}</p>}
        <h2 className="font-display text-xl font-semibold">{t("printTitle")}</h2>
      </header>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <DualDate value={detail.finished_at ?? detail.created_at} timestamp />
          <HeadlinePill item={detail} />
        </p>
        <Button kind="ghost" onClick={() => window.print()} className="print:hidden">
          {t("print")}
        </Button>
      </div>
      {detail.needs_review && !detail.withheld && (
        <div
          role="note"
          aria-labelledby={reviewId}
          className="space-y-1 rounded-[var(--radius-ctl)] bg-tint-amber p-3 text-sm text-on-amber"
        >
          <p id={reviewId} className="font-semibold">
            {t("reviewTitle")}
          </p>
          <p>{t("reviewBody")}</p>
          {detail.unmatched.length > 0 && (
            <>
              <p className="font-semibold">{t("unmatched")}</p>
              <ul className="flex flex-wrap gap-2">
                {detail.unmatched.map((n) => (
                  <li key={n} dir="ltr" className="rounded-full border border-current px-2">
                    {n}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {detail.withheld && (
        <p
          role="note"
          className="rounded-[var(--radius-ctl)] bg-tint-grey p-3 text-sm text-on-grey"
        >
          {t("withheld")}
        </p>
      )}
      {detail.sections && (
        <div
          dir="ltr"
          aria-hidden="true"
          className="hidden grid-cols-2 gap-3 text-xs text-muted md:grid print:hidden"
        >
          <span>{t("english")}</span>
          <span dir="rtl" className="text-start">
            {t("arabic")} · {t(`arabicStyles.${detail.arabic_style ?? "msa"}`)}
          </span>
        </div>
      )}
      {detail.sections &&
        SECTIONS.map((key) => {
          const section = detail.sections?.[key];
          if (!section) return null;
          return (
            <section key={key} className="space-y-2">
              <h3 className="font-display text-base font-semibold">{t(`sections.${key}`)}</h3>
              <div dir="ltr" className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <p dir="ltr" lang="en" className="whitespace-pre-line text-start text-pretty">
                  {section.en}
                </p>
                <p
                  dir="rtl"
                  lang={arabicLang}
                  className="whitespace-pre-line text-start text-pretty"
                >
                  {section.ar}
                </p>
              </div>
            </section>
          );
        })}
      {detail.decisions.length > 0 && (
        <section className="space-y-2">
          <h3 className="font-display text-base font-semibold">{t("decisions")}</h3>
          <ul className="space-y-2">
            {detail.decisions.map((d, i) => {
              const label = figureLabel(d.figure);
              return (
                <li key={`${i}-${d.figure}`} className="space-y-1">
                  {label && (
                    <p className="text-xs text-muted">
                      {t("figure")}: {label}
                    </p>
                  )}
                  <div dir="ltr" className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    <p dir="ltr" lang="en" className="text-pretty">
                      {d.en}
                    </p>
                    <p dir="rtl" lang={arabicLang} className="text-pretty">
                      {d.ar}
                    </p>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {detail.freshness.length > 0 && (
        <section className="space-y-1">
          <h3 className="font-display text-base font-semibold">{t("freshness")}</h3>
          <ul className="text-sm text-muted">
            {detail.freshness.map((f, i) => (
              <li key={`${i}-${f.source}`}>
                <span>{source(f.source)}</span>
                {f.as_of && (
                  <>
                    {" · "}
                    {t("asOf")} <DualDate value={f.as_of} />
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
