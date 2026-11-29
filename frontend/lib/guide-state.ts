import { useSyncExternalStore } from "react";

/**
 * Which screen guides the person has folded away, kept in this browser. A guide is open until
 * folded; the stored value is a list of screen keys, or `"all"` (every guide folded).
 */
const KEY = "manara.guides.folded";

const listeners = new Set<() => void>();
let cache: string | null | undefined;

function read(): string | null {
  if (cache !== undefined) return cache;
  try {
    cache = window.localStorage.getItem(KEY);
  } catch {
    cache = null; // storage blocked: every guide starts open
  }
  return cache;
}

function folded(raw: string | null): Set<string> | "all" {
  if (raw === "all") return "all";
  try {
    const value: unknown = JSON.parse(raw ?? "[]");
    if (Array.isArray(value)) return new Set(value.filter((v) => typeof v === "string"));
  } catch {
    // not JSON: treat as nothing folded
  }
  return new Set();
}

export function isFolded(screen: string, raw: string | null = read()): boolean {
  const f = folded(raw);
  return f === "all" || f.has(screen);
}

/** Fold or open one screen's guide; every mounted guide hears it. */
export function setFolded(screen: string, value: boolean): void {
  const f = folded(read());
  // "all" (set by the end-to-end tests) becomes a plain list from the first change.
  const next = f === "all" ? new Set<string>() : f;
  if (value) next.add(screen);
  else next.delete(screen);
  const raw = JSON.stringify([...next].sort());
  cache = raw;
  try {
    window.localStorage.setItem(KEY, raw);
  } catch {
    // storage blocked: the choice lasts until the page reloads
  }
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key !== KEY) return;
    cache = e.newValue;
    listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

/**
 * Whether `screen`'s guide is folded: `null` until the browser's choice is known (the server
 * render and the first client render), so the page never flashes the wrong state.
 */
export function useGuideFolded(screen: string): boolean | null {
  const raw = useSyncExternalStore(
    subscribe,
    () => read() ?? "",
    () => null,
  );
  return raw === null ? null : isFolded(screen, raw === "" ? null : raw);
}

/** For tests: forget the cached value so the next read goes to storage. */
export function resetGuideCache(): void {
  cache = undefined;
}
