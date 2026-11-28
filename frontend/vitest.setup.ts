import "@testing-library/jest-dom/vitest";
import { beforeEach } from "vitest";

import { clearCache } from "@/lib/cache";

// The response cache lives for the page; each test starts with it empty.
beforeEach(() => clearCache());
