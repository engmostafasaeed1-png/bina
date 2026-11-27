import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { SidebarNav } from "@/components/shell/SidebarNav";
import {
  activeKeyForPath,
  buildNavItems,
  buildProjectTools,
  COMING_SOON_SLUGS,
  projectFromPath,
  switchProjectHref,
} from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/documents",
}));

const t = (key: string) =>
  (key
    .split(".")
    .reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], en.nav) as
    string | undefined) ?? key;
const keys = (ent: Parameters<typeof buildNavItems>[2]) =>
  buildNavItems(t, undefined, ent).map((i) => i.key);
const noticesOnly = entitlements(
  { is_admin: false },
  { pmo: { licensed: false, readable: false } },
);

describe("licence-aware navigation", () => {
  it("gives an admin with pmo and notices the six company items", () => {
    expect(keys(entitlements({ is_admin: true }))).toEqual([
      "portfolio",
      "projects",
      "deadlines",
      "documents",
      "preview",
      "admin",
    ]);
  });

  it("maps each company item to its address and icon", () => {
    const items = buildNavItems(t, undefined, entitlements({ is_admin: true }));
    expect(items.map((i) => [i.href, i.icon])).toEqual([
      ["/portfolio", "grid"],
      ["/projects", "building"],
      ["/notices", "clock"],
      ["/documents", "file"],
      ["/preview", "sparkles"],
      ["/admin/licence", "shield"],
    ]);
    expect(items.find((i) => i.key === "admin")?.label).toBe("Licence & seats");
  });

  it("hides Deadlines without notices_claims, and the admin items from non-admins", () => {
    const ent = entitlements(
      { is_admin: false },
      { notices_claims: { licensed: false, readable: false } },
    );
    expect(keys(ent)).toEqual(["portfolio", "projects", "documents"]);
  });

  it("keeps a dropped but readable notices module in the menu", () => {
    const ent = entitlements({}, { notices_claims: { licensed: false, readable: true } });
    expect(keys(ent)).toContain("deadlines");
  });

  it("shows only Core items until the entitlements load", () => {
    expect(keys(null)).toEqual(["portfolio", "projects", "documents"]);
  });

  it("no longer lists tenders or quotes, which still render the placeholder", () => {
    const all = keys(entitlements({ is_admin: true }));
    expect(all).not.toContain("tenders");
    expect(all).not.toContain("quotes");
    expect(COMING_SOON_SLUGS).toEqual(["tenders", "quotes"]);
  });

  it("gives the platform owner the three platform items only", () => {
    const items = buildNavItems(t, undefined, entitlements({ is_platform_owner: true }));
    expect(items.map((i) => i.key)).toEqual([
      "platformAi",
      "platformCompanies",
      "platformImportCheck",
    ]);
    expect(items.every((i) => i.icon === "settings")).toBe(true);
  });

  it("marks the active item", () => {
    const items = buildNavItems(t, "projects", entitlements());
    expect(items.filter((i) => i.active).map((i) => i.key)).toEqual(["projects"]);
  });

  it("the sidebar renders from the provider, in Arabic too", () => {
    render(
      <NextIntlClientProvider locale="ar" messages={ar}>
        {withEntitlements(<SidebarNav />, entitlements({ is_admin: true }))}
      </NextIntlClientProvider>,
    );
    expect(screen.getByRole("link", { name: ar.nav.admin })).toHaveAttribute(
      "href",
      "/admin/licence",
    );
    expect(screen.getByText(ar.nav.documents)).toBeInTheDocument();
  });
});

describe("project tools", () => {
  it("shows every tool, in order, for a company with pmo and notices", () => {
    const tools = buildProjectTools(t, "p1", "cost", entitlements());
    expect(tools.map((i) => i.key)).toEqual([
      "overview",
      "schedule",
      "cost",
      "change-records",
      "correspondence",
      "contract",
      "deadlines",
      "imports",
      "settings",
    ]);
    expect(tools.find((i) => i.key === "cost")).toMatchObject({
      href: "/projects/p1/cost",
      label: "Cost",
      icon: "coins",
      active: true,
    });
    expect(tools.filter((i) => i.active)).toHaveLength(1);
  });

  it("leaves out the pmo tools when pmo is not readable", () => {
    expect(buildProjectTools(t, "p1", "overview", noticesOnly).map((i) => i.key)).toEqual([
      "overview",
      "contract",
      "deadlines",
    ]);
  });

  it("leaves out deadlines when notices are not readable", () => {
    const ent = entitlements({}, { notices_claims: { licensed: false, readable: false } });
    expect(buildProjectTools(t, "p1", "overview", ent).map((i) => i.key)).not.toContain(
      "deadlines",
    );
  });

  it("reads the project and tool from a path", () => {
    expect(projectFromPath("/projects/p1/cost/x")).toEqual({ id: "p1", tool: "cost" });
    expect(projectFromPath("/projects/p1")).toEqual({ id: "p1", tool: "overview" });
    expect(projectFromPath("/projects/p1/nonsense")).toEqual({ id: "p1", tool: "overview" });
    expect(projectFromPath("/projects/a%20b/schedule")).toEqual({ id: "a b", tool: "schedule" });
    expect(projectFromPath("/projects")).toBeNull();
    expect(projectFromPath("/documents")).toBeNull();
    expect(projectFromPath("/projects/%E0%A4%A/cost")).toBeNull();
  });

  it("switches to the same tool when licensed, else to the overview", () => {
    expect(switchProjectHref("p2", "cost", entitlements())).toBe("/projects/p2/cost");
    expect(switchProjectHref("p2", "cost", noticesOnly)).toBe("/projects/p2/overview");
    expect(switchProjectHref("p2", "deadlines", noticesOnly)).toBe("/projects/p2/deadlines");
  });
});

describe("activeKeyForPath", () => {
  it.each([
    ["/", "deadlines"],
    ["", "deadlines"],
    ["/portfolio", "portfolio"],
    ["/projects", "projects"],
    ["/projects/p1/cost", "projects"],
    ["/notices", "deadlines"],
    ["/notices/n1", "deadlines"],
    ["/documents", "documents"],
    ["/contracts/c1", "documents"],
    ["/letters/l1", "documents"],
    ["/preview", "preview"],
    ["/admin/licence", "admin"],
    ["/platform/ai", "platformAi"],
    ["/platform/companies", "platformCompanies"],
    ["/platform/import-check", "platformImportCheck"],
  ])("%s is %s", (path, key) => {
    expect(activeKeyForPath(path)).toBe(key);
  });
});
