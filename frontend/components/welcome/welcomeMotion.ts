// Pure helpers behind the welcome page's motion pieces, kept apart from the client components
// so they can be tested without a browser.

export const clamp01 = (n: number) => (n < 0 ? 0 : n > 1 ? 1 : n);

/** How far a scrolled-to share of the page has got, 0 at the top and 1 at the bottom. */
export function scrollShare(scrollY: number, scrollHeight: number, viewport: number) {
  const h = scrollHeight - viewport;
  return h > 0 ? clamp01(scrollY / h) : 0;
}

/** How far a picture has turned from blueprint to photo, from where its top sits in the view:
 *  0 while it is in the lowest tenth of the view, 1 once it has risen to 35% from the top. */
export function revealShare(top: number, viewport: number) {
  return clamp01((viewport * 0.9 - top) / (viewport * 0.55));
}

export type DayPart = "dawn" | "day" | "dusk" | "night";

/** The part of the day for an hour from 0 to 23. */
export function dayPart(hour: number): DayPart {
  if (hour >= 5 && hour < 8) return "dawn";
  if (hour >= 8 && hour < 16) return "day";
  if (hour >= 16 && hour < 19) return "dusk";
  return "night";
}

/** The hour and minute in Riyadh (Asia/Riyadh, UTC+3 all year) at the given moment. */
export function riyadhTime(at: Date) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Riyadh",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(at);
  const get = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return { hour: get("hour"), minute: get("minute") };
}

// The demo project in the "drag the timeline" section: an 18-month, 20-floor tower that slips
// behind in the middle months and partly recovers. Illustrative figures, not a real project.
export const DEMO_MONTHS = 18;
export const DEMO_FLOORS = 20;
const DEMO_DAYS = 540;

export type DemoPoint = {
  month: number;
  planned: number;
  actual: number;
  spi: number;
  cpi: number;
  slipDays: number;
  floors: number;
};

export function demoTimeline(month: number): DemoPoint {
  const m = Math.min(DEMO_MONTHS, Math.max(0, Math.round(month)));
  const share = m / DEMO_MONTHS;
  const planned = (100 * (1 - Math.cos(Math.PI * share))) / 2;
  const spi = 1 - 0.08 * Math.sin(Math.PI * share);
  const cpi = 1 - 0.05 * Math.sin((Math.PI * m) / 24);
  const actual = planned * spi;
  const slipDays = Math.round((1 / spi - 1) * DEMO_DAYS * (1 - share * 0.5));
  return {
    month: m,
    planned: Math.round(planned),
    actual: Math.round(actual),
    spi: Math.round(spi * 100) / 100,
    cpi: Math.round(cpi * 100) / 100,
    slipDays,
    floors: Math.round((actual / 100) * DEMO_FLOORS),
  };
}
