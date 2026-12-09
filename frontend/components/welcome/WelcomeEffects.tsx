"use client";

import { useEffect, useRef } from "react";

/** Page-wide motion for the welcome page: reading-progress bar, header shadow once scrolled,
 *  and sections that fade in as they enter the view ([data-reveal]). Off with "reduce motion". */
export function WelcomeEffects() {
  const bar = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = document.documentElement;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const header = document.querySelector<HTMLElement>(".w-header");
    let ticking = false;
    const pending = new Set<Element>();
    let io: IntersectionObserver | null = null;

    function frame() {
      ticking = false;
      const h = root.scrollHeight - window.innerHeight;
      bar.current?.style.setProperty("--p", String(h > 0 ? Math.min(1, window.scrollY / h) : 0));
      header?.classList.toggle("scrolled", window.scrollY > 8);
      // Fallback for browsers that throttle IntersectionObserver (background tabs, emulated views).
      const limit = window.innerHeight * 0.92;
      for (const el of pending) {
        if (el.getBoundingClientRect().top < limit) {
          el.classList.add("in");
          io?.unobserve(el);
          pending.delete(el);
        }
      }
    }
    function onScroll() {
      if (!ticking) {
        ticking = true;
        requestAnimationFrame(frame);
      }
    }
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", frame);

    if (!reduce && "IntersectionObserver" in window) {
      root.classList.add("js");
      io = new IntersectionObserver(
        (entries) => {
          for (const en of entries) {
            if (en.isIntersecting) {
              en.target.classList.add("in");
              io?.unobserve(en.target);
              pending.delete(en.target);
            }
          }
        },
        { rootMargin: "0px 0px -8% 0px", threshold: 0.05 },
      );
      document.querySelectorAll("[data-reveal]").forEach((el) => {
        const r = el.getBoundingClientRect();
        el.classList.add("reveal");
        if (r.top < window.innerHeight) el.classList.add("in");
        else {
          pending.add(el);
          io?.observe(el);
        }
      });
    }
    frame();

    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", frame);
      io?.disconnect();
      root.classList.remove("js");
    };
  }, []);

  return <div ref={bar} className="w-progress" aria-hidden="true" />;
}
