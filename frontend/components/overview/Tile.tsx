"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import { Card } from "@/components/ui/Card";
import { Link } from "@/i18n/navigation";

/**
 * One tile of the project dashboard: its title, the link to the screen behind it, and its
 * content. A block the reader may not see (not licensed, or not permitted) has no tile at all:
 * the dashboard leaves it out. With no `href` (the screen behind it is not open to the reader,
 * as Cost for a viewer) the tile has no link.
 */
export function Tile({
  name,
  title,
  href,
  screen,
  wide = false,
  children,
}: {
  name: string;
  title: string;
  href?: string;
  /** The screen's name, for the link ("View Schedule"). */
  screen: string;
  /** Spans both columns (the finish trend's chart, the data health table). */
  wide?: boolean;
  children?: React.ReactNode;
}) {
  const t = useTranslations("overview");
  const titleId = useId();
  return (
    <Card
      as="section"
      data-testid="overview-tile"
      data-tile={name}
      aria-labelledby={titleId}
      className={`flex min-w-0 flex-col gap-3 border-t-[3px] border-t-lapis p-4 ${
        wide ? "lg:col-span-2" : ""
      }`}
    >
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 id={titleId} className="font-display text-base font-medium">
          {title}
        </h3>
        {href && (
          <Link
            data-testid="tile-link"
            href={href}
            className="text-sm font-medium text-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
          >
            {t("view", { screen })}{" "}
            <span aria-hidden="true" className="inline-block rtl:-scale-x-100">
              →
            </span>
          </Link>
        )}
      </header>
      {children}
    </Card>
  );
}

/** A count with its label, as the tiles show them; `alert` colours a count above 0. */
export function Stat({
  name,
  label,
  value,
  alert,
}: {
  name: string;
  label: string;
  value: number;
  alert?: "urgent" | "soon";
}) {
  const tone =
    alert && value > 0 ? (alert === "urgent" ? "text-on-red" : "text-on-amber") : "text-text";
  return (
    <div data-testid={`count-${name}`} className="rounded-[var(--radius-ctl)] bg-page/60 px-3 py-2">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className={`font-display text-2xl font-medium tabular-nums ${tone}`}>{value}</dd>
    </div>
  );
}
