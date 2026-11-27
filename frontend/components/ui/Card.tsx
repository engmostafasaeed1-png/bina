import type { HTMLAttributes } from "react";

/** The white bordered surface of the Dar look. Other attributes (`data-testid`, `id`) pass through. */
export function Card({ className = "", children, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={`rounded-[var(--radius-card)] border border-line bg-surface ${className}`}
      {...rest}
    >
      {children}
    </div>
  );
}
