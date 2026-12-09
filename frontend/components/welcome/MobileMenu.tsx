"use client";

import { useEffect, useState } from "react";

/** The section links on phones and tablets: a button that opens a panel under the header.
 *  Closes on Escape or when a link is chosen. */
export function MobileMenu({
  links,
  label,
  open: openLabel,
  close: closeLabel,
}: {
  links: [string, string][];
  label: string;
  open: string;
  close: string;
}) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <div className="lg:hidden">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="w-mobile-nav"
        aria-label={open ? closeLabel : openLabel}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex size-11 items-center justify-center rounded-[var(--radius-ctl)] border border-line bg-surface text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          className="size-5"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        >
          {open ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
        </svg>
      </button>
      <nav
        id="w-mobile-nav"
        aria-label={label}
        hidden={!open}
        className="absolute inset-x-0 top-full border-b border-line bg-surface shadow-[0_16px_30px_rgb(15_36_48/0.15)]"
      >
        <ul className="mx-auto grid max-w-6xl gap-1 px-4 py-3 sm:px-6">
          {links.map(([id, text]) => (
            <li key={id}>
              <a
                href={`#${id}`}
                onClick={() => setOpen(false)}
                className="flex min-h-11 items-center rounded-[var(--radius-ctl)] px-3 text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
              >
                {text}
              </a>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
