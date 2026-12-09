"use client";

import Image from "next/image";
import { useState } from "react";

import { useTabKeys } from "./useTabs";

type Item = { title: string; body: string; isNew?: boolean };
type Group = {
  key: string;
  title: string;
  lead: string;
  image: string;
  alt: string;
  items: Item[];
};

const ICONS: Record<string, string> = {
  controls: "M4 6h10M4 12h16M4 18h7M17 4v4M20 16v4",
  contracts: "M7 3h7l4 4v6M7 3v18h6M14 3v4h4M17 15v3l2 1M17 21a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  tenders: "M12 3v18M5 7h14M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0zM8 21h8",
  finance: "M4 5h16v14H4zM12 9v6M9 12h6M4 19v2M20 19v2",
  ai: "M4 5h16v11H9l-5 4zM8 9h8M8 12h5",
  platform: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4",
};

export function GroupIcon({ k, className = "size-6" }: { k: string; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={ICONS[k] ?? ICONS.controls} />
    </svg>
  );
}

/** All modules, grouped in six areas. A vertical tab list on wide screens (horizontal on
 *  phones); each panel shows a screen of that area and every module in it. */
export function ModuleExplorer({ groups, newLabel }: { groups: Group[]; newLabel: string }) {
  const [active, setActive] = useState(0);
  const { onKeyDown, setRef } = useTabKeys(groups.length, setActive);

  return (
    <div className="grid gap-6 lg:grid-cols-[280px_1fr]">
      <div
        role="tablist"
        aria-orientation="vertical"
        className="-mx-1 flex gap-2 overflow-x-auto px-1 pb-1 [scrollbar-width:none] lg:mx-0 lg:flex-col lg:overflow-visible lg:px-0"
      >
        {groups.map((g, i) => (
          <button
            key={g.key}
            ref={setRef(i)}
            id={`mod-tab-${g.key}`}
            role="tab"
            type="button"
            aria-selected={i === active}
            aria-controls={`mod-panel-${g.key}`}
            tabIndex={i === active ? 0 : -1}
            onClick={() => setActive(i)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                const n = (i + (e.key === "ArrowDown" ? 1 : -1) + groups.length) % groups.length;
                setActive(n);
                (e.currentTarget.parentElement?.children[n] as HTMLElement | undefined)?.focus();
                return;
              }
              onKeyDown(e, i);
            }}
            className={`flex min-h-12 shrink-0 items-center gap-3 rounded-[var(--radius-card)] px-4 py-3 text-start text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis lg:w-full ${
              i === active
                ? "bg-nav text-white shadow-[0_12px_30px_rgb(15_36_48/0.25)]"
                : "border border-line bg-surface text-text hover:bg-surface-2"
            }`}
          >
            <span
              className={`inline-flex size-9 shrink-0 items-center justify-center rounded-[10px] ${
                i === active ? "bg-white/10 text-[#ffc400]" : "bg-tint-lapis text-on-lapis"
              }`}
            >
              <GroupIcon k={g.key} className="size-5" />
            </span>
            <span className="whitespace-nowrap lg:whitespace-normal">{g.title}</span>
            <span
              className={`ms-auto hidden rounded-full px-2 text-xs lg:inline ${i === active ? "bg-white/15" : "bg-surface-2 text-muted"}`}
            >
              {g.items.length}
            </span>
          </button>
        ))}
      </div>

      {groups.map((g, i) => (
        <div
          key={g.key}
          id={`mod-panel-${g.key}`}
          role="tabpanel"
          aria-labelledby={`mod-tab-${g.key}`}
          hidden={i !== active}
          className="w-shot-in overflow-hidden rounded-[var(--radius-hero)] border border-line bg-surface"
        >
          <div className="relative aspect-[16/7] overflow-hidden border-b border-line bg-surface-2">
            <Image
              src={`/welcome/${g.image}.webp`}
              alt={g.alt}
              width={1400}
              height={868}
              sizes="(min-width: 1024px) 800px, 100vw"
              className="h-full w-full object-cover object-top"
            />
            <div
              aria-hidden="true"
              className="absolute inset-0 bg-[linear-gradient(180deg,transparent_45%,rgb(10_26_34/0.75))]"
            />
            <div className="absolute inset-x-0 bottom-0 p-5 text-white sm:p-6">
              <h3 className="font-display text-2xl font-medium">{g.title}</h3>
              <p className="mt-1 max-w-xl text-sm text-white/85">{g.lead}</p>
            </div>
          </div>
          <ul className="grid gap-x-6 gap-y-5 p-5 sm:grid-cols-2 sm:p-6">
            {g.items.map((it) => (
              <li key={it.title} className="flex gap-3">
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  className="mt-0.5 size-5 shrink-0 text-teal"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                >
                  <path d="M5 12.5l4.5 4.5L19 7.5" />
                </svg>
                <div>
                  <p className="flex flex-wrap items-center gap-2 font-medium">
                    {it.title}
                    {it.isNew ? (
                      <span className="rounded-full bg-tint-green px-2 py-0.5 text-xs font-medium text-on-green">
                        {newLabel}
                      </span>
                    ) : null}
                  </p>
                  <p className="mt-1 text-sm leading-relaxed text-muted">{it.body}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
