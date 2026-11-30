"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  POLL_FAILURE_LIMIT,
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type MarketRunView,
  type MarketSignalView,
} from "@/lib/tenders-api";

import { Estimate, estimateUsd, useAiEstimate } from "./ai-parts";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;

/** A link only to a web page: anything but http(s) (javascript:, data:, ...) is shown as text. */
export function safeHref(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : null;
  } catch {
    return null;
  }
}

const hostOf = (url: string) => {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
};

/**
 * Current Saudi material prices the deep model found on the web
 * (`GET /rate-library/market-signals`), each with its source page and the day it was read. A
 * signal is always labelled "web source — not a benchmark": it never prices a BOQ item or
 * drives a flag. An editor refreshes them ("Refresh from web", `POST .../refresh`); the run is
 * polled while it goes, and the button shows its estimated cost
 * (`GET /rate-library/market-signals/estimate`). `tenderId` (optional) asks about that tender's
 * BOQ materials.
 */
export function WebSignals({
  canEdit,
  tenderId = null,
}: {
  canEdit: boolean;
  tenderId?: string | null;
}) {
  const t = useTranslations("tenders.deep.web");
  const tFailed = useTranslations("tenders.failed");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useTenderError();
  // The refresh costs the same for every tender: without one, the company-level estimate.
  const tenderUsd = useAiEstimate(canEdit ? tenderId : null);
  const [companyUsd, setCompanyUsd] = useState<string | null>(null);
  useEffect(() => {
    if (!canEdit || tenderId) return;
    let cancelled = false;
    tendersApi
      .getMarketSignalsEstimate()
      .then((e) => !cancelled && setCompanyUsd(estimateUsd(e?.kinds?.market_signals?.usd)))
      .catch(() => {}); // no estimate: the button shows none
    return () => {
      cancelled = true;
    };
  }, [canEdit, tenderId]);
  const usd = tenderId ? tenderUsd.market_signals : companyUsd;
  const [signals, setSignals] = useState<MarketSignalView[] | null>(null);
  const [run, setRun] = useState<MarketRunView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);
  const [failures, setFailures] = useState(0);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listMarketSignals()
      .then((view) => {
        if (cancelled || !view) return;
        setSignals(view.signals ?? []);
        setRun((started) => started ?? view.run);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const running = run !== null && RUN_RUNNING.includes(run.status);
  const stalled = failures >= POLL_FAILURE_LIMIT;
  useEffect(() => {
    if (!running || stalled) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const view = await tendersApi.listMarketSignals();
        if (cancelled) return;
        setSignals(view.signals ?? []);
        // The run just started is newer than an older read of the list.
        setRun((known) =>
          view.run && (!known || view.run.created_at >= known.created_at) ? view.run : known,
        );
        setFailures(0);
      } catch {
        if (!cancelled) setFailures((n) => n + 1);
      }
    }, RUN_POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [running, stalled, run, failures]);

  const refresh = async () => {
    setStarting(true);
    setError(null);
    try {
      setRun(await tendersApi.refreshMarketSignals(tenderId ?? undefined));
      setFailures(0);
    } catch (err) {
      setError(toNotice(err));
      // A run already going shows as such.
      tendersApi
        .listMarketSignals()
        .then((view) => view?.run && setRun(view.run))
        .catch(() => {});
    } finally {
      setStarting(false);
    }
  };

  const when = (value: string | null) => {
    if (!value) return "";
    try {
      return formatDualTimestamp(value, locale);
    } catch {
      return value;
    }
  };
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");

  const columns: Column<MarketSignalView>[] = [
    {
      key: "material",
      header: t("columns.material"),
      cell: (s) => <span dir="auto">{s.material}</span>,
    },
    {
      key: "price",
      header: t("columns.price"),
      cell: (s) => <span dir="auto">{s.price_text}</span>,
    },
    {
      key: "source",
      header: t("columns.source"),
      cell: (s) => {
        const href = safeHref(s.url);
        const text = s.title || hostOf(s.url);
        return (
          <span className="flex flex-col gap-1">
            {href ? (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="text-lapis underline"
                dir="auto"
                data-testid="signal-link"
              >
                {text}
              </a>
            ) : (
              <span dir="auto" className="text-muted">
                {text}
              </span>
            )}
            <span>
              <Pill tone="amber">{t("label")}</Pill>
            </span>
          </span>
        );
      },
    },
    {
      key: "retrieved",
      header: t("columns.retrieved"),
      cell: (s) => <DualDate value={s.retrieved_at} timestamp />,
    },
  ];

  return (
    <Card
      as="section"
      className="space-y-3 p-5"
      aria-labelledby="web-signals-heading"
      data-testid="web-signals"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-prose space-y-1">
          <h2 id="web-signals-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {canEdit && (
          <span className="flex flex-wrap items-center gap-2">
            <Button kind="ghost" onClick={refresh} disabled={running || starting}>
              {t("refresh")}
            </Button>
            <Estimate usd={usd} />
          </span>
        )}
      </div>
      <div role="status" className="text-sm">
        {run?.status === "queued" && <p>{t("queued")}</p>}
        {run?.status === "running" && <p>{t("running")}</p>}
        {run?.status === "done" && (
          <p className="text-muted">{t("done", { when: when(run.finished_at) })}</p>
        )}
        {run?.status === "failed" && <p className="text-on-red">{failure(run.error_code)}</p>}
      </div>
      {stalled && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
          <p>{t("stalled")}</p>
          <Button kind="ghost" onClick={() => setFailures(0)}>
            {t("checkAgain")}
          </Button>
        </div>
      )}
      {error && <Notice notice={error} />}
      {signals !== null &&
        (signals.length === 0 ? (
          <p className="text-sm text-muted">{t("none")}</p>
        ) : (
          <DataTable
            caption={t("caption")}
            columns={columns}
            rows={signals}
            rowKey={(s) => s.id}
            rowTestId="signal-row"
          />
        ))}
    </Card>
  );
}
