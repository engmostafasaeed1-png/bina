import { describe, expect, it } from "vitest";

import { isLocale, localeDirection, routing } from "@/i18n/routing";

// localeDirection is what app/[locale]/layout.tsx puts on <html dir>.
describe("locale to dir mapping", () => {
  it("maps ar to rtl and en to ltr", () => {
    expect(localeDirection("ar")).toBe("rtl");
    expect(localeDirection("en")).toBe("ltr");
  });
  it("routes /en and /ar with en as default", () => {
    expect(routing.locales).toEqual(["en", "ar"]);
    expect(routing.defaultLocale).toBe("en");
    expect(isLocale("ar")).toBe(true);
    expect(isLocale("fr")).toBe(false);
  });
});
