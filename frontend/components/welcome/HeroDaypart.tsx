"use client";

import { useEffect, useState } from "react";

import { type DayPart, dayPart, riyadhTime } from "./welcomeMotion";

export type DaypartText = Record<DayPart, string> & { /** "Riyadh, {time}" */ place: string };

// Tints the hero to the time of day in Riyadh: warm at dawn, golden at dusk, blue at night with
// site lights coming on. Nothing is drawn until the browser knows the time, so the server page
// and the first paint match. Checks again every five minutes.
export function HeroDaypart({ t, locale }: { t: DaypartText; locale: string }) {
  const [now, setNow] = useState<{ part: DayPart; time: string } | null>(null);

  useEffect(() => {
    const update = () => {
      const at = new Date();
      const { hour } = riyadhTime(at);
      const time = new Intl.DateTimeFormat(locale === "ar" ? "ar-SA" : "en-GB", {
        timeZone: "Asia/Riyadh",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      }).format(at);
      setNow({ part: dayPart(hour), time });
    };
    update();
    const timer = window.setInterval(update, 5 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [locale]);

  if (!now) return null;
  return (
    <>
      <div aria-hidden="true" data-part={now.part} className="w-daypart absolute inset-0 -z-10">
        {now.part === "night" &&
          LIGHTS.map(([x, y], i) => (
            <span
              key={i}
              className="w-site-light"
              style={{ insetInlineEnd: `${x}%`, top: `${y}%`, animationDelay: `${(i % 5) * 0.7}s` }}
            />
          ))}
      </div>
      <p className="absolute end-4 bottom-4 z-10 inline-flex items-center gap-2 rounded-full border border-white/15 bg-black/30 px-3 py-1 text-xs text-white/80 backdrop-blur sm:end-6">
        <span aria-hidden="true" className={`w-daypart-dot w-daypart-dot-${now.part}`} />
        {t.place.replace("{time}", now.time)} · {t[now.part]}
      </p>
    </>
  );
}

// Where the site lights sit at night, as [percent from the end edge, percent from the top]: a
// band along the top of the hero, above the chat card and clear of the crane scroll bar.
const LIGHTS: [number, number][] = [
  [7, 4],
  [12, 9],
  [17, 3],
  [23, 7],
  [29, 2.5],
  [34, 8],
  [40, 4],
  [47, 9],
  [53, 3],
  [60, 6],
];
