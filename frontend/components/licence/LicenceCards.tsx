"use client";

import { useTranslations } from "next-intl";

import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import type { LicenceStatusView, SeatsView } from "@/lib/licence-api";
import { summariseLicence } from "@/lib/summaries/licence";

const SOON = 30;

/** Seats used and free, days left and modules on: four figures, none of them a filter. */
export function LicenceCards({ licence, seats }: { licence: LicenceStatusView; seats: SeatsView }) {
  const t = useTranslations("summary.licence");
  const tAdmin = useTranslations("licence.admin");
  const tc = useTranslations("charts.titles");
  const { used, free, daysLeft, modulesOn } = summariseLicence(licence, seats);
  const ended = daysLeft !== null && daysLeft < 0;
  const cards: SummaryCard[] = [
    { key: "used", label: t("used"), value: used, tone: "lapis" },
    { key: "free", label: t("free"), value: free, tone: free > 0 ? "green" : "amber" },
    {
      key: "daysLeft",
      label: t("daysLeft"),
      value: daysLeft === null ? "—" : Math.max(0, daysLeft),
      tone: daysLeft === null ? "grey" : ended ? "red" : daysLeft <= SOON ? "amber" : "green",
      hint: ended ? t("ended") : daysLeft === 0 ? t("endsToday") : undefined,
    },
    { key: "modules", label: t("modules"), value: modulesOn, tone: "lapis" },
  ];
  return (
    <SummaryStrip
      cards={cards}
      label={tAdmin("cardsLabel")}
      charts={{ screen: "licence", title: tc("seats"), exclude: ["daysLeft", "modules"] }}
    />
  );
}
