import type { HTMLAttributes } from "react";

/**
 * The white bordered surface of the Dar look. `as="section"` makes a named region (with
 * `aria-labelledby` pointing at its heading); `as="li"` a list item; `as="article"`, `"form"`
 * or `"details"` keep those elements' meaning. Other attributes (`data-testid`, `id`,
 * `aria-label`, handlers) pass through.
 */
export function Card({
  as: Tag = "div",
  className = "",
  children,
  ...rest
}: {
  as?: "div" | "section" | "li" | "article" | "form" | "details";
} & HTMLAttributes<HTMLElement>) {
  return (
    <Tag
      className={`rounded-[var(--radius-card)] border border-line bg-surface ${className}`}
      {...rest}
    >
      {children}
    </Tag>
  );
}
