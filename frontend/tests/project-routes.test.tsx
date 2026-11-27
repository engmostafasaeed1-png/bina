import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ContractPage from "@/app/[locale]/(portal)/projects/[id]/contract/page";
import ProjectOverviewPage from "@/app/[locale]/(portal)/projects/[id]/overview/page";
import { ProjectSwitcher } from "@/components/notices/ProjectSwitcher";
import { PmoTabs } from "@/components/pmo/PmoTabs";
import RegisterPage from "@/app/[locale]/(portal)/contracts/[id]/register/page";
import { PROJECT_TOOLS, projectHref } from "@/lib/nav";
import { noticesApi, type ContractView } from "@/lib/notices-api";
import { overviewApi } from "@/lib/overview-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/contract",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

function wrap(
  ui: React.ReactElement,
  query = "",
  locale: "en" | "ar" = "en",
  ent = entitlements(),
) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<Suspense fallback={null}>{ui}</Suspense>, ent)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const contract = (over: Partial<ContractView> = {}): ContractView => ({
  id: "c1",
  project_id: "p1",
  title: "Main works",
  form: "fidic_2017_red",
  governing_language: "en",
  governing_law: "SA",
  is_main: true,
  documents: [],
  has_general_conditions: false,
  ...over,
});

function mockContractApi(contracts: ContractView[]) {
  vi.spyOn(noticesApi, "listProjects").mockResolvedValue([
    { id: "p1", name: "Tower A", code: "TA", created_at: "2026-11-01T00:00:00Z" },
  ]);
  vi.spyOn(noticesApi, "listContracts").mockResolvedValue(contracts);
  vi.spyOn(noticesApi, "listLetters").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listEvents").mockResolvedValue([]);
  vi.spyOn(noticesApi, "getContract").mockImplementation(
    async (id) => contracts.find((c) => c.id === id) ?? contracts[0],
  );
  vi.spyOn(noticesApi, "getRegister").mockImplementation(async (id) => ({
    contract_id: id,
    register: null,
    duties: [],
    previous_confirmed: [],
    unmatched_checklist: [],
    checklist_available: false,
    checklists_verified: false,
    checklist_message: null,
    current_version: null,
    read_for_role: null,
  }));
}

afterEach(() => vi.restoreAllMocks());

describe("project addresses", () => {
  it("names the nine tools and builds their addresses", () => {
    expect(PROJECT_TOOLS).toEqual([
      "overview",
      "schedule",
      "cost",
      "change-records",
      "correspondence",
      "contract",
      "deadlines",
      "imports",
      "settings",
    ]);
    expect(projectHref("p1", "cost")).toBe("/projects/p1/cost");
    expect(projectHref("a/b", "change-records")).toBe("/projects/a%2Fb/change-records");
  });
});

describe("Contract screen", () => {
  it("has the tabs Documents, Register and Letters, Documents by default", async () => {
    mockContractApi([contract()]);
    wrap(<ContractPage params={params({ id: "p1" })} />);
    const tabs = within(screen.getByRole("tablist")).getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Documents", "Register", "Letters"]);
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["true", "false", "false"]);
    expect(tabs.map((t) => t.getAttribute("href"))).toEqual([
      "/projects/p1/contract?tab=documents",
      "/projects/p1/contract?tab=register",
      "/projects/p1/contract?tab=letters",
    ]);
    expect(await screen.findByRole("heading", { name: en.projects.contracts.title })).toBeVisible();
  });

  it("opens the tab the address names; an unknown one falls back to Documents", async () => {
    mockContractApi([contract()]);
    const { unmount } = wrap(<ContractPage params={params({ id: "p1" })} />, "tab=letters");
    expect(screen.getByRole("tab", { name: "Letters" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: en.letters.title })).toBeVisible();
    unmount();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=nonsense");
    expect(screen.getByRole("tab", { name: "Documents" })).toHaveAttribute("aria-selected", "true");
  });

  it("Register shows the contract's register, no picker for one contract", async () => {
    mockContractApi([contract()]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register");
    expect(await screen.findByRole("heading", { name: "Main works" })).toBeVisible();
    expect(screen.queryByLabelText(en.contract.picker)).not.toBeInTheDocument();
  });

  it("Register offers a contract picker when there are several", async () => {
    mockContractApi([
      contract({ id: "c2", title: "Fit-out", is_main: false }),
      contract({ id: "c1", title: "Main works" }),
    ]);
    const user = userEvent.setup();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register");
    const picker = await screen.findByLabelText(en.contract.picker);
    // the main contract first
    expect(
      within(picker)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Main works", "Fit-out"]);
    expect(await screen.findByRole("heading", { name: "Main works" })).toBeVisible();
    await user.selectOptions(picker, "c2");
    expect(await screen.findByRole("heading", { name: "Fit-out" })).toBeVisible();
    expect(noticesApi.getRegister).toHaveBeenCalledWith("c2");
  });

  it("Register says so when the project has no contract", async () => {
    mockContractApi([]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register");
    expect(await screen.findByText(en.contract.noContract)).toBeVisible();
  });

  it("names the tabs in Arabic", () => {
    mockContractApi([]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "", "ar");
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      ar.contract.tabs.documents,
      ar.contract.tabs.register,
      ar.contract.tabs.letters,
    ]);
  });
});

describe("project tabs", () => {
  const links = () => screen.getAllByRole("link").map((a) => a.getAttribute("href"));

  it("shows every tool to a company with PMO and Notices, at the new addresses", () => {
    wrap(<PmoTabs projectId="p1" />);
    expect(links()).toEqual([
      "/projects/p1/overview",
      "/projects/p1/schedule",
      "/projects/p1/correspondence",
      "/projects/p1/change-records",
      "/projects/p1/cost",
      "/projects/p1/contract",
      "/projects/p1/deadlines",
      "/projects/p1/imports",
      "/projects/p1/settings",
    ]);
    expect(screen.getByRole("link", { name: "Contract & letters" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("leaves out the PMO tools when the company cannot read PMO", () => {
    wrap(
      <PmoTabs projectId="p1" />,
      "",
      "en",
      entitlements({}, { pmo: { licensed: false, readable: false } }),
    );
    expect(links()).toEqual([
      "/projects/p1/overview",
      "/projects/p1/contract",
      "/projects/p1/deadlines",
    ]);
  });

  it("leaves out Deadlines when the company cannot read Notices", () => {
    wrap(
      <PmoTabs projectId="p1" />,
      "",
      "en",
      entitlements({}, { notices_claims: { licensed: false, readable: false } }),
    );
    expect(links()).not.toContain("/projects/p1/deadlines");
    expect(links()).toContain("/projects/p1/overview");
  });
});

describe("project overview", () => {
  it("loads this project's overview for any reader, not only admins", async () => {
    const get = vi.spyOn(overviewApi, "getProjectOverview").mockRejectedValue(new Error("stop"));
    wrap(<ProjectOverviewPage params={params({ id: "p1" })} />);
    await waitFor(() => expect(get).toHaveBeenCalledWith("p1"));
  });
});

describe("Contract tabs follow the licence", () => {
  const noNotices = () =>
    entitlements({}, { notices_claims: { licensed: false, readable: false } });

  it("shows only Documents without Notices, and a register or letters address falls back", async () => {
    mockContractApi([contract()]);
    const { unmount } = wrap(
      <ContractPage params={params({ id: "p1" })} />,
      "tab=letters",
      "en",
      noNotices(),
    );
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Documents"]);
    expect(screen.getByRole("tab", { name: "Documents" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: en.projects.contracts.title })).toBeVisible();
    unmount();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register", "en", noNotices());
    expect(screen.getByRole("tab", { name: "Documents" })).toHaveAttribute("aria-selected", "true");
    expect(noticesApi.getRegister).not.toHaveBeenCalled();
  });

  it("shows all three tabs with Notices", () => {
    mockContractApi([contract()]);
    wrap(<ContractPage params={params({ id: "p1" })} />);
    expect(screen.getAllByRole("tab")).toHaveLength(3);
  });
});

describe("links go straight to the screens", () => {
  it("the register's back link opens the project's Contract screen", async () => {
    mockContractApi([contract({ project_id: "p 1" })]);
    wrap(<RegisterPage params={params({ id: "c1" })} />);
    const back = await screen.findByRole("link", { name: en.register.backToProject });
    expect(back).toHaveAttribute("href", "/projects/p%201/contract");
  });

  it("the project switcher opens a project's Overview", async () => {
    mockContractApi([]);
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([
      { id: "p1", name: "Tower A", code: "TA", created_at: "2026-11-01T00:00:00Z" },
    ]);
    const user = userEvent.setup();
    wrap(<ProjectSwitcher />);
    await user.click(screen.getByRole("button"));
    expect(await screen.findByRole("link", { name: /Tower A/ })).toHaveAttribute(
      "href",
      "/projects/p1/overview",
    );
  });
});
