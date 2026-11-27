import { describe, expect, it } from "vitest";

import { indexTone } from "@/lib/status";

describe("indexTone", () => {
  it("maps performance indices to tones", () => {
    expect(indexTone("0.94")).toBe("red");
    expect(indexTone("0.95")).toBe("amber");
    expect(indexTone("0.99")).toBe("amber");
    expect(indexTone("1.00")).toBe("neutral");
    expect(indexTone(null)).toBe("neutral");
    expect(indexTone("")).toBe("neutral");
    expect(indexTone("  ")).toBe("neutral");
  });
});
