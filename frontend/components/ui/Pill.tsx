import type { ReactNode } from "react";

import type { Tone } from "@/lib/status";

const TONE: Record<Tone, string> = {
  red: "bg-tint-red text-on-red",
  amber: "bg-tint-amber text-on-amber",
  green: "bg-tint-green text-on-green",
  lapis: "bg-tint-lapis text-on-lapis",
  grey: "bg-tint-grey text-on-grey",
};

export function Pill({
  tone,
  children,
  "data-testid": testId,
}: {
  tone: Tone;
  children: ReactNode;
  "data-testid"?: string;
}) {
  return (
    <span
      data-testid={testId}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${TONE[tone]}`}
    >
      {children}
    </span>
  );
}
