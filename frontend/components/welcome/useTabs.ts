"use client";

import { useRef, type KeyboardEvent } from "react";

/** WAI-ARIA tabs keyboard support: arrow keys (mirrored right to left), Home and End.
 *  Returns refs to attach to each tab and a keydown handler. */
export function useTabKeys(count: number, select: (i: number) => void) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>, i: number) {
    const rtl = getComputedStyle(e.currentTarget).direction === "rtl";
    let next: number | null = null;
    if (e.key === (rtl ? "ArrowLeft" : "ArrowRight")) next = (i + 1) % count;
    else if (e.key === (rtl ? "ArrowRight" : "ArrowLeft")) next = (i - 1 + count) % count;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = count - 1;
    if (next === null) return;
    e.preventDefault();
    select(next);
    refs.current[next]?.focus();
  }

  const setRef = (i: number) => (el: HTMLButtonElement | null) => {
    refs.current[i] = el;
  };

  return { onKeyDown, setRef };
}
