import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PortfolioPage from "@/app/[locale]/(portal)/portfolio/page";
import ProjectOverviewPage from "@/app/[locale]/(portal)/projects/[id]/overview/page";
import { overviewApi, type ProjectOverview } from "@/lib/overview-api";
import { pmoAgentApi } from "@/lib/pmo-agent-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getProfile: vi.fn(async () => null),
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));
// The page's own blocks are not under test here; only the button and the drawer it opens.
vi.mock("@/components/overview/ProjectHero", () => ({ ProjectHero: () => <div /> }));
vi.mock("@/components/overview/ProjectTools", () => ({ ProjectTools: () => <div /> }));
vi.mock("@/components/overview/ProjectDashboard", () => ({ ProjectDashboard: () => <div /> }));

function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const OPEN_PMO = entitlements();
const NO_PMO = entitlements({}, { pmo: { licensed: false, readable: false } });

let listConversations: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  listConversations = vi.spyOn(pmoAgentApi, "listConversations").mockResolvedValue([]);
});
afterEach(() => vi.restoreAllMocks());

function renderOverview(ent: ReturnType<typeof entitlements>, locale: "en" | "ar" = "en") {
  vi.spyOn(overviewApi, "getProjectOverview").mockResolvedValue({
    project_id: "p1",
    name: "Tower A",
  } as ProjectOverview);
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(<ProjectOverviewPage params={params({ id: "p1" })} />, ent)}
    </NextIntlClientProvider>,
  );
}

function renderPortfolio(ent: ReturnType<typeof entitlements>) {
  vi.spyOn(overviewApi, "getPortfolioTable").mockResolvedValue([]);
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SearchParamsContext.Provider value={new URLSearchParams("") as never}>
        {withEntitlements(<PortfolioPage />, ent)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

describe("Ask the PMO Agent: project overview", () => {
  it("shows the button when PMO is readable and opens the agent for this project", async () => {
    renderOverview(OPEN_PMO);
    const button = await screen.findByRole("button", { name: "Ask the PMO Agent" });
    await userEvent.click(button);
    expect(await screen.findByRole("dialog")).toBeVisible();
    expect(listConversations).toHaveBeenCalledWith("p1");
  });

  it("hides the button when PMO is not licensed", async () => {
    renderOverview(NO_PMO);
    await screen.findByTestId("project-overview");
    await waitFor(() => expect(screen.queryByTestId("overview-skeleton")).toBeNull());
    expect(screen.queryByRole("button", { name: "Ask the PMO Agent" })).toBeNull();
  });

  it("is labelled in Arabic", async () => {
    renderOverview(OPEN_PMO, "ar");
    expect(await screen.findByRole("button", { name: ar.pmoAgent.ask })).toBeVisible();
  });
});

describe("Ask the PMO Agent: portfolio", () => {
  it("shows the button when PMO is readable and opens the agent for the portfolio", async () => {
    renderPortfolio(OPEN_PMO);
    await userEvent.click(await screen.findByRole("button", { name: "Ask the PMO Agent" }));
    expect(await screen.findByRole("dialog")).toBeVisible();
    expect(listConversations).toHaveBeenCalledWith(null);
  });

  it("hides the button when PMO is not licensed", async () => {
    renderPortfolio(NO_PMO);
    await screen.findByTestId("portfolio");
    expect(screen.queryByRole("button", { name: "Ask the PMO Agent" })).toBeNull();
  });
});
