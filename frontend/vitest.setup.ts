import "@testing-library/jest-dom/vitest";
import { beforeEach } from "vitest";

import { clearCache } from "@/lib/cache";
import { resetGuideCache } from "@/lib/guide-state";

beforeEach(() => {
  // The response cache lives for the page; each test starts with it empty.
  clearCache();
  // Screens are tested as a returning user sees them: every guide folded. The guide's own
  // tests (screen-guide.test.tsx) clear this first.
  try {
    window.localStorage.setItem("manara.guides.folded", "all");
  } catch {
    // no DOM storage in this environment
  }
  resetGuideCache();
});
