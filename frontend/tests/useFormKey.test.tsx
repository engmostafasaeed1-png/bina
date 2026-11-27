import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useFormKey } from "@/lib/useFormKey";

describe("useFormKey", () => {
  it("changes when the address moves on its own", () => {
    const { result, rerender } = renderHook(({ text }) => useFormKey(text), {
      initialProps: { text: "a" },
    });
    expect(result.current.key).toBe(0);
    rerender({ text: "b" });
    expect(result.current.key).toBe(1);
    rerender({ text: "b" });
    expect(result.current.key).toBe(1);
    rerender({ text: "a" });
    expect(result.current.key).toBe(2);
  });

  it("stays when the form applied the change itself, and moves again on the next Back", () => {
    const { result, rerender } = renderHook(({ text }) => useFormKey(text), {
      initialProps: { text: "a" },
    });
    act(() => result.current.markApplied("b"));
    rerender({ text: "b" });
    expect(result.current.key).toBe(0);
    // Back to "a": not applied by the form
    rerender({ text: "a" });
    expect(result.current.key).toBe(1);
  });

  it("an apply that changes nothing does not swallow a later move", () => {
    const { result, rerender } = renderHook(({ text }) => useFormKey(text), {
      initialProps: { text: "a" },
    });
    act(() => result.current.markApplied("a"));
    rerender({ text: "c" });
    expect(result.current.key).toBe(1);
  });
});
