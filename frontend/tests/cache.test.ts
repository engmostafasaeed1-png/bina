import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  cached,
  clearCache,
  invalidate,
  peek,
  revalidate,
  subscribe,
  useCached,
} from "@/lib/cache";

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  clearCache();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("cached", () => {
  it("loads once for two calls inside 30 seconds", async () => {
    const load = vi.fn().mockResolvedValue("a");
    expect(await cached("overview:x", load)).toBe("a");
    vi.advanceTimersByTime(29_000);
    expect(await cached("overview:x", load)).toBe("a");
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("loads again once the stored value is older than the maximum age", async () => {
    const load = vi.fn().mockResolvedValueOnce("a").mockResolvedValueOnce("b");
    await cached("overview:x", load);
    vi.advanceTimersByTime(30_001);
    expect(await cached("overview:x", load)).toBe("b");
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("loads again after invalidate with the prefix of its key", async () => {
    const load = vi.fn().mockResolvedValueOnce("a").mockResolvedValueOnce("b");
    await cached("overview:x", load);
    invalidate("overview");
    expect(await cached("overview:x", load)).toBe("b");
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("keeps the keys outside the invalidated prefix", async () => {
    const load = vi.fn().mockResolvedValue("a");
    await cached("projects:list", load);
    invalidate("overview:");
    await cached("projects:list", load);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("does not store a rejected load", async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error("boom")).mockResolvedValueOnce("ok");
    await expect(cached("overview:x", load)).rejects.toThrow("boom");
    expect(await cached("overview:x", load)).toBe("ok");
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("shares one load between concurrent calls", async () => {
    const d = deferred<string>();
    const load = vi.fn(() => d.promise);
    const first = cached("overview:x", load);
    const second = cached("overview:x", load);
    d.resolve("a");
    expect(await Promise.all([first, second])).toEqual(["a", "a"]);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("does not store a load that an invalidate overtook (it read before the write)", async () => {
    const old = deferred<string>();
    const first = cached("overview:x", () => old.promise);
    invalidate("overview:");
    old.resolve("before the write");
    expect(await first).toBe("before the write");
    expect(peek("overview:x")).toBeUndefined();
    expect(await cached("overview:x", async () => "after")).toBe("after");
  });
});

describe("clearCache", () => {
  it("forgets every stored value and every load in flight", async () => {
    await cached("overview:x", async () => "a");
    await cached("projects:list", async () => "b");
    clearCache();
    expect(peek("overview:x")).toBeUndefined();
    expect(peek("projects:list")).toBeUndefined();
  });
});

describe("clearCache and a load in flight", () => {
  it("does not store a load that was running when the cache was cleared", async () => {
    const running = deferred<string>();
    const first = cached("overview:x", () => running.promise);
    clearCache();
    running.resolve("old user's data");
    expect(await first).toBe("old user's data");
    expect(peek("overview:x")).toBeUndefined();
  });
});

describe("subscribe", () => {
  it("tells the listener the prefix that was invalidated, and stops after unsubscribe", () => {
    const listener = vi.fn();
    const stop = subscribe(listener);
    invalidate("projects:");
    stop();
    invalidate("overview:");
    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener).toHaveBeenCalledWith("projects:");
  });
});

function Probe({ cacheKey, load }: { cacheKey: string; load: () => Promise<string> }) {
  const { data, error } = useCached(cacheKey, load);
  return createElement("p", { "data-testid": "probe" }, error ? "error" : (data ?? "loading"));
}

describe("useCached", () => {
  it("shows nothing stored first, then the loaded value", async () => {
    render(createElement(Probe, { cacheKey: "overview:x", load: async () => "one" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("loading");
    await waitFor(() => expect(screen.getByTestId("probe")).toHaveTextContent("one"));
  });

  it("shows the stored value on the first render of a second mount, then the refreshed one", async () => {
    const first = render(createElement(Probe, { cacheKey: "overview:x", load: async () => "one" }));
    await waitFor(() => expect(screen.getByTestId("probe")).toHaveTextContent("one"));
    first.unmount();

    const refresh = deferred<string>();
    const load = vi.fn(() => refresh.promise);
    render(createElement(Probe, { cacheKey: "overview:x", load }));
    // synchronously, before any effect or promise has run
    expect(screen.getByTestId("probe")).toHaveTextContent("one");
    expect(load).toHaveBeenCalledTimes(1); // the background refresh
    await act(async () => refresh.resolve("two"));
    expect(screen.getByTestId("probe")).toHaveTextContent("two");
    expect(peek("overview:x")).toBe("two");
  });

  it("keeps the stored value when the background refresh fails, and says so", async () => {
    await revalidate("overview:x", async () => "one");
    const load = vi.fn().mockRejectedValue(new Error("down"));
    render(createElement(Probe, { cacheKey: "overview:x", load }));
    await waitFor(() => expect(screen.getByTestId("probe")).toHaveTextContent("error"));
  });

  it("starts again for another key", async () => {
    await revalidate("overview:a", async () => "A");
    const view = render(createElement(Probe, { cacheKey: "overview:a", load: async () => "A" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("A");
    view.rerender(createElement(Probe, { cacheKey: "overview:b", load: async () => "B" }));
    expect(screen.getByTestId("probe")).toHaveTextContent("loading");
    await waitFor(() => expect(screen.getByTestId("probe")).toHaveTextContent("B"));
  });
});
