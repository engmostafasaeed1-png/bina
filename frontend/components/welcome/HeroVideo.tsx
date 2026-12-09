"use client";

import { useEffect, useRef, useState } from "react";

import {
  HERO_POSTER,
  type HeroVideoContext,
  type HeroVideoSource,
  pickHeroVideo,
} from "./heroVideoSources";

// The hero's background loop: real construction footage (see public/welcome/hero/CREDITS.md).
// The poster is drawn by the page itself, so the hero never waits on this component and nothing
// moves when the video arrives. The video is only added in the browser, and only when it should
// play: never with "reduce motion", "save data" or a 2G connection, and the small file on
// narrow screens or 3G.

type Connection = { saveData?: boolean; effectiveType?: string };

function currentContext(): HeroVideoContext {
  const conn = (navigator as Navigator & { connection?: Connection }).connection;
  return {
    reduceMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    saveData: conn?.saveData === true,
    effectiveType: conn?.effectiveType,
    wide: window.matchMedia("(min-width: 768px)").matches,
  };
}

export function HeroVideo() {
  const [source, setSource] = useState<HeroVideoSource | null>(null);
  const [playing, setPlaying] = useState(false);
  const video = useRef<HTMLVideoElement>(null);

  // Choose once on load (a resize does not reload the file), and again if "reduce motion" changes.
  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => {
      const next = pickHeroVideo(currentContext());
      setSource((prev) => (prev?.mp4 === next?.mp4 ? prev : next));
      if (!next) setPlaying(false);
    };
    update();
    reduce.addEventListener("change", update);
    return () => reduce.removeEventListener("change", update);
  }, []);

  // Play only while the hero is on screen.
  useEffect(() => {
    const el = video.current;
    if (!el) return;
    el.muted = true;
    const io = new IntersectionObserver(([entry]) => {
      if (entry?.isIntersecting) el.play().catch(() => undefined);
      else el.pause();
    });
    io.observe(el);
    return () => io.disconnect();
  }, [source]);

  if (!source) return null;
  return (
    <video
      ref={video}
      aria-hidden="true"
      tabIndex={-1}
      className={`absolute inset-0 size-full object-cover transition-opacity duration-1000 ${
        playing ? "opacity-100" : "opacity-0"
      }`}
      poster={HERO_POSTER}
      preload="metadata"
      autoPlay
      muted
      loop
      playsInline
      disablePictureInPicture
      disableRemotePlayback
      onPlaying={() => setPlaying(true)}
    >
      <source src={source.webm} type="video/webm" />
      <source src={source.mp4} type="video/mp4" />
    </video>
  );
}
