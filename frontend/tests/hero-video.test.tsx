import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HeroVideo } from "@/components/welcome/HeroVideo";
import {
  HERO_VIDEO_NARROW,
  HERO_VIDEO_WIDE,
  pickHeroVideo,
} from "@/components/welcome/heroVideoSources";

const base = { reduceMotion: false, saveData: false, wide: true };

describe("pickHeroVideo", () => {
  it("plays the full file on a wide screen", () => {
    expect(pickHeroVideo(base)).toBe(HERO_VIDEO_WIDE);
    expect(pickHeroVideo({ ...base, effectiveType: "4g" })).toBe(HERO_VIDEO_WIDE);
  });

  it("plays the small file on a narrow screen or 3G", () => {
    expect(pickHeroVideo({ ...base, wide: false })).toBe(HERO_VIDEO_NARROW);
    expect(pickHeroVideo({ ...base, effectiveType: "3g" })).toBe(HERO_VIDEO_NARROW);
  });

  it("shows the poster only with reduce motion, save data or 2G", () => {
    expect(pickHeroVideo({ ...base, reduceMotion: true })).toBeNull();
    expect(pickHeroVideo({ ...base, saveData: true })).toBeNull();
    expect(pickHeroVideo({ ...base, effectiveType: "2g" })).toBeNull();
    expect(pickHeroVideo({ ...base, effectiveType: "slow-2g" })).toBeNull();
  });
});

function mockMedia(matches: (query: string) => boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: matches(query),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
}

describe("HeroVideo", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("adds no video when the user asks for reduced motion", () => {
    mockMedia((q) => q.includes("reduce") || q.includes("min-width"));
    const { container } = render(<HeroVideo />);
    expect(container.querySelector("video")).toBeNull();
  });

  it("adds a muted, inline, hidden loop with WebM first and MP4 as fallback", () => {
    mockMedia((q) => q.includes("min-width"));
    const { container } = render(<HeroVideo />);
    const video = container.querySelector("video");
    expect(video).not.toBeNull();
    expect(video).toHaveAttribute("aria-hidden", "true");
    expect(video).toHaveAttribute("preload", "metadata");
    expect(video).toHaveAttribute("playsinline");
    expect(video).toHaveAttribute("loop");
    expect(video?.muted).toBe(true);
    const types = [...container.querySelectorAll("source")].map((s) => s.getAttribute("type"));
    expect(types).toEqual(["video/webm", "video/mp4"]);
    expect(container.querySelector("source")).toHaveAttribute("src", HERO_VIDEO_WIDE.webm);
  });
});
