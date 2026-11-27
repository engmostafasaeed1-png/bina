import { act, renderHook } from "@testing-library/react";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { afterEach, describe, expect, it } from "vitest";

import { readQuery, useQueryState, withQuery } from "@/lib/useQueryState";

afterEach(() => window.history.replaceState(null, "", "/"));

describe("query helpers", () => {
  it("reads only the given keys' non-empty values", () => {
    const params = new URLSearchParams("q=slab&offset=&project=p1&other=x");
    expect(readQuery(params, ["q", "offset", "project"])).toEqual({ q: "slab", project: "p1" });
    expect(readQuery(null, ["q"])).toEqual({});
  });

  it("applies changes and drops empty values", () => {
    expect(withQuery("?a=1&b=2", { b: null, c: "3" })).toBe("?a=1&c=3");
    expect(withQuery("a=1", { a: "" })).toBe("");
    expect(withQuery("", { q: "two words" })).toBe("?q=two+words");
  });
});

describe("useQueryState", () => {
  const withAddress = (query: string) =>
    function Wrapper({ children }: { children: React.ReactNode }) {
      return (
        <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
          {children}
        </SearchParamsContext.Provider>
      );
    };

  it("starts from the address and writes changes back, keeping other keys", () => {
    window.history.replaceState(null, "", "/mail?project=p1&q=slab");
    const { result } = renderHook(() => useQueryState(["q", "offset"] as const), {
      wrapper: withAddress("project=p1&q=slab"),
    });
    expect(result.current.values).toEqual({ q: "slab" });
    expect(result.current.query).toBe("?q=slab");

    act(() => result.current.set({ offset: "50", q: null }));
    expect(result.current.values).toEqual({ offset: "50" });
    expect(result.current.query).toBe("?offset=50");
    expect(window.location.pathname).toBe("/mail");
    expect(window.location.search).toBe("?project=p1&offset=50");
  });

  it("works without a router (a local copy)", () => {
    const { result } = renderHook(() => useQueryState(["q"] as const));
    expect(result.current.values).toEqual({});
    act(() => result.current.set({ q: "rebar" }));
    expect(result.current.values).toEqual({ q: "rebar" });
  });

  it("follows the address when it changes", () => {
    let query = "q=one";
    const { result, rerender } = renderHook(() => useQueryState(["q"] as const), {
      wrapper: ({ children }) => (
        <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
          {children}
        </SearchParamsContext.Provider>
      ),
    });
    expect(result.current.values).toEqual({ q: "one" });
    query = "q=two";
    rerender();
    expect(result.current.values).toEqual({ q: "two" });
  });
});
