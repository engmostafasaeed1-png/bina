"use client";

import { useEffect, useRef, useState } from "react";

/**
 * A small response cache, in memory and per tab (a reload or a new tab starts empty). It holds
 * the few reads that every screen change repeats: the project list and the two Overview reads.
 *
 * - `cached` returns a stored value while it is fresh, and shares one load per key.
 * - `useCached` shows the stored value at once and refreshes it in the background
 *   (stale-while-revalidate).
 * - `invalidate(prefix)` is called after every write that can change a key; a load that was
 *   already running then is not stored, as it may have read before the write.
 * - `clearCache()` forgets everything: when the signed-in user changes, so one user's data is
 *   never shown to the next.
 */

export const DEFAULT_MAX_AGE_MS = 30_000;

/** The keys in use. A write names the prefix it changes (`invalidate("overview:")`). */
export const CACHE_KEYS = {
  projects: "projects:list",
  portfolioTable: "overview:portfolio-table",
  projectOverview: (projectId: string) => `overview:project:${projectId}`,
} as const;

/** Prefix of every Overview key. */
export const OVERVIEW_PREFIX = "overview:";
/** Prefix of the project list key. */
export const PROJECTS_PREFIX = "projects:";

type Entry = { value: unknown; at: number };

const stored = new Map<string, Entry>();
const running = new Map<string, Promise<unknown>>();
const listeners = new Set<(prefix: string) => void>();

/** The stored value of `key`, fresh or not; undefined when there is none. */
export function peek<T>(key: string): T | undefined {
  return stored.get(key)?.value as T | undefined;
}

function load<T>(key: string, fn: () => Promise<T>): Promise<T> {
  const inFlight = running.get(key);
  if (inFlight) return inFlight as Promise<T>;
  const promise: Promise<T> = new Promise<T>((resolve) => resolve(fn())).then(
    (value) => {
      if (running.get(key) === promise) {
        // not overtaken by an invalidate while it ran
        running.delete(key);
        stored.set(key, { value, at: Date.now() });
      }
      return value;
    },
    (error: unknown) => {
      if (running.get(key) === promise) running.delete(key); // a failure is not stored
      throw error;
    },
  );
  running.set(key, promise);
  return promise;
}

/** The stored value of `key` while it is younger than `maxAgeMs`, else the result of `fn`. */
export function cached<T>(
  key: string,
  fn: () => Promise<T>,
  maxAgeMs: number = DEFAULT_MAX_AGE_MS,
): Promise<T> {
  const hit = stored.get(key);
  if (hit && Date.now() - hit.at < maxAgeMs) return Promise.resolve(hit.value as T);
  return load(key, fn);
}

/** Loads `key` now whatever is stored (one load at a time per key), and stores the result. */
export function revalidate<T>(key: string, fn: () => Promise<T>): Promise<T> {
  return load(key, fn);
}

/** Forgets the keys that start with `prefix`, and tells the subscribers. */
export function invalidate(prefix: string): void {
  for (const key of [...stored.keys()]) if (key.startsWith(prefix)) stored.delete(key);
  for (const key of [...running.keys()]) if (key.startsWith(prefix)) running.delete(key);
  for (const listener of [...listeners]) listener(prefix);
}

/** Forgets everything (the signed-in user changed; tests). */
export function clearCache(): void {
  stored.clear();
  running.clear();
}

/** Calls `listener(prefix)` on every `invalidate`; returns the function that stops it. */
export function subscribe(listener: (prefix: string) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Runs after a write: once it has finished, successfully or not (it may have changed
 * something before failing), the keys under `prefixes` are forgotten.
 */
export function written<T>(write: Promise<T>, ...prefixes: string[]): Promise<T> {
  return write.finally(() => {
    for (const prefix of prefixes) invalidate(prefix);
  });
}

type Shown<T> = { key: string; data: T | null; error: unknown };

/**
 * `key`'s value for a screen: the stored one on the first render (so a screen opened a second
 * time shows at once), then a background refresh whose result replaces it when it differs.
 * A failed refresh keeps the stored value and reports the error.
 */
export function useCached<T>(
  key: string,
  fn: () => Promise<T>,
): { data: T | null; error: unknown } {
  const [shown, setShown] = useState<Shown<T>>(() => ({
    key,
    data: peek<T>(key) ?? null,
    error: null,
  }));
  const loader = useRef(fn);
  loader.current = fn;

  useEffect(() => {
    let cancelled = false;
    revalidate(key, () => loader.current()).then(
      (data) => {
        if (cancelled) return;
        setShown((prev) =>
          prev.key === key && prev.error === null && same(prev.data, data)
            ? prev
            : { key, data, error: null },
        );
      },
      (error: unknown) => {
        if (cancelled) return;
        setShown((prev) => ({
          key,
          data: prev.key === key ? prev.data : (peek<T>(key) ?? null),
          error,
        }));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [key]);

  return shown.key === key ? shown : { data: peek<T>(key) ?? null, error: null };
}

function same(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  try {
    return JSON.stringify(a) === JSON.stringify(b);
  } catch {
    return false;
  }
}
