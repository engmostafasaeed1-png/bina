import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { SidebarNav } from "@/components/shell/SidebarNav";
import { buildNavItems } from "@/lib/nav";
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

const t = (key: string) => (en.nav as Record<string, string>)[key] ?? key;
const keys = (ent: Parameters<typeof buildNavItems>[2]) =>
  buildNavItems(t, undefined, ent).map((i) => i.key);

describe("licence-aware navigation", () => {
  it("unlicensed module hidden from nav", () => {
    const ent = entitlements({}, { tender_analysis: { licensed: false, readable: false } });
    expect(keys(ent)).not.toContain("tenders");
    expect(keys(ent)).toEqual(expect.arrayContaining(["contracts", "notices", "quotes"]));
  });

  it("maps notices, tenders and quotes to their modules", () => {
    const ent = entitlements(
      {},
      {
        notices_claims: { licensed: false, readable: false },
        quote_levelling: { licensed: false, readable: false },
      },
    );
    expect(keys(ent)).not.toContain("notices");
    expect(keys(ent)).not.toContain("quotes");
    expect(keys(ent)).toContain("tenders");
  });

  it("notices dropped but readable stays in nav", () => {
    const ent = entitlements({}, { notices_claims: { licensed: false, readable: true } });
    expect(keys(ent)).toContain("notices");
  });

  it("shows only Core items until the entitlements load", () => {
    expect(keys(null)).toEqual(["overview", "contracts", "erp"]);
  });

  it("admin item only for admin", () => {
    expect(keys(entitlements({ is_admin: false }))).not.toContain("admin");
    const items = buildNavItems(t, undefined, entitlements({ is_admin: true }));
    const admin = items.find((i) => i.key === "admin");
    expect(admin).toMatchObject({
      href: "/admin/licence",
      label: "Licence & seats",
      enabled: true,
    });
  });

  it("the sidebar renders from the provider, in Arabic too", () => {
    render(
      <NextIntlClientProvider locale="ar" messages={ar}>
        {withEntitlements(
          <SidebarNav />,
          entitlements(
            { is_admin: true },
            { tender_analysis: { licensed: false, readable: false } },
          ),
        )}
      </NextIntlClientProvider>,
    );
    expect(screen.getByRole("link", { name: ar.nav.admin })).toHaveAttribute(
      "href",
      "/admin/licence",
    );
    expect(screen.queryByText(ar.nav.tenders)).toBeNull();
    expect(screen.getByText(ar.nav.notices)).toBeInTheDocument();
  });
});
