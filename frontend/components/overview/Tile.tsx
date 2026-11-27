"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import { Link } from "@/i18n/navigation";

/**
 * One tile of the project dashboard: its title, the link to the screen behind it, and its
 * content; or "Not in your licence" (and no link) when the block's module is not licensed.
 */
export function Tile({
  name,
  title,
  href,
  screen,
  unavailable = false,
  wide = false,
  children,
}: {
  name: string;
  title: string;
  href: string;
  /** The screen's name, for the link ("View Schedule"). */
  screen: string;
  unavailable?: boolean;
  /** Spans both columns (the finish trend's chart, the data health table). */
  wide?: boolean;
  children?: React.ReactNode;
}) {
  const t = useTranslations("overview");
  const titleId = useId();
  return (
    <section
      data-testid="overview-tile"
      data-tile={name}
      aria-labelledby={titleId}
      className={`flex min-w-0 flex-col gap-3 rounded-sm border-t-[3px] border-t-lapis bg-surface p-4 ${
        wide ? "lg:col-span-2" : ""
      }`}
    >
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 id={titleId} className="font-display text-base font-medium">
          {title}
        </h3>
        {!unavailable && (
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
      {unavailable ? <NotLicensed /> : children}
    </section>
  );
}

/** "Not in your licence", for a tile or a card's figures. */
export function NotLicensed({ testId }: { testId?: string }) {
  const t = useTranslations("overview");
  return (
    <p data-testid={testId} className="text-sm text-muted">
      {t("notLicensed")}
    </p>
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
    <div data-testid={`count-${name}`} className="rounded-sm bg-page/60 px-3 py-2">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className={`font-display text-2xl font-medium tabular-nums ${tone}`}>{value}</dd>
    </div>
  );
}
