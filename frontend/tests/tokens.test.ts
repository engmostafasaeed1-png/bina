import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "styles/tokens.css"), "utf8");

describe("design tokens", () => {
  it.each([
    ["--color-ink", "#14181b"],
    ["--color-safety", "#f5b301"],
    ["--color-concrete", "#e9e8e4"],
    ["--color-surface", "#ffffff"],
    ["--color-steel", "#1d4e89"],
    ["--color-urgent", "#c62f2f"],
    ["--color-soon", "#e07b24"],
    ["--color-done", "#2f8f5b"],
  ])("defines %s as %s", (name, value) => {
    expect(css).toMatch(new RegExp(`${name}:\\s*${value}`, "i"));
  });

  it("defines dark theme overrides", () => {
    const dark = css.slice(css.search(/\[data-theme="?dark"?\]/));
    expect(dark).toMatch(/--color-concrete:\s*#1c1f22/i);
    expect(dark).toMatch(/--color-surface:\s*#25292d/i);
    expect(dark).toMatch(/--color-text:\s*#eceae4/i);
  });
});
