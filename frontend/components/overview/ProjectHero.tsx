"use client";

import { useTranslations } from "next-intl";

import { Hero } from "@/components/ui/Hero";
import { Pill } from "@/components/ui/Pill";
import type { ProjectOverview } from "@/lib/overview-api";
import {
  cpiOf,
  scheduleStatus,
  spiOf,
  theirNotices,
  waitingTotal,
} from "@/lib/project-overview";
import { isUnavailable } from "@/lib/overview-api";

/**
 * The project's banner: its name, our role and whether the schedule is behind, with the four
 * figures that matter first. A figure whose block the caller does not get is left out; a value
 * the project does not have yet shows as a dash, never as 0.
 */
export function ProjectHero({
  view,
  code,
}: {
  view: ProjectOverview;
  /** The project's code, when the project list has it. */
  code?: string | null;
}) {
  const t = useTranslations("projectOverview");
  const tp = useTranslations("pmo.roles");
  const ts = useTranslations("scheduleStatus");
  const status = scheduleStatus(view);
  const spi = spiOf(view);
  const cpi = cpiOf(view);
  const notices = theirNotices(view);
  const waiting = waitingTotal(view);
  const dash = t("none");

  const figures: { label: string; value: string }[] = [];
  if (!isUnavailable(view.earned_value)) {
    figures.push({ label: t("figures.spi"), value: spi ?? dash });
  }
  if (!isUnavailable(view.cost) && !isUnavailable(view.earned_value)) {
    figures.push({ label: t("figures.cpi"), value: cpi ?? dash });
  }
  if (notices !== null) figures.push({ label: t("figures.theirs"), value: String(notices) });
  if (waiting !== null) figures.push({ label: t("figures.waiting"), value: String(waiting) });

  const description = [code, tp(view.contract_role)].filter(Boolean).join(t("figure.sep"));

  return (
    <Hero
      title={view.name}
      tags={
        <>
          <Pill tone="lapis">{t(`roles.${view.contract_role}`)}</Pill>
          {status.tone && status.wordsKey && (
            <Pill tone={status.tone} data-testid="schedule-status">
              {/* standing alone, the words start with a capital ("On time"); a block for ::first-letter */}
              <span className="inline-block first-letter:uppercase">
                {ts(status.wordsKey, { days: status.days ?? 0 })}
              </span>
            </Pill>
          )}
        </>
      }
      description={description}
      figures={figures}
    />
  );
}
