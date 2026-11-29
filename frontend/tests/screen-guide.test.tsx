import { act, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PageHeader } from "@/components/ui/PageHeader";
import { resetGuideCache } from "@/lib/guide-state";
import { GUIDES, stepHref, type GuideKey } from "@/lib/guides";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const KEY = "manara.guides.folded";

function renderHeader(guide: { screen: GuideKey; projectId?: string }, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <PageHeader title="Imports" guide={guide} />
    </NextIntlClientProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  resetGuideCache();
});
afterEach(() => {
  window.localStorage.clear();
  resetGuideCache();
});

describe("ScreenGuide", () => {
  it("shows the value, what to expect and three numbered steps on a first visit", () => {
    renderHeader({ screen: "imports", projectId: "p1" });
    const guide = screen.getByRole("region", { name: "How this screen helps you" });
    expect(guide).toHaveTextContent(en.guide.imports.value);
    expect(guide).toHaveTextContent(en.guide.imports.expect);
    const steps = guide.querySelectorAll("ol > li");
    expect(steps).toHaveLength(3);
    expect(steps[0]).toHaveTextContent(en.guide.imports.s1);
    expect(screen.getByRole("link", { name: `Go there: ${en.guide.imports.s1}` })).toHaveAttribute(
      "href",
      "/projects/p1/settings",
    );
    expect(screen.queryByRole("button", { name: "How it works" })).toBeNull();
  });

  it("folds with Got it, remembers it, and opens again from How it works", () => {
    const first = renderHeader({ screen: "imports", projectId: "p1" });
    fireEvent.click(screen.getByRole("button", { name: "Got it" }));
    expect(screen.queryByTestId("screen-guide")).toBeNull();
    expect(JSON.parse(window.localStorage.getItem(KEY)!)).toEqual(["imports"]);

    first.unmount();
    resetGuideCache();
    renderHeader({ screen: "imports", projectId: "p1" });
    expect(screen.queryByTestId("screen-guide")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    expect(screen.getByTestId("screen-guide")).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem(KEY)!)).toEqual([]);
  });

  it("folds per screen: another screen's guide stays open", () => {
    window.localStorage.setItem(KEY, JSON.stringify(["imports"]));
    renderHeader({ screen: "schedule", projectId: "p1" });
    expect(screen.getByTestId("screen-guide")).toHaveTextContent(en.guide.schedule.value);
  });

  it("stays folded everywhere when all guides are folded", () => {
    window.localStorage.setItem(KEY, "all");
    renderHeader({ screen: "portfolio" });
    expect(screen.queryByTestId("screen-guide")).toBeNull();
    expect(screen.getByRole("button", { name: "How it works" })).toBeInTheDocument();
  });

  it("opens when storage is blocked", () => {
    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    renderHeader({ screen: "portfolio" });
    expect(screen.getByTestId("screen-guide")).toBeInTheDocument();
    spy.mockRestore();
  });

  it("drops a project link when there is no project", () => {
    renderHeader({ screen: "deadlines" });
    expect(
      screen.getByRole("link", { name: `Go there: ${en.guide.deadlines.s1}` }),
    ).toHaveAttribute("href", "/documents");
    expect(stepHref(GUIDES.cost.steps[0], undefined)).toBeNull();
  });

  it("speaks Arabic", () => {
    renderHeader({ screen: "cost", projectId: "p1" }, "ar");
    expect(screen.getByRole("region", { name: "كيف تساعدك هذه الشاشة" })).toHaveTextContent(
      ar.guide.cost.value,
    );
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "فهمت" }));
    });
    expect(screen.getByRole("button", { name: "طريقة العمل" })).toBeInTheDocument();
  });

  it("has every guide's words in both languages", () => {
    const fields = ["value", "expect", "s1", "s1Body", "s2", "s2Body", "s3", "s3Body"] as const;
    for (const key of Object.keys(GUIDES) as GuideKey[]) {
      for (const f of fields) {
        expect(en.guide[key][f], `en ${key}.${f}`).toBeTruthy();
        expect(ar.guide[key][f], `ar ${key}.${f}`).toBeTruthy();
      }
    }
  });
});
