import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "styles/tokens.css"), "utf8");

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path);
    return /\.(tsx?|css)$/.test(name) ? [path] : [];
  });
}

describe("design tokens", () => {
  it.each([
    ["--color-ink", "#0f2430"],
    ["--color-page", "#eef2f2"],
    ["--color-surface", "#ffffff"],
    ["--color-surface-2", "#f6f9f9"],
    ["--color-text", "#0f2430"],
    ["--color-muted", "#5e7480"],
    ["--color-line", "#dce5e5"],
    ["--color-nav", "#0f2430"],
    ["--color-navfg", "#c9d8dd"],
    ["--color-lapis", "#2b59e8"],
    ["--color-coral", "#e5553d"],
    ["--color-amber", "#e8a21b"],
    ["--color-green", "#1fa97a"],
    ["--color-brass", "#c79a3b"],
    ["--color-teal", "#12b5a6"],
    ["--color-tint-red", "#fce3de"],
    ["--color-on-red", "#a8301d"],
    ["--color-tint-amber", "#fbeecd"],
    ["--color-on-amber", "#8a5a00"],
    ["--color-tint-green", "#d8f3e8"],
    ["--color-on-green", "#1f6b43"],
    ["--color-tint-lapis", "#e3eafd"],
    ["--color-on-lapis", "#1f43b8"],
    ["--color-tint-grey", "#eef2f2"],
    ["--color-on-grey", "#4f6470"],
    ["--color-on-teal", "#0b6b62"],
    ["--radius-ctl", "12px"],
    ["--radius-card", "16px"],
    ["--radius-hero", "24px"],
    ["--shadow-hover", "0 6px 18px rgb\\(15 36 48 / 0.08\\)"],
  ])("defines %s as %s", (name, value) => {
    expect(css).toMatch(new RegExp(`${name}:\\s*${value}`, "i"));
  });

  it("defines dark theme overrides", () => {
    const dark = css.slice(css.search(/\[data-theme="?dark"?\]/));
    expect(dark).toMatch(/--color-page:\s*#0a1a22/i);
    expect(dark).toMatch(/--color-surface:\s*#10262f/i);
    expect(dark).toMatch(/--color-surface-2:\s*#142e39/i);
    expect(dark).toMatch(/--color-text:\s*#e8f0f2/i);
    expect(dark).toMatch(/--color-muted:\s*#8fa6b0/i);
    expect(dark).toMatch(/--color-line:\s*#1f3b47/i);
    expect(dark).toMatch(/--color-nav:\s*#071419/i);
  });

  it("leaves no removed token as a utility or variable in app/ or components/", () => {
    const utility =
      /(bg|text|border|outline|ring|fill|stroke|from|to|via|decoration|divide|accent|caret|shadow)(-[a-z])?-(safety|concrete|steel|urgent|soon|done)\b/;
    const variable = /var\(--color-(safety|concrete|steel|urgent|soon|done)\)/;
    const offenders = ["app", "components"]
      .flatMap((d) => files(resolve(process.cwd(), d)))
      .filter((f) => {
        const src = readFileSync(f, "utf8");
        return utility.test(src) || variable.test(src);
      });
    expect(offenders).toEqual([]);
  });

  it("keeps text readable: status text uses on-* tokens, lapis fills use white text", () => {
    const bad = /text-(coral|amber|green)\b/;
    const classStrings = /["'`][^"'`\n]*["'`]/g;
    const offenders = ["app", "components"]
      .flatMap((d) => files(resolve(process.cwd(), d)))
      .filter((f) => {
        const src = readFileSync(f, "utf8");
        if (bad.test(src)) return true;
        return (src.match(classStrings) ?? []).some(
          (c) =>
            (/\bbg-lapis\b/.test(c) && /\btext-ink\b/.test(c)) ||
            (/\bbg-coral\b/.test(c) && /\btext-white\b/.test(c)),
        );
      });
    expect(offenders).toEqual([]);
  });

  it("leaves no old square corner (rounded-sm) outside the kit: corners come from the kit", () => {
    const kit = resolve(process.cwd(), "components/ui");
    const offenders = ["app", "components"]
      .flatMap((d) => files(resolve(process.cwd(), d)))
      .filter((f) => !f.startsWith(kit))
      .filter((f) => /\brounded-sm\b/.test(readFileSync(f, "utf8")))
      .map((f) =>
        f
          .slice(process.cwd().length + 1)
          .split("\\")
          .join("/"),
      );
    expect(offenders).toEqual([]);
  });
});
