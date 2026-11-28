"use client";

import { useLocale, useTranslations } from "next-intl";

import type { EarnedValue } from "@/lib/pmo-api";

import { dualDateText } from "./DualDate";
import { Money } from "./Money";

/** An index (SPI, CPI) as the API rounded it: two places, Latin digits, left to right. */
function Ratio({ value }: { value: string }) {
  return (
    <span dir="ltr" className="tabular-nums">
      {value}
    </span>
  );
}

/**
 * PV, EV, AC, SPI and CPI on the latest update's data date, with the BAC and where it came
 * from; or the sentence that says why earned value is not shown. What the backend left out is
 * said in words in both cases. `hideTitle` keeps the heading for screen readers only (a
 * dashboard tile carries its own). `noCost` is for a reader who sees no cost (the backend sends
 * no money figures then): only SPI and its context are shown, no PV, EV, AC, CPI or BAC.
 */
export function EarnedValuePanel({
  ev,
  currency,
  hideTitle = false,
  headingAs: Heading = "h3",
  noCost = false,
}: {
  ev: EarnedValue;
  currency: string | null;
  hideTitle?: boolean;
  /** Leave out the money figures, CPI and BAC (a viewer's overview). */
  noCost?: boolean;
  /** The heading level: under a page's `<h1>` its own card says `h2`; in a dashboard tile `h3`. */
  headingAs?: "h2" | "h3";
}) {
  const t = useTranslations("pmo.ev");
  const codes = useTranslations("pmo.codes");
  const locale = useLocale() === "ar" ? "ar" : "en";
  // line counts (never amounts) by kind: "budget.<flag>" and "actual_cost.<flag>"
  let budgetLines = 0;
  let actualLines = 0;
  for (const [key, n] of Object.entries(ev.lines_left_out)) {
    if (key.startsWith("budget.")) budgetLines += n;
    else actualLines += n;
  }
  // Said whether or not earned value is shown: when it is not, they often explain why.
  const leftOut = [
    ev.activities_left_out > 0 && t("leftOut.activities", { count: ev.activities_left_out }),
    budgetLines > 0 && t("leftOut.budgetLines", { count: budgetLines }),
    actualLines > 0 && t("leftOut.actualLines", { count: actualLines }),
    ev.elements_left_out > 0 && t("leftOut.elements", { count: ev.elements_left_out }),
    ev.not_in_baseline > 0 && t("leftOut.notInBaseline", { count: ev.not_in_baseline }),
  ].filter((s): s is string => !!s);
  const figure = (key: "pv" | "ev" | "ac", value: string | null) => (
    <div>
      <dt className="text-muted">{t(key)}</dt>
      <dd data-testid={`ev-${key}`} className="font-medium">
        <Money amount={value} currency={currency} />
      </dd>
    </div>
  );

  return (
    <section
      data-testid="earned-value"
      aria-labelledby="pmo-ev-title"
      className="space-y-3 text-sm"
    >
      <Heading
        id="pmo-ev-title"
        className={hideTitle ? "sr-only" : "font-display text-lg font-semibold"}
      >
        {t("title")}
      </Heading>
      {!ev.shown ? (
        <>
          <p data-testid="ev-reason">{ev.reason ? codes(ev.reason) : t("intro")}</p>
          {ev.reason === "no_budget" && budgetLines > 0 && (
            <p data-testid="ev-budget-left-out">{t("noBudgetLeftOut")}</p>
          )}
        </>
      ) : (
        <>
          {ev.data_date && (
            <p className="text-muted">
              {t("dataDate", { date: dualDateText(ev.data_date, locale) })}
            </p>
          )}
          <dl className="grid gap-3 sm:grid-cols-3">
            {!noCost && figure("pv", ev.pv)}
            {!noCost && figure("ev", ev.ev)}
            {!noCost && figure("ac", ev.ac)}
            <div>
              <dt className="text-muted">{t("spi")}</dt>
              <dd data-testid="ev-spi" className="font-medium">
                {ev.spi !== null ? <Ratio value={ev.spi} /> : t("spiNone")}
              </dd>
            </div>
            {!noCost && (
              <div>
                <dt className="text-muted">{t("cpi")}</dt>
                <dd data-testid="ev-cpi" className="font-medium">
                  {ev.cpi !== null ? (
                    <Ratio value={ev.cpi} />
                  ) : ev.cpi_reason ? (
                    codes(ev.cpi_reason)
                  ) : null}
                </dd>
              </div>
            )}
            {!noCost && (
              <div>
                <dt className="text-muted">{t("bac")}</dt>
                <dd data-testid="ev-bac" className="font-medium">
                  <Money amount={ev.bac} currency={currency} />
                  {ev.bac_source && (
                    <span className="block text-xs font-normal text-muted">
                      {t(`bacSources.${ev.bac_source}`)}
                    </span>
                  )}
                </dd>
              </div>
            )}
          </dl>
        </>
      )}
      {leftOut.length > 0 && (
        <ul data-testid="ev-left-out" className="list-disc space-y-1 ps-5 text-muted">
          {leftOut.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
