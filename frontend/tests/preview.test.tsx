import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import PreviewPage from "@/app/[locale]/(portal)/preview/page";
import { buildNavItems } from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

const FILE = join(process.cwd(), "public", "preview", "index.html");
const html = () => readFileSync(FILE, "utf8");
const navT = (key: string) => (en.nav as Record<string, string>)[key] ?? key;

const BANNER_EN = "Preview of features in development, on sample data. Not your project's figures.";

function wrap(locale: "en" | "ar", ent = entitlements({ is_admin: true })) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(<PreviewPage />, ent)}
    </NextIntlClientProvider>,
  );
}

/** Runs the preview's own script in jsdom, as a browser would, and returns the page text. */
function runPreview(lang: "en" | "ar") {
  const [, head] = /<body>([\s\S]*?)<script>/.exec(html()) ?? [];
  const [, script] = /<script>([\s\S]*)<\/script>/.exec(html()) ?? [];
  window.history.replaceState({}, "", `/preview/index.html?lang=${lang}`);
  document.body.innerHTML = head;
  new Function(script)();
  return document.body.textContent ?? "";
}

describe("Coming next preview", () => {
  it("preview admin only", () => {
    const admin = wrap("en");
    expect(screen.getByTestId("preview")).toBeInTheDocument();
    const frame = screen.getByTitle(en.preview.frameTitle);
    expect(frame).toHaveAttribute("src", "/preview/index.html?lang=en");
    expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    admin.unmount();

    wrap("en", entitlements({ is_admin: false }));
    expect(screen.queryByTestId("preview")).toBeNull();
    expect(screen.queryByTitle(en.preview.frameTitle)).toBeNull();
    expect(screen.getByText(en.comingSoon.title)).toBeInTheDocument();
  });

  it("menu item for admins only, never for the platform owner", () => {
    const keys = (ent: Parameters<typeof buildNavItems>[2]) =>
      buildNavItems(navT, undefined, ent).map((i) => i.key);
    expect(keys(entitlements({ is_admin: true }))).toContain("preview");
    expect(keys(entitlements({ is_admin: false }))).not.toContain("preview");
    expect(keys(null)).not.toContain("preview");
    expect(keys(entitlements({ is_admin: true, is_platform_owner: true }))).not.toContain(
      "preview",
    );
    expect(buildNavItems(navT, undefined, entitlements({ is_admin: true }))).toContainEqual(
      expect.objectContaining({ key: "preview", href: "/preview", enabled: true }),
    );
    expect(en.nav.preview).toBe("Coming next");
    expect(ar.nav.preview).toBeTruthy();
  });

  it("banner always visible en and ar", () => {
    expect(en.preview.banner).toBe(BANNER_EN);
    expect(ar.preview.banner).toBe(
      "معاينة لميزات قيد التطوير، على بيانات نموذجية. ليست أرقام مشروعكم.",
    );
    for (const locale of ["en", "ar"] as const) {
      const view = wrap(locale);
      const messages = locale === "ar" ? ar : en;
      expect(screen.getByTestId("preview-banner")).toHaveTextContent(messages.preview.banner);
      expect(screen.getByTitle(messages.preview.frameTitle)).toHaveAttribute(
        "src",
        `/preview/index.html?lang=${locale}`,
      );
      view.unmount();
    }
  });

  it("the file shows its own banner on every view, in both languages", () => {
    expect(runPreview("en")).toContain(BANNER_EN);
    expect(runPreview("ar")).toContain(ar.preview.banner);
    // The demo's language switch still works offline.
    (document.getElementById("langBtn") as HTMLButtonElement).click();
    expect(document.documentElement.lang).toBe("en");
    expect(document.body.textContent).toContain(BANNER_EN);
    // Analytics, predictions and the models panel are all there.
    expect(document.body.textContent).toContain("Analytics and predictions");
    expect(document.body.textContent).toContain("Algorithms and models");
    expect(document.querySelectorAll("[data-model]").length).toBeGreaterThan(0);
  });

  it("preview html has no Bina or Murshed", () => {
    const text = html();
    expect(text).not.toMatch(/bina|murshed/i);
    // The Arabic names; the plain word "بناءً" (based on) is ordinary Arabic and stays.
    expect(text).not.toMatch(/بناء(?![ًٌٍ])|مرشد/);
  });

  it("preview html loads nothing from another host and stays small", () => {
    const text = html();
    expect(text).not.toMatch(/https?:\/\//i);
    expect(text).not.toMatch(/(?:src|href|action)\s*=\s*["']?\s*\/\//i);
    expect(text).not.toMatch(/@import|url\(\s*["']?(?!data:|#)/i);
    expect(statSync(FILE).size).toBeLessThan(80_000);
  });
});
