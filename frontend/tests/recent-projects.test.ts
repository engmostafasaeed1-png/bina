import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { pushRecent, readRecent, recentProjects } from "@/lib/recent-projects";

const KEY = "manara.recentProjects";
const all = ["Delta", "Alpha", "Echo", "Charlie", "Bravo", "Foxtrot"].map((name, i) => ({
  id: `p${i}`,
  name,
}));

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("recent projects storage", () => {
  it("keeps the newest first, without repeats, at most five", () => {
    for (const id of ["a", "b", "c", "d", "e", "f"]) pushRecent(id);
    expect(readRecent()).toEqual(["f", "e", "d", "c", "b"]);
    pushRecent("c");
    expect(readRecent()).toEqual(["c", "f", "e", "d", "b"]);
  });

  it("reads [] when storage throws or holds anything but a list of strings", () => {
    localStorage.setItem(KEY, "not json");
    expect(readRecent()).toEqual([]);
    localStorage.setItem(KEY, JSON.stringify({ a: 1 }));
    expect(readRecent()).toEqual([]);
    localStorage.setItem(KEY, JSON.stringify(["a", 2]));
    expect(readRecent()).toEqual([]);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readRecent()).toEqual([]);
  });

  it("does nothing when storage throws on write", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(() => pushRecent("a")).not.toThrow();
  });
});

describe("recentProjects", () => {
  it("returns the stored ids in order, dropping any missing from the list", () => {
    const out = recentProjects(all, ["p4", "gone", "p0", "p1", "p2", "p3"]);
    expect(out.map((p) => p.id)).toEqual(["p4", "p0", "p1", "p2", "p3"]);
  });

  it("fills up to five by name when fewer are stored", () => {
    const out = recentProjects(all, ["p5"]);
    expect(out.map((p) => p.name)).toEqual(["Foxtrot", "Alpha", "Bravo", "Charlie", "Delta"]);
  });

  it("lists a stored id once even when storage repeats it", () => {
    const out = recentProjects(all, ["p1", "p1", "p0", "p1"]);
    expect(out.map((p) => p.id)).toEqual(["p1", "p0", "p4", "p3", "p2"]);
  });

  it("returns what exists when there are fewer than five projects", () => {
    expect(recentProjects(all.slice(0, 2), []).map((p) => p.name)).toEqual(["Alpha", "Delta"]);
    expect(recentProjects([], ["x"])).toEqual([]);
  });
});
