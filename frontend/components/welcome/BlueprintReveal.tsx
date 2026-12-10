"use client";

import Image from "next/image";
import { useEffect, useRef } from "react";

import { revealShare } from "./welcomeMotion";

export type BlueprintItem = { src: string; alt: string; step: string; title: string; body: string };

// Pictures that start as a blueprint (the photo drawn in white lines on blue, over a grid) and
// turn into the real site photo as they scroll into view. With "reduce motion" they show the
// photo straight away.
export function BlueprintReveal({ items }: { items: BlueprintItem[] }) {
  const list = useRef<HTMLOListElement>(null);

  useEffect(() => {
    const el = list.current;
    if (!el) return;
    const figures = Array.from(el.querySelectorAll<HTMLElement>("[data-bp]"));
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      figures.forEach((f) => f.style.setProperty("--r", "1"));
      return;
    }
    let ticking = false;
    const frame = () => {
      ticking = false;
      for (const f of figures) {
        const r = f.getBoundingClientRect();
        f.style.setProperty("--r", revealShare(r.top, innerHeight).toFixed(3));
      }
    };
    const onScroll = () => {
      if (!ticking) {
        ticking = true;
        requestAnimationFrame(frame);
      }
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", frame);
    frame();
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", frame);
    };
  }, []);

  return (
    <ol ref={list} className="mt-12 grid gap-6 md:grid-cols-3">
      {items.map((it) => (
        <li key={it.src}>
          <figure>
            <div data-bp className="w-bp" style={{ "--r": 0 } as React.CSSProperties}>
              <Image
                src={it.src}
                alt=""
                fill
                sizes="(min-width: 768px) 33vw, 100vw"
                className="w-bp-lines object-cover"
              />
              <span aria-hidden="true" className="w-bp-tint" />
              <span aria-hidden="true" className="w-bp-grid" />
              <Image
                src={it.src}
                alt={it.alt}
                fill
                sizes="(min-width: 768px) 33vw, 100vw"
                className="w-bp-photo object-cover"
              />
              <span aria-hidden="true" className="w-bp-edge" />
              <span className="w-bp-step">{it.step}</span>
            </div>
            <figcaption className="mt-4">
              <span className="block font-display text-lg font-medium">{it.title}</span>
              <span className="mt-1 block text-sm leading-relaxed text-white/70">{it.body}</span>
            </figcaption>
          </figure>
        </li>
      ))}
    </ol>
  );
}
