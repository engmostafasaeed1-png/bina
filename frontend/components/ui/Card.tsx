import type { HTMLAttributes } from "react";

/**
 * The white bordered surface of the Dar look. `as="section"` makes a named region (with
 * `aria-labelledby` pointing at its heading); `as="li"` a list item. Other attributes
 * (`data-testid`, `id`, `aria-label`) pass through.
 */
export function Card({
  as: Tag = "div",
  className = "",
  children,
  ...rest
}: { as?: "div" | "section" | "li" } & HTMLAttributes<HTMLElement>) {
  return (
    <Tag
      className={`rounded-[var(--radius-card)] border border-line bg-surface ${className}`}
      {...rest}
    >
      {children}
    </Tag>
  );
}
