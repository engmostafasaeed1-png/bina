"use client";

import { useEffect, useRef } from "react";

import { clamp01, scrollShare } from "./welcomeMotion";

// A tower crane down the page edge that stands in for the scroll bar on wide screens with a
// mouse: the hook and its yellow load sit where you are on the page. Drag the load, or click the
// mast, to move. Phones, tablets and touch screens keep their own scroll bar (see welcome.css).
// It is hidden from screen readers: the page scrolls the usual ways too.
export function CraneScroll() {
  const root = useRef<HTMLDivElement>(null);
  const mast = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    let ticking = false;
    const frame = () => {
      ticking = false;
      const d = document.documentElement;
      el.style.setProperty("--p", String(scrollShare(window.scrollY, d.scrollHeight, innerHeight)));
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

  /** Scroll so the hook sits at this point on the mast. */
  function scrollToPoint(clientY: number, smooth: boolean) {
    const m = mast.current;
    if (!m) return;
    const r = m.getBoundingClientRect();
    const share = clamp01((clientY - r.top) / r.height);
    const d = document.documentElement;
    window.scrollTo({
      top: share * (d.scrollHeight - innerHeight),
      behavior: smooth ? "smooth" : "instant",
    });
  }

  return (
    <div ref={root} aria-hidden="true" className="w-crane">
      <svg className="w-crane-jib" viewBox="0 0 64 30" fill="none">
        <path d="M2 20H62M40 20V4L2 20M40 4L62 20M2 20V27H12V20" />
        <rect x="34" y="20" width="12" height="7" rx="1" />
      </svg>
      <div ref={mast} className="w-crane-mast" onClick={(e) => scrollToPoint(e.clientY, true)} />
      <div className="w-crane-cable" />
      <div
        className="w-crane-load"
        onPointerDown={(e) => {
          e.preventDefault();
          e.currentTarget.setPointerCapture(e.pointerId);
          root.current?.classList.add("dragging");
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) scrollToPoint(e.clientY, false);
        }}
        onPointerUp={(e) => {
          e.currentTarget.releasePointerCapture(e.pointerId);
          root.current?.classList.remove("dragging");
        }}
      >
        <svg viewBox="0 0 24 30" fill="none">
          <path className="w-crane-hookline" d="M12 0V8M6 8L12 3L18 8" />
          <rect x="2" y="8" width="20" height="20" rx="2" />
          <path className="w-crane-stripe" d="M2 14H22M2 20H22" />
        </svg>
      </div>
    </div>
  );
}
