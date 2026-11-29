import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";

import PreviewPage from "@/app/[locale]/(portal)/preview/page";
import { buildNavItems } from "@/lib/nav";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

// The page header carries the guide, whose step links use the locale-aware Link.
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const FILE = join(process.cwd(), "public", "preview", "index.html");
const html = () => readFileSync(FILE, "utf8");
const navT = (key: string) => (en.nav as unknown as Record<string, string>)[key] ?? key;

const BANNER_EN = "Preview of features in development, on sample data. Not your project's figures.";

function wrap(locale: "en" | "ar", ent = entitlements({ is_admin: true })) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(<PreviewPage />, ent)}
    </NextIntlClientProvider>,
  );
}

/** Runs the preview's own script in jsdom, as a browser would, and returns the page text. */
function runPreview(lang: "en" | "ar", framed = false) {
  const [, head] = /<body>([\s\S]*?)<script>/.exec(html()) ?? [];
  const [, script] = /<script>([\s\S]*)<\/script>/.exec(html()) ?? [];
  window.history.replaceState(
    {},
    "",
    `/preview/index.html?lang=${lang}${framed ? "&framed=1" : ""}`,
  );
  document.body.className = "";
  document.body.innerHTML = head;
  new Function(script)();
  return document.body.textContent ?? "";
}

describe("Coming next preview", () => {
  it("preview admin only", () => {
    const admin = wrap("en");
    expect(screen.getByTestId("preview")).toBeInTheDocument();
    const frame = screen.getByTitle(en.preview.frameTitle);
    expect(frame).toHaveAttribute("src", "/preview/index.html?lang=en&framed=1");
    expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    admin.unmount();

    wrap("en", entitlements({ is_admin: false }));
    expect(screen.queryByTestId("preview")).toBeNull();
    expect(screen.queryByTitle(en.preview.frameTitle)).toBeNull();
    expect(screen.getByText(en.comingSoon.title)).toBeInTheDocument();
  });

  it("has exactly one h1 for the admin preview and for the Coming soon placeholder", () => {
    const admin = wrap("en");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.preview.title);
    admin.unmount();
    wrap("en", entitlements({ is_admin: false }));
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.comingSoon.title);
    expect(screen.getByText(en.comingSoon.body)).toBeInTheDocument();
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
      expect.objectContaining({ key: "preview", href: "/preview" }),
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
        `/preview/index.html?lang=${locale}&framed=1`,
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
    expect(text).not.toMatch(/بناء|مرشد/);
  });

  it("preview html loads nothing from another host and stays small", () => {
    const text = html();
    expect(text).not.toMatch(/https?:\/\//i);
    expect(text).not.toMatch(/(?:src|href|action)\s*=\s*["']?\s*\/\//i);
    expect(text).not.toMatch(/@import|url\(\s*["']?(?!data:|#)/i);
    expect(text).not.toMatch(/<link/i);
    expect(text).not.toMatch(/<(?:script|img|iframe|source|video|audio|embed)[^>]*src\s*=/i);
    expect(text).not.toMatch(/(?:fetch|XMLHttpRequest|WebSocket|sendBeacon|EventSource)/);
    expect(text).not.toMatch(/import\s*\(|importScripts/);
    expect(statSync(FILE).size).toBeLessThan(80_000);
  });

  it("framed mode hides the file's own banner and language button; ?lang=ar renders Arabic, RTL", () => {
    runPreview("ar", true);
    expect(document.body.classList.contains("framed")).toBe(true);
    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.body.textContent).toContain("التحليلات والتنبؤات");
    // The rules that hide them, and no hard-coded offset for the banner height.
    expect(html()).toMatch(/\.framed \.preview-banner,\.framed #langBtn\{display:none\}/);
    expect(html()).not.toMatch(/top:36px/);
    // Not framed: both stay.
    runPreview("en");
    expect(document.body.classList.contains("framed")).toBe(false);
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.getElementById("langBtn")?.textContent).toBeTruthy();
  });
});
