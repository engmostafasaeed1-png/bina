"use client";

import { useEffect, useRef, useState } from "react";

type Driver = { code: string; why: string; days: string; pct: number };

export type HeroChatText = {
  label: string;
  demo: string;
  question: string;
  typing: string;
  answer: string;
  driversTitle: string;
  drivers: Driver[];
  sources: string[];
  proposalTitle: string;
  proposalNote: string;
  approved: string;
  approve: string;
  reject: string;
};

type Phase = "rest" | "typing-q" | "thinking" | "answer" | "drivers" | "proposal" | "done";
const ORDER: Phase[] = ["typing-q", "thinking", "answer", "drivers", "proposal", "done"];

/** The hero's demo chat. At rest it shows the whole example; with motion allowed it replays
 *  it: the question is typed, the agent checks, answers, lists the delay drivers and drafts a
 *  notice that is then approved. Decorative replay only: screen readers get the full text. */
export function HeroChat({ t }: { t: HeroChatText }) {
  const [phase, setPhase] = useState<Phase>("rest");
  const [typed, setTyped] = useState(t.question);
  const box = useRef<HTMLElement>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const timers: number[] = [];
    const later = (fn: () => void, ms: number) => timers.push(window.setTimeout(fn, ms));

    function run() {
      const el = box.current;
      if (!el || el.getBoundingClientRect().bottom < 0) {
        later(run, 1500);
        return;
      }
      setPhase("typing-q");
      let k = 0;
      const type = () => {
        setTyped(t.question.slice(0, k));
        if (k++ < t.question.length) {
          later(type, 28);
          return;
        }
        setPhase("thinking");
        later(() => setPhase("answer"), 1300);
        later(() => setPhase("drivers"), 1700);
        later(() => setPhase("proposal"), 1700 + t.drivers.length * 320 + 600);
        later(() => setPhase("done"), 1700 + t.drivers.length * 320 + 2300);
        later(run, 1700 + t.drivers.length * 320 + 8000);
      };
      type();
    }
    later(run, 2600);
    return () => timers.forEach((id) => window.clearTimeout(id));
  }, [t.question, t.drivers.length]);

  const at = (p: Phase) => phase === "rest" || ORDER.indexOf(phase) >= ORDER.indexOf(p);
  const off = (p: Phase) => (at(p) ? "" : " off");

  return (
    <figure
      ref={box}
      className="w-glass relative rounded-[var(--radius-hero)] border border-white/15 p-5 text-white sm:p-6"
    >
      <figcaption className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 font-display font-medium">
          <span className="inline-flex rounded-full bg-[#ffb500] px-2 py-0.5 text-xs font-semibold text-[#111]">
            AI
          </span>
          {t.label}
        </span>
        <span className="rounded-full border border-white/20 bg-white/10 px-2.5 py-1 text-xs">
          {t.demo}
        </span>
      </figcaption>

      <p
        aria-hidden="true"
        className={`mt-5 ms-auto min-h-[3rem] max-w-[88%] rounded-[var(--radius-card)] bg-[#ffb500] px-4 py-3 text-sm font-medium text-[#111]${phase === "typing-q" ? " w-caret" : ""}`}
      >
        {phase === "rest" ? t.question : typed}
      </p>
      <p className="sr-only">{t.question}</p>

      <p
        aria-hidden="true"
        className={`mt-3 flex h-5 items-center gap-2 text-sm text-navfg transition-opacity ${phase === "thinking" ? "opacity-100" : "opacity-0"}`}
      >
        <span className="w-dots inline-flex gap-1">
          <i />
          <i />
          <i />
        </span>
        {t.typing}
      </p>

      <div
        data-step
        className={`mt-2 rounded-[var(--radius-card)] border border-white/10 bg-white/5 p-4 text-sm leading-relaxed${off("answer")}`}
      >
        <p>{t.answer}</p>
        <p className="mt-3 text-xs font-medium tracking-wide text-navfg uppercase">
          {t.driversTitle}
        </p>
        <ul className="w-drivers mt-2 space-y-2.5">
          {t.drivers.map((d, i) => (
            <li
              key={d.code}
              className={at("drivers") ? "" : "off"}
              style={{ transitionDelay: phase === "drivers" ? `${i * 320}ms` : "0ms" }}
            >
              <div className="flex items-baseline justify-between gap-3 text-xs">
                <span>
                  <span className="font-mono text-[#ffb500]" dir="ltr">
                    {d.code}
                  </span>{" "}
                  · {d.why}
                </span>
                <b className="shrink-0 font-mono text-[#f3cf7e]">{d.days}</b>
              </div>
              <span
                className="w-meter mt-1 block h-1.5 rounded-full bg-white/10"
                style={{ ["--v" as string]: d.pct }}
              >
                <i className="bg-[linear-gradient(90deg,#e8a21b,#e5553d)]" />
              </span>
            </li>
          ))}
        </ul>
        <ul className="mt-3 flex flex-wrap gap-1.5">
          {t.sources.map((s) => (
            <li
              key={s}
              className="rounded-md bg-[#ffb500]/15 px-1.5 py-0.5 text-[11px] text-[#ffe6a0]"
            >
              {s}
            </li>
          ))}
        </ul>
      </div>

      <div
        data-step
        className={`w-proposal mt-3 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-dashed border-[#ffb500]/50 bg-[#ffb500]/10 px-4 py-3 text-sm${off("proposal")}${at("done") && phase !== "rest" ? " done" : ""}`}
      >
        <div>
          <p className="font-medium">{t.proposalTitle}</p>
          <p
            className={`text-xs ${phase === "done" ? "font-semibold text-[#7fe2ae]" : "text-navfg"}`}
            aria-live="off"
          >
            {phase === "done" ? t.approved : t.proposalNote}
          </p>
        </div>
        <div className="flex gap-2" aria-hidden="true">
          <span className="w-approve rounded-[10px] bg-[#4fd08f] px-3 py-1.5 text-xs font-semibold text-[#04140c]">
            {t.approve}
          </span>
          <span className="rounded-[10px] border border-white/25 px-3 py-1.5 text-xs">
            {t.reject}
          </span>
        </div>
      </div>
    </figure>
  );
}
