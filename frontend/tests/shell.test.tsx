import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { Sidebar } from "@/components/shell/Sidebar";
import { localeDirection } from "@/i18n/routing";
import { buildNavItems } from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { FULL_LICENCE } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/documents",
}));

function renderSidebar(locale: "en" | "ar", activeKey?: string) {
  const messages = locale === "ar" ? ar : en;
  const t = (key: string) => (messages.nav as Record<string, string>)[key] ?? key;
  return render(
    <NextIntlClientProvider locale={locale} messages={messages}>
      <div lang={locale} dir={localeDirection(locale)} data-testid="frame">
        <Sidebar items={buildNavItems(t, activeKey, FULL_LICENCE)} label={messages.nav.label} />
      </div>
    </NextIntlClientProvider>,
  );
}

describe("portal shell", () => {
  it("renders sidebar labels in Arabic with dir rtl", () => {
    renderSidebar("ar");
    expect(screen.getByTestId("frame")).toHaveAttribute("dir", "rtl");
    for (const label of [
      "نظرة عامة",
      "المناقصات",
      "العقود",
      "الإشعارات والمطالبات",
      "العروض",
      "مكتب إدارة المشاريع",
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
  });

  it("renders sidebar labels in English with dir ltr", () => {
    renderSidebar("en");
    expect(screen.getByTestId("frame")).toHaveAttribute("dir", "ltr");
    for (const label of [
      "Overview",
      "Tenders",
      "Contracts",
      "Notices and claims",
      "Quotes",
      "PMO",
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
  });

  it("active item has lapis border class", () => {
    renderSidebar("en", "contracts");
    const active = screen.getByRole("link", { name: /Contracts/ });
    expect(active).toHaveAttribute("aria-current", "page");
    expect(active.className).toContain("border-s-[3px]");
    expect(active.className).toContain("border-s-lapis");
    const inactive = screen.getByRole("link", { name: /Tenders/ });
    expect(inactive).not.toHaveAttribute("aria-current");
    expect(inactive.className).not.toContain("border-s-lapis");
  });

  it("only contracts links to the documents screen", () => {
    renderSidebar("en");
    expect(screen.getByRole("link", { name: /Contracts/ })).toHaveAttribute("href", "/documents");
    expect(screen.getByRole("link", { name: /Tenders/ })).toHaveAttribute("href", "/tenders");
  });
});
