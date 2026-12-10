"use client";

import { useEffect, useRef, useState } from "react";

// A number that counts up from zero the first time it scrolls into view. The final value is in
// the page from the start (for search engines, screen readers and "reduce motion"); only the
// visible digits animate.
export function CountUp({
  value,
  decimals = 0,
  locale,
}: {
  value: number;
  decimals?: number;
  locale: string;
}) {
  const fmt = (n: number) =>
    n.toLocaleString(locale === "ar" ? "ar-SA" : "en-GB", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  const [shown, setShown] = useState(() => fmt(value));
  const el = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const node = el.current;
    if (!node || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    if (!("IntersectionObserver" in window)) return;
    let raf = 0;
    const start = (from: number) => {
      const t0 = performance.now();
      const tick = (now: number) => {
        const k = Math.min(1, (now - t0) / 1400);
        const eased = 1 - Math.pow(1 - k, 3);
        setShown(fmt(from + (value - from) * eased));
        if (k < 1) raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    };
    const r = node.getBoundingClientRect();
    if (r.top < innerHeight && r.bottom > 0) return; // already on screen at load: leave it
    setShown(fmt(0));
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) {
          io.disconnect();
          start(0);
        }
      },
      { threshold: 0.6 },
    );
    io.observe(node);
    return () => {
      io.disconnect();
      cancelAnimationFrame(raf);
    };
    // fmt only depends on locale and decimals
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, decimals, locale]);

  return (
    <span ref={el} className="tabular-nums">
      <span aria-hidden="true">{shown}</span>
      <span className="sr-only">{fmt(value)}</span>
    </span>
  );
}
