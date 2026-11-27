import { act, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ChangeRecordsPage from "@/app/[locale]/(portal)/projects/[id]/change-records/page";
import ContractPage from "@/app/[locale]/(portal)/projects/[id]/contract/page";
import CorrespondencePage from "@/app/[locale]/(portal)/projects/[id]/correspondence/page";
import MailPage from "@/app/[locale]/(portal)/projects/[id]/correspondence/[mailId]/page";
import CostPage from "@/app/[locale]/(portal)/projects/[id]/cost/page";
import DeadlinesPage from "@/app/[locale]/(portal)/projects/[id]/deadlines/page";
import ImportPage from "@/app/[locale]/(portal)/projects/[id]/imports/[importId]/page";
import ImportsPage from "@/app/[locale]/(portal)/projects/[id]/imports/page";
import SchedulePage from "@/app/[locale]/(portal)/projects/[id]/schedule/page";
import SettingsPage from "@/app/[locale]/(portal)/projects/[id]/settings/page";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import type { PmoProjectView } from "@/lib/pmo-api";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const PROJECT: PmoProjectView = {
  id: "p1",
  name: "Tower A",
  code: "TA-01",
  contract_role: "employer",
  created_at: "2026-01-01T00:00:00Z",
};

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const P = params({ id: "p1" });
const PAGES: { name: string; tool: keyof typeof en.nav.tools; page: () => React.ReactElement; ownTitle?: boolean }[] = [
  { name: "Schedule", tool: "schedule", page: () => <SchedulePage params={P} /> },
  { name: "Cost", tool: "cost", page: () => <CostPage params={P} /> },
  { name: "Change records", tool: "change-records", page: () => <ChangeRecordsPage params={P} /> },
  { name: "Correspondence", tool: "correspondence", page: () => <CorrespondencePage params={P} /> },
  {
    name: "A letter",
    tool: "correspondence",
    page: () => <MailPage params={params({ id: "p1", mailId: "m1" })} />,
  },
  { name: "Contract & letters", tool: "contract", page: () => <ContractPage params={P} /> },
  { name: "Imports", tool: "imports", page: () => <ImportsPage params={P} /> },
  {
    name: "An import",
    tool: "imports",
    page: () => <ImportPage params={params({ id: "p1", importId: "i1" })} />,
  },
  { name: "Settings", tool: "settings", page: () => <SettingsPage params={P} /> },
  // its list has its own title, shared with the company-wide Deadlines screen
  { name: "Deadlines", tool: "deadlines", page: () => <DeadlinesPage params={P} />, ownTitle: true },
];

afterEach(() => vi.restoreAllMocks());

describe("each project tool page has exactly one <h1>", () => {
  it.each(PAGES)("$name", async ({ tool, page, ownTitle }) => {
    // every call fails: the title must not wait for data
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline"));
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        <SearchParamsContext.Provider value={new URLSearchParams("") as never}>
          {withEntitlements(
            <PmoProjectContext.Provider
              value={{ project: PROJECT, setProject: () => {}, error: null }}
            >
              <Suspense fallback={null}>{page()}</Suspense>
            </PmoProjectContext.Provider>,
          )}
        </SearchParamsContext.Provider>
      </NextIntlClientProvider>,
    );
    const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));
    for (const when of ["first paint", "after the calls fail"]) {
      const h1 = screen.getAllByRole("heading", { level: 1 });
      expect(h1, when).toHaveLength(1);
      if (!ownTitle) {
        expect(h1[0], when).toHaveTextContent(en.nav.tools[tool]);
        expect(screen.getByText("Tower A"), when).toBeInTheDocument();
      }
      await settle();
    }
  });
});
