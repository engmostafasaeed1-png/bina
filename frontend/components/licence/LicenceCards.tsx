"use client";

import { useTranslations } from "next-intl";

import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import type { LicenceStatusView, SeatsView } from "@/lib/licence-api";
import { summariseLicence } from "@/lib/summaries/licence";

const SOON = 30;

/** Seats used and free, days left and modules on: four figures, none of them a filter. */
export function LicenceCards({
  licence,
  seats,
  today,
}: {
  licence: LicenceStatusView;
  seats: SeatsView;
  today: string;
}) {
  const t = useTranslations("summary.licence");
  const tAdmin = useTranslations("licence.admin");
  const { used, free, daysLeft, modulesOn } = summariseLicence(licence, seats, today);
  const ended = daysLeft !== null && daysLeft < 0;
  const cards: SummaryCard[] = [
    { key: "used", label: t("used"), value: used, tone: "lapis" },
    { key: "free", label: t("free"), value: free, tone: free > 0 ? "green" : "amber" },
    {
      key: "daysLeft",
      label: t("daysLeft"),
      value: daysLeft === null ? "—" : Math.max(0, daysLeft),
      tone: daysLeft === null ? "grey" : ended ? "red" : daysLeft <= SOON ? "amber" : "green",
      hint: ended ? t("ended") : undefined,
    },
    { key: "modules", label: t("modules"), value: modulesOn, tone: "lapis" },
  ];
  return <SummaryStrip cards={cards} label={tAdmin("cardsLabel")} />;
}
