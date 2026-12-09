"use client";

import Image from "next/image";
import { useRef, useState, type KeyboardEvent } from "react";

const IMAGES = ["schedule", "contract", "deadlines", "tender", "escrow", "escalation"];

/** Tabbed product screenshots. Arrow keys, Home and End move between tabs (WAI-ARIA tabs). */
export function TourTabs({ tabs, note }: { tabs: { label: string; alt: string }[]; note: string }) {
  const [active, setActive] = useState(0);
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKey(e: KeyboardEvent<HTMLButtonElement>, i: number) {
    const rtl = document.documentElement.dir === "rtl";
    const forward = rtl ? "ArrowLeft" : "ArrowRight";
    const back = rtl ? "ArrowRight" : "ArrowLeft";
    let next: number | null = null;
    if (e.key === forward) next = (i + 1) % tabs.length;
    else if (e.key === back) next = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabs.length - 1;
    if (next === null) return;
    e.preventDefault();
    setActive(next);
    refs.current[next]?.focus();
  }

  return (
    <div>
      <div role="tablist" aria-orientation="horizontal" className="flex flex-wrap gap-2">
        {tabs.map((tab, i) => (
          <button
            key={tab.label}
            ref={(el) => {
              refs.current[i] = el;
            }}
            id={`tour-tab-${i}`}
            role="tab"
            type="button"
            aria-selected={i === active}
            aria-controls={`tour-panel-${i}`}
            tabIndex={i === active ? 0 : -1}
            onClick={() => setActive(i)}
            onKeyDown={(e) => onKey(e, i)}
            className={`min-h-11 rounded-full px-4 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
              i === active
                ? "bg-lapis text-white"
                : "border border-line bg-surface text-text hover:bg-surface-2"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {tabs.map((tab, i) => (
        <div
          key={tab.label}
          id={`tour-panel-${i}`}
          role="tabpanel"
          aria-labelledby={`tour-tab-${i}`}
          hidden={i !== active}
          className="mt-6"
        >
          <figure className="overflow-hidden rounded-[var(--radius-hero)] border border-line bg-surface shadow-[var(--shadow-hover)]">
            <Image
              src={`/welcome/${IMAGES[i]}.webp`}
              alt={tab.alt}
              width={1400}
              height={868}
              sizes="(min-width: 1200px) 1100px, 100vw"
              className="h-auto w-full"
              priority={i === 0}
            />
            <figcaption className="border-t border-line px-5 py-3 text-sm text-muted">
              {note}
            </figcaption>
          </figure>
        </div>
      ))}
    </div>
  );
}
