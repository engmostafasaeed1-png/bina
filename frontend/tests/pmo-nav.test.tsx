import { describe, expect, it } from "vitest";

import { buildNavItems, buildProjectTools, COMING_SOON_SLUGS } from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements } from "./helpers/entitlements";

const t = (key: string) =>
  (key
    .split(".")
    .reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], en.nav) as
    string | undefined) ?? key;
const toolKeys = (ent: Parameters<typeof buildNavItems>[2]) =>
  buildProjectTools(t, "p1", "overview", ent).map((i) => i.key);
const PMO_TOOLS = ["schedule", "cost", "change-records", "correspondence", "imports", "settings"];

describe("PMO navigation", () => {
  it("shows the PMO tools only when pmo is readable", () => {
    expect(toolKeys(entitlements())).toEqual(expect.arrayContaining(PMO_TOOLS));
    const off = toolKeys(entitlements({}, { pmo: { licensed: false, readable: false } }));
    for (const tool of PMO_TOOLS) expect(off).not.toContain(tool);
    // Dropped from the licence but its data kept readable: still shown.
    expect(toolKeys(entitlements({}, { pmo: { licensed: false, readable: true } }))).toContain(
      "cost",
    );
    expect(toolKeys(null)).toEqual(["overview", "contract"]);
  });

  it("shows Deadlines only when notices_claims is readable, and Overview and Contract always", () => {
    expect(toolKeys(entitlements())).toContain("deadlines");
    const off = toolKeys(entitlements({}, { notices_claims: { licensed: false, readable: false } }));
    expect(off).not.toContain("deadlines");
    expect(off).toEqual(expect.arrayContaining(["overview", "contract", ...PMO_TOOLS]));
  });

  it("has no PMO or ERP company item, and PMO is not a coming-soon slug", () => {
    const keys = buildNavItems(t, undefined, entitlements()).map((i) => i.key);
    expect(keys).not.toContain("erp");
    expect(keys).not.toContain("pmo");
    expect(COMING_SOON_SLUGS).not.toContain("erp");
    expect(COMING_SOON_SLUGS).not.toContain("pmo");
    expect("erp" in en.nav).toBe(false);
    expect("erp" in ar.nav).toBe(false);
  });

  it("labels every project tool in both languages", () => {
    for (const messages of [en, ar]) {
      for (const tool of buildProjectTools((k) => k, "p1", "overview", entitlements())) {
        const key = tool.key as keyof typeof en.nav.tools;
        expect(messages.nav.tools[key]).toBeTruthy();
      }
    }
  });
});
