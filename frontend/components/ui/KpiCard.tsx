import type { ReactNode } from "react";

import { Link } from "@/i18n/navigation";
import { TONE_DOT, type Tone } from "@/lib/status";

import { Card } from "./Card";

export function KpiCard({
  label,
  value,
  dot,
  hint,
  href,
  onClick,
  pressed,
}: {
  label: string;
  value: ReactNode;
  dot: Tone;
  hint?: string;
  href?: string;
  /** Makes the card a toggle button (a filter); `pressed` says whether it is on. */
  onClick?: () => void;
  pressed?: boolean;
}) {
  const body = (
    <>
      <div className="text-sm text-muted">{label}</div>
      {/* A figure such as "SAR 444.8K" keeps a no-break space, so it cannot wrap; on a narrow
          card it overflowed and was clipped. Size it to the card's own width (each card is an
          @container) instead. */}
      <div className="font-display mt-2 text-xl font-semibold leading-tight tabular-nums @[9.5rem]:text-2xl @[12rem]:text-3xl">
        {value}
      </div>
      <div className="mt-1 flex items-center gap-1.5 text-xs text-muted">
        <span
          aria-hidden="true"
          className={`inline-block size-2 flex-none rounded-full ${TONE_DOT[dot]}`}
        />
        {hint}
      </div>
    </>
  );
  const hover =
    "transition duration-150 hover:-translate-y-0.5 hover:shadow-[var(--shadow-hover)] motion-reduce:transition-none motion-reduce:hover:translate-y-0";
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        aria-pressed={pressed === undefined ? undefined : pressed}
        className={`@container block min-h-11 w-full cursor-pointer rounded-[var(--radius-card)] border bg-surface p-4 text-start focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
          pressed ? "border-lapis ring-1 ring-lapis" : "border-line"
        } ${hover}`}
      >
        {body}
      </button>
    );
  }
  if (href) {
    return (
      <Link
        href={href}
        className={`@container block min-h-11 rounded-[var(--radius-card)] border border-line bg-surface p-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${hover}`}
      >
        {body}
      </Link>
    );
  }
  return <Card className="@container p-4">{body}</Card>;
}
