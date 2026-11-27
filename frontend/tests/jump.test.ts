import { describe, expect, it } from "vitest";

import { jumpResults } from "@/lib/jump";
import type { NavItem } from "@/lib/nav";

const item = (key: string, label: string, href: string): NavItem => ({
  key,
  label,
  href,
  active: false,
  icon: "x",
});
const projects = [
  { id: "p1", name: "Tower A", code: "TWR-01" },
  { id: "p2", name: "Bridge", code: null },
  { id: "p3", name: "Villas" },
];
const tools = [
  item("overview", "Overview", "/projects/p1/overview"),
  item("cost", "Cost", "/projects/p1/cost"),
];
const company = [
  item("projects", "Projects", "/projects"),
  item("documents", "Documents", "/documents"),
];
const order = (k: string) => ({ project: 0, tool: 1, screen: 2 })[k as "project"];

describe("jumpResults", () => {
  it("finds a project by name, case-insensitively, linking to its overview", () => {
    expect(jumpResults("tow", projects, tools, company)).toEqual([
      { kind: "project", label: "Tower A", href: "/projects/p1/overview" },
    ]);
  });

  it("finds a project by code", () => {
    expect(jumpResults("twr-0", projects, tools, company).map((r) => r.label)).toEqual(["Tower A"]);
  });

  it("finds a tool of the current project", () => {
    expect(jumpResults("cost", projects, tools, company)).toEqual([
      { kind: "tool", label: "Cost", href: "/projects/p1/cost" },
    ]);
  });

  it("finds a company screen", () => {
    expect(jumpResults("docu", projects, tools, company)).toEqual([
      { kind: "screen", label: "Documents", href: "/documents" },
    ]);
  });

  it("lists projects, then tools, then screens", () => {
    const kinds = jumpResults("o", projects, tools, company).map((r) => r.kind);
    expect(kinds).toEqual([...kinds].sort((a, b) => order(a) - order(b)));
    expect(new Set(kinds)).toEqual(new Set(["project", "tool", "screen"]));
  });

  it("returns [] for a blank query", () => {
    expect(jumpResults("", projects, tools, company)).toEqual([]);
    expect(jumpResults("   ", projects, tools, company)).toEqual([]);
  });

  it("returns at most eight", () => {
    const many = Array.from({ length: 20 }, (_, i) => ({ id: `m${i}`, name: `Tower ${i}` }));
    expect(jumpResults("tower", many, tools, company)).toHaveLength(8);
  });
});
