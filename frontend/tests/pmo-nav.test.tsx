import { describe, expect, it } from "vitest";

import { activeKeyForPath, buildNavItems, COMING_SOON_SLUGS } from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements } from "./helpers/entitlements";

const t = (key: string) => (en.nav as Record<string, string>)[key] ?? key;
const pmoItem = (ent: Parameters<typeof buildNavItems>[2]) =>
  buildNavItems(t, undefined, ent).find((i) => i.key === "pmo");

describe("PMO navigation", () => {
  it("nav shows PMO only when pmo readable", () => {
    expect(pmoItem(entitlements())).toMatchObject({
      href: "/projects",
      enabled: true,
      label: "PMO",
    });
    expect(
      pmoItem(entitlements({}, { pmo: { licensed: false, readable: false } })),
    ).toBeUndefined();
    // Dropped from the licence but its data kept readable: still shown.
    expect(pmoItem(entitlements({}, { pmo: { licensed: false, readable: true } }))).toBeDefined();
    expect(pmoItem(null)).toBeUndefined();
  });

  it("replaces the ERP coming-soon item", () => {
    expect(buildNavItems(t, undefined, entitlements()).map((i) => i.key)).not.toContain("erp");
    expect(COMING_SOON_SLUGS).not.toContain("erp");
    expect(COMING_SOON_SLUGS).not.toContain("pmo");
    expect("erp" in en.nav).toBe(false);
    expect("erp" in ar.nav).toBe(false);
  });

  it("labels PMO in both languages and marks it active under /pmo", () => {
    expect(en.nav.pmo).toBe("PMO");
    expect(ar.nav.pmo).toBe("مكتب إدارة المشاريع");
    expect(activeKeyForPath("/pmo")).toBe("pmo");
    expect(activeKeyForPath("/pmo/p1/imports")).toBe("pmo");
    // every /projects address is one item (Contracts, which comes first), never two
    expect(activeKeyForPath("/projects")).toBe("contracts");
    expect(activeKeyForPath("/projects/p1/imports")).toBe("contracts");
  });
});
