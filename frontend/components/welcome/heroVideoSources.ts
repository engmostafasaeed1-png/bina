// Which hero loop to play. Kept apart from HeroVideo.tsx (a client module) so the server page
// can import the poster path as a plain string.

export type HeroVideoSource = { webm: string; mp4: string };

const BASE = "/welcome/hero";
export const HERO_VIDEO_WIDE: HeroVideoSource = {
  webm: `${BASE}/hero-1280.webm`,
  mp4: `${BASE}/hero-1280.mp4`,
};
export const HERO_VIDEO_NARROW: HeroVideoSource = {
  webm: `${BASE}/hero-640.webm`,
  mp4: `${BASE}/hero-640.mp4`,
};
export const HERO_POSTER = `${BASE}/hero-poster.webp`;

export type HeroVideoContext = {
  reduceMotion: boolean;
  saveData: boolean;
  /** navigator.connection.effectiveType, where the browser gives it. */
  effectiveType?: string;
  wide: boolean;
};

/** Which file to play, or null for the poster only. */
export function pickHeroVideo(c: HeroVideoContext): HeroVideoSource | null {
  if (c.reduceMotion || c.saveData) return null;
  if (c.effectiveType === "slow-2g" || c.effectiveType === "2g") return null;
  if (c.effectiveType === "3g") return HERO_VIDEO_NARROW;
  return c.wide ? HERO_VIDEO_WIDE : HERO_VIDEO_NARROW;
}
