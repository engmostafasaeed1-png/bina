import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";

import { NavLink } from "@/components/ui/NavLink";

type Accent = "lapis" | "brass" | "teal";

const ACCENT: Record<Accent, { border: string; chip: string; figure: string }> = {
  lapis: { border: "border-s-lapis", chip: "bg-lapis/10 text-on-lapis", figure: "text-on-lapis" },
  brass: { border: "border-s-brass", chip: "bg-brass/15 text-on-amber", figure: "text-on-amber" },
  teal: { border: "border-s-teal", chip: "bg-teal/10 text-on-teal", figure: "text-on-teal" },
};

export function ToolTile({
  href,
  icon,
  label,
  description,
  figure,
  accent,
}: {
  href: string;
  icon: ReactNode;
  label: string;
  description: string;
  figure?: string;
  accent: Accent;
}) {
  const a = ACCENT[accent];
  return (
    <NavLink
      href={href}
      className={`flex min-h-11 items-start gap-3 rounded-[var(--radius-card)] border border-s-4 border-line bg-surface p-4 transition duration-150 hover:-translate-y-0.5 hover:shadow-[var(--shadow-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${a.border}`}
    >
      <span
        aria-hidden="true"
        className={`flex size-11 flex-none items-center justify-center rounded-[var(--radius-ctl)] ${a.chip}`}
      >
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="font-display block font-semibold">{label}</span>
        <span className="block text-sm text-muted">{description}</span>
        {figure ? (
          <span data-testid="tile-figure" className={`mt-1 block text-sm font-medium ${a.figure}`}>
            {figure}
          </span>
        ) : null}
      </span>
      <ChevronRight
        aria-hidden="true"
        className="mt-1 size-5 flex-none text-muted rtl:-scale-x-100"
      />
    </NavLink>
  );
}
