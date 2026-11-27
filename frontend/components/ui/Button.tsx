import type { ButtonHTMLAttributes } from "react";

type Kind = "brass" | "ghost" | "dark";

const KIND: Record<Kind, string> = {
  brass: "bg-[linear-gradient(135deg,#d8b055,#c79a3b)] text-ink font-semibold",
  ghost: "border border-line bg-surface text-text hover:bg-surface-2",
  dark: "bg-nav text-white",
};

/** The classes of a button of this kind, for a link or other element that must look like one. */
export function buttonClass(kind: Kind, extra = ""): string {
  return `inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-[var(--radius-ctl)] px-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:cursor-not-allowed disabled:opacity-50 ${KIND[kind]} ${extra}`.trim();
}

export function Button({
  kind,
  className = "",
  type = "button",
  ...rest
}: { kind: Kind } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type={type}
      className={buttonClass(kind, className)}
      {...rest}
    />
  );
}
