import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ContractPage from "@/app/[locale]/(portal)/projects/[id]/contract/page";
import ProjectOverviewPage from "@/app/[locale]/(portal)/projects/[id]/overview/page";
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
  it("names the twelve tools and builds their addresses", () => {
    expect(PROJECT_TOOLS).toEqual([
      "overview",
      "schedule",
      "cost",
      "change-records",
      "correspondence",
      "contract",
      "tenders",
      "escrow",
      "escalation",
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
    const tabs = within(
      screen.getByRole("navigation", { name: en.contract.tabs.label }),
    ).getAllByRole("link");
    expect(tabs.map((t) => t.textContent)).toEqual(["Documents", "Register", "Letters"]);
    expect(tabs.map((t) => t.getAttribute("aria-current"))).toEqual(["page", null, null]);
    expect(screen.queryByRole("tab")).toBeNull();
    expect(tabs.map((t) => t.getAttribute("href"))).toEqual([
      "/projects/p1/contract?tab=documents",
      "/projects/p1/contract?tab=register",
      "/projects/p1/contract?tab=letters",
    ]);
    expect(await screen.findByRole("heading", { name: en.projects.contracts.title })).toBeVisible();
  });

  it("shows one <h1> on every tab: the screen's title, the tabs' own headings are h2", async () => {
    mockContractApi([contract()]);
    for (const tab of ["documents", "register", "letters"]) {
      const { unmount } = wrap(<ContractPage params={params({ id: "p1" })} />, `tab=${tab}`);
      // the tab's own heading has arrived
      await screen.findByRole("heading", {
        name: {
          documents: en.projects.contracts.title,
          register: "Main works",
          letters: en.letters.title,
        }[tab]!,
      });
      const h1 = screen.getAllByRole("heading", { level: 1 });
      expect(
        h1.map((h) => h.textContent),
        tab,
      ).toEqual([en.nav.tools.contract]);
      unmount();
    }
  });

  it("Documents and Letters: every table has a caption, still one h1", async () => {
    mockContractApi([contract()]);
    vi.spyOn(noticesApi, "listLetters").mockResolvedValue([
      {
        id: "l1",
        contract_id: "c1",
        project_id: "p1",
        title: "Letter one",
        created_at: "2026-11-01T00:00:00Z",
        reading_status: "done",
        event_count: 1,
        proposed_count: 1,
      } as never,
    ]);
    const { unmount } = wrap(<ContractPage params={params({ id: "p1" })} />, "tab=documents");
    await screen.findByRole("table");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(
      screen.getByRole("table", { name: en.projects.contracts.tableCaption }),
    ).toBeInTheDocument();
    unmount();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=letters");
    await screen.findByText("Letter one");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("table", { name: en.letters.tableCaption })).toBeInTheDocument();
  });

  it("opens the tab the address names; an unknown one falls back to Documents", async () => {
    mockContractApi([contract()]);
    const { unmount } = wrap(<ContractPage params={params({ id: "p1" })} />, "tab=letters");
    expect(screen.getByRole("link", { name: "Letters" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByRole("heading", { name: en.letters.title })).toBeVisible();
    unmount();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=nonsense");
    expect(screen.getByRole("link", { name: "Documents" })).toHaveAttribute("aria-current", "page");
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

  it("Register starts on the contract the address names, and the picker still works", async () => {
    mockContractApi([
      contract({ id: "c2", title: "Fit-out", is_main: false }),
      contract({ id: "c1", title: "Main works" }),
    ]);
    const user = userEvent.setup();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register&contract=c2");
    const picker = await screen.findByLabelText(en.contract.picker);
    expect(await screen.findByRole("heading", { name: "Fit-out" })).toBeVisible();
    expect(picker).toHaveValue("c2");
    expect(noticesApi.getRegister).toHaveBeenCalledWith("c2");
    await user.selectOptions(picker, "c1");
    expect(await screen.findByRole("heading", { name: "Main works" })).toBeVisible();
  });

  it("Register falls back to the main contract when the address names another project's", async () => {
    mockContractApi([
      contract({ id: "c2", title: "Fit-out", is_main: false }),
      contract({ id: "c1", title: "Main works" }),
    ]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register&contract=elsewhere");
    expect(await screen.findByRole("heading", { name: "Main works" })).toBeVisible();
    expect(await screen.findByLabelText(en.contract.picker)).toHaveValue("c1");
  });

  it("Documents links each contract to its register on the Contract screen", async () => {
    mockContractApi([contract({ id: "c1", title: "Main works" })]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=documents");
    expect(
      await screen.findByRole("link", { name: en.projects.contracts.openRegister }),
    ).toHaveAttribute("href", "/projects/p1/contract?tab=register&contract=c1");
  });

  it("Register says so when the project has no contract", async () => {
    mockContractApi([]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register");
    expect(await screen.findByText(en.contract.noContract)).toBeVisible();
  });

  it("names the tabs in Arabic", () => {
    mockContractApi([]);
    wrap(<ContractPage params={params({ id: "p1" })} />, "", "ar");
    expect(
      within(screen.getByRole("navigation", { name: ar.contract.tabs.label }))
        .getAllByRole("link")
        .map((t) => t.textContent),
    ).toEqual([ar.contract.tabs.documents, ar.contract.tabs.register, ar.contract.tabs.letters]);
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
    expect(
      within(screen.getByRole("navigation", { name: en.contract.tabs.label }))
        .getAllByRole("link")
        .map((t) => t.textContent),
    ).toEqual(["Documents"]);
    expect(screen.getByRole("link", { name: "Documents" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByRole("heading", { name: en.projects.contracts.title })).toBeVisible();
    unmount();
    wrap(<ContractPage params={params({ id: "p1" })} />, "tab=register", "en", noNotices());
    expect(screen.getByRole("link", { name: "Documents" })).toHaveAttribute("aria-current", "page");
    expect(noticesApi.getRegister).not.toHaveBeenCalled();
  });

  it("shows all three tabs with Notices", () => {
    mockContractApi([contract()]);
    wrap(<ContractPage params={params({ id: "p1" })} />);
    expect(
      within(screen.getByRole("navigation", { name: en.contract.tabs.label })).getAllByRole("link"),
    ).toHaveLength(3);
  });
});

describe("links go straight to the screens", () => {
  it("the register's back link opens the project's Contract screen", async () => {
    mockContractApi([contract({ project_id: "p 1" })]);
    wrap(<RegisterPage params={params({ id: "c1" })} />);
    const back = await screen.findByRole("link", { name: en.register.backToProject });
    expect(back).toHaveAttribute("href", "/projects/p%201/contract");
  });
});
