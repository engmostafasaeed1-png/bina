import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FilterBar } from "@/components/ui/FilterBar";
import { SummaryStrip } from "@/components/ui/SummaryStrip";
import { useListFilters } from "@/lib/useListFilters";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

afterEach(() => window.history.replaceState(null, "", "/"));

const withAddress = (query: string) =>
  function Wrapper({ children }: { children: React.ReactNode }) {
    return (
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {children}
      </SearchParamsContext.Provider>
    );
  };

const SPEC = {
  status: { kind: "enum", values: ["open", "closed"] },
  from: { kind: "date" },
  to: { kind: "date" },
  flag: { kind: "flag" },
  q: { kind: "text" },
} as const;

function setup(query: string) {
  window.history.replaceState(null, "", `/list${query}`);
  return renderHook(() => useListFilters(SPEC), { wrapper: withAddress(query.replace(/^\?/, "")) });
}

describe("useListFilters", () => {
  it("ignores bad values", () => {
    const { result } = setup("?status=bogus&from=2026-13-40&flag=yes");
    expect(result.current.filters).toEqual({});
    expect(result.current.active).toBe(false);
  });

  it("keeps good values", () => {
    const { result } = setup("?status=open&from=2026-11-01&flag=1&q=slab");
    expect(result.current.filters).toEqual({
      status: "open",
      from: "2026-11-01",
      flag: "1",
      q: "slab",
    });
    expect(result.current.active).toBe(true);
    expect(result.current.query).toBe("?status=open&from=2026-11-01&flag=1&q=slab");
  });

  it("ignores text with a null or other control character", () => {
    const { result } = setup("?q=a%00b&status=open");
    expect(result.current.filters).toEqual({ status: "open" });
    const tab = setup("?q=a%09b");
    expect(tab.result.current.filters).toEqual({});
  });

  it("treats a search of spaces only as no search", () => {
    const { result } = setup("?q=%20%20&status=open");
    expect(result.current.filters).toEqual({ status: "open" });
    const blank = setup("?q=%20");
    expect(blank.result.current.active).toBe(false);
    expect(blank.result.current.query).toBe("");
  });

  it("keeps Arabic and punctuation in text", () => {
    const { result } = setup("?q=%D8%AE%D8%B1%D8%B3%D8%A7%D9%86%D8%A9%20-%2050%25");
    expect(result.current.filters).toEqual({ q: "خرسانة - 50%" });
  });

  it("drops a reversed range", () => {
    const { result } = setup("?from=2026-11-30&to=2026-11-01");
    expect(result.current.filters).not.toHaveProperty("from");
    expect(result.current.filters).not.toHaveProperty("to");
  });

  it("set resets the pager", () => {
    const { result } = setup("?offset=100&q=a");
    act(() => result.current.set({ status: "open" }));
    const params = new URLSearchParams(window.location.search);
    expect(params.get("status")).toBe("open");
    expect(params.get("q")).toBe("a");
    expect(params.has("offset")).toBe(false);
  });

  it("clear removes only spec keys", () => {
    const { result } = setup("?status=open&tab=links");
    act(() => result.current.clear());
    expect(window.location.search).toBe("?tab=links");
    expect(result.current.filters).toEqual({});
  });
});

function renderIntl(ui: React.ReactElement, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ui}
    </NextIntlClientProvider>,
  );
}

describe("SummaryStrip", () => {
  it("toggles", () => {
    const onToggle = vi.fn();
    const { rerender } = renderIntl(
      <SummaryStrip
        label="Summary"
        cards={[{ key: "a", label: "Open", value: 3, tone: "amber", onToggle, pressed: false }]}
      />,
    );
    const button = screen.getByRole("button", { name: /Open/ });
    expect(button).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledTimes(1);
    rerender(
      <NextIntlClientProvider locale="en" messages={en}>
        <SummaryStrip
          label="Summary"
          cards={[{ key: "a", label: "Open", value: 3, tone: "amber", onToggle, pressed: true }]}
        />
      </NextIntlClientProvider>,
    );
    expect(screen.getByRole("button", { name: /Open/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("a card that only jumps (no pressed state) is a plain button", () => {
    renderIntl(
      <SummaryStrip
        label="Summary"
        cards={[{ key: "a", label: "Budget", value: 3, tone: "lapis", onToggle: vi.fn() }]}
      />,
    );
    expect(screen.getByRole("button", { name: /Budget/ })).not.toHaveAttribute("aria-pressed");
  });

  it("is a labelled region and shows skeletons while loading", () => {
    renderIntl(
      <SummaryStrip
        label="Summary"
        loading
        cards={[{ key: "a", label: "Open", value: 3, tone: "amber" }]}
      />,
    );
    expect(screen.getByRole("region", { name: "Summary" })).toBeInTheDocument();
    expect(screen.getByTestId("skeleton-cards")).toBeInTheDocument();
    expect(screen.queryByText("Open")).toBeNull();
  });

  it("groups thousands in English", () => {
    renderIntl(
      <SummaryStrip label="S" cards={[{ key: "a", label: "Open", value: 1234, tone: "green" }]} />,
    );
    expect(screen.getByText("1,234")).toBeInTheDocument();
  });

  it("uses Latin digits in Arabic", () => {
    renderIntl(
      <SummaryStrip label="S" cards={[{ key: "a", label: "مفتوح", value: 1234, tone: "green" }]} />,
      "ar",
    );
    const value = screen.getByText(/[0-9]/);
    expect(value.textContent).toBe("1,234");
    expect(value.textContent).toMatch(/^[0-9,]+$/);
  });
});

describe("FilterBar", () => {
  it("clears when active", () => {
    const onClear = vi.fn();
    renderIntl(
      <FilterBar active onClear={onClear}>
        <span>child</span>
      </FilterBar>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("has no clear button when not active", () => {
    renderIntl(
      <FilterBar active={false} onClear={vi.fn()}>
        <span>child</span>
      </FilterBar>,
    );
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
  });
});
