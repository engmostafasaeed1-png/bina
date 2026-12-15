"use client";

import Image from "next/image";
import { useEffect, useRef, useState } from "react";

import { useTabKeys } from "./useTabs";

const IMAGES = [
  "portfolio",
  "schedule",
  "contract",
  "deadlines",
  "tender",
  "tender-agent",
  "escrow",
  "escalation",
  "arabic",
];
const STEP_MS = 6500;

type Tab = { label: string; caption: string; alt: string };

/** Product tour: tabbed screenshots in a browser frame. Advances on its own while in view
 *  (with a progress line on the active tab) until the visitor picks a tab or pauses it. */
export function TourTabs({
  tabs,
  badge,
  play,
  pause,
  zoom,
}: {
  tabs: Tab[];
  badge: string;
  play: string;
  pause: string;
  zoom: string;
}) {
  const [active, setActive] = useState(0);
  const [auto, setAuto] = useState(true);
  const [inView, setInView] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const { onKeyDown, setRef } = useTabKeys(tabs.length, (i) => {
    setAuto(false);
    setActive(i);
  });

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) setAuto(false);
    const el = box.current;
    if (!el || !("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver((en) => setInView(en[0]?.isIntersecting ?? false), {
      threshold: 0.35,
    });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  const running = auto && inView;
  useEffect(() => {
    if (!running) return;
    const id = window.setTimeout(() => setActive((a) => (a + 1) % tabs.length), STEP_MS);
    return () => window.clearTimeout(id);
  }, [running, active, tabs.length]);

  return (
    <div
      ref={box}
      className={`w-tour grid gap-4 ${running ? "auto" : ""}`}
      style={{ ["--tour-ms" as string]: `${STEP_MS}ms` }}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="inline-flex items-center gap-2 rounded-full bg-tint-green px-3 py-1 text-sm font-semibold text-on-green">
          <span className="w-live-dot size-2 rounded-full bg-green" aria-hidden="true" />
          {badge}
        </span>
        <button
          type="button"
          aria-pressed={!auto}
          onClick={() => setAuto((a) => !a)}
          className="min-h-11 rounded-[var(--radius-ctl)] border border-line bg-surface px-4 text-sm text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {auto ? pause : play}
        </button>
      </div>

      <div
        role="tablist"
        aria-orientation="horizontal"
        className="-mx-1 flex gap-2 overflow-x-auto px-1 pb-1 [scrollbar-width:none]"
      >
        {tabs.map((tab, i) => (
          <button
            key={tab.label}
            ref={setRef(i)}
            id={`tour-tab-${i}`}
            role="tab"
            type="button"
            aria-selected={i === active}
            aria-controls={`tour-panel-${i}`}
            tabIndex={i === active ? 0 : -1}
            onClick={() => {
              setAuto(false);
              setActive(i);
            }}
            onKeyDown={(e) => onKeyDown(e, i)}
            className={`relative min-h-11 shrink-0 overflow-hidden rounded-[var(--radius-ctl)] px-4 text-sm font-medium whitespace-nowrap focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
              i === active
                ? "bg-lapis text-white"
                : "border border-line bg-surface text-muted hover:text-text"
            }`}
          >
            {tab.label}
            <i className="w-tour-prog" aria-hidden="true" />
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
        >
          <figure className="w-shot-in overflow-hidden rounded-[var(--radius-hero)] border border-line bg-surface shadow-[0_24px_60px_rgb(15_36_48/0.16)]">
            <div
              className="flex items-center gap-1.5 border-b border-line bg-surface-2 px-4 py-2.5"
              aria-hidden="true"
            >
              <i className="size-2.5 rounded-full bg-[#ff6b5e]" />
              <i className="size-2.5 rounded-full bg-[#ffbd2e]" />
              <i className="size-2.5 rounded-full bg-[#28c940]" />
              <span className="ms-3 text-xs font-medium text-muted" dir="ltr">
                ProjectPulse 3D AI · {tab.label}
              </span>
            </div>
            <a
              href={`/welcome/${IMAGES[i]}.webp`}
              target="_blank"
              rel="noopener"
              className="block focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-lapis"
            >
              <Image
                src={`/welcome/${IMAGES[i]}.webp`}
                alt={tab.alt}
                width={1400}
                height={868}
                sizes="(min-width: 1200px) 1100px, 100vw"
                className="h-auto w-full"
                priority={i === 0}
              />
              <span className="sr-only">{zoom}</span>
            </a>
          </figure>
          <p className="mt-4 text-center text-muted">{tab.caption}</p>
        </div>
      ))}
    </div>
  );
}
