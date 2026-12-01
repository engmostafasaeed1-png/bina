"use client";

import { useLocale, useTranslations } from "next-intl";

import { Pill } from "@/components/ui/Pill";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  AI_JOBS,
  decimalInput,
  TOOLS_EVAL_JOB,
  type Provider,
  type ProviderResult,
} from "@/lib/platform-api";

const JOBS: readonly string[] = AI_JOBS;

/** What a result counts for: a pass or a fail, or nothing when it is out of date. */
function verdict(r: ProviderResult): "passed" | "notPassed" | "outdated" {
  if (!r.current) return "outdated";
  return r.passed ? "passed" : "notPassed";
}

const TONE = { passed: "green", notPassed: "red", outdated: "grey" } as const;

/**
 * The latest accuracy result of each job on a provider: the verdict in words (a pill whose
 * colour only repeats them), the score and the date, the reminder that the tests are small, and
 * that the test runs are not counted in token use.
 */
export function AccuracyResults({ provider }: { provider: Provider }) {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  if (provider.results.length === 0) {
    return (
      <p className="text-muted">
        {provider.kind === "claude" ? t("accuracy.claudeNone") : t("accuracy.none")}
      </p>
    );
  }
  const percent = new Intl.NumberFormat(`${locale}-u-nu-latn`, {
    style: "percent",
    maximumFractionDigits: 1,
  });
  const outdated = provider.results.some((r) => !r.current);
  return (
    <div className="space-y-1">
      <ul aria-label={t("accuracy.listLabel", { name: provider.name })} className="space-y-1">
        {provider.results.map((r) => {
          const v = verdict(r);
          return (
            <li key={r.job} className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span>
                {JOBS.includes(r.job)
                  ? t(`jobs.${r.job}`)
                  : r.job === TOOLS_EVAL_JOB
                    ? t("accuracy.toolsJob")
                    : r.job}
              </span>
              <Pill tone={TONE[v]}>{t(`accuracy.${v}`)}</Pill>
              <span className="tabular-nums">{percent.format(decimalInput(r.score))}</span>
              <span className="text-xs text-muted">
                {t("accuracy.on", { date: formatDualTimestamp(r.ran_at, locale) })}
              </span>
            </li>
          );
        })}
      </ul>
      {outdated && <p className="text-xs text-muted">{t("accuracy.outdatedHint")}</p>}
      <p className="text-xs text-muted">{t("accuracy.note")}</p>
      <p className="text-xs text-muted">{t("accuracy.notInUsage")}</p>
    </div>
  );
}
