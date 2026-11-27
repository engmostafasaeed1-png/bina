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
}: {
  label: string;
  value: ReactNode;
  dot: Tone;
  hint?: string;
  href?: string;
}) {
  const body = (
    <>
      <div className="text-sm text-muted">{label}</div>
      <div className="font-display mt-2 text-3xl font-semibold leading-tight tabular-nums">{value}</div>
      <div className="mt-1 flex items-center gap-1.5 text-xs text-muted">
        <span aria-hidden="true" className={`inline-block size-2 flex-none rounded-full ${TONE_DOT[dot]}`} />
        {hint}
      </div>
    </>
  );
  const hover =
    "transition duration-150 hover:-translate-y-0.5 hover:shadow-[var(--shadow-hover)] motion-reduce:transition-none motion-reduce:hover:translate-y-0";
  if (href) {
    return (
      <Link
        href={href}
        className={`block min-h-11 rounded-[var(--radius-card)] border border-line bg-surface p-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${hover}`}
      >
        {body}
      </Link>
    );
  }
  return <Card className={`p-4 ${hover}`}>{body}</Card>;
}
