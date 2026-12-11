import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import ProjectsPage from "@/app/[locale]/(portal)/projects/page";
import { noticesApi, type ProjectView } from "@/lib/notices-api";
import { overviewApi } from "@/lib/overview-api";
import { filterProjects, summariseProjects } from "@/lib/summaries/projects";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const project = (id: string, name: string, role: ProjectView["contract_role"]): ProjectView => ({
  id,
  name,
  code: `${name.slice(0, 2).toUpperCase()}-${id}`,
  created_at: "2026-01-01T00:00:00Z",
  contract_role: role,
});

// 3 contractor, 2 developer (employer, employer_agent), and one older response with no role
const PROJECTS: ProjectView[] = [
  project("1", "Tower A", "contractor"),
  project("2", "Tower B", "contractor"),
  project("3", "Road C", "contractor"),
  project("4", "Mall D", "employer"),
  project("5", "Villas E", "employer_agent"),
  { id: "6", name: "Old F", code: "OF-6", created_at: "2026-01-01T00:00:00Z" },
];

function renderPage(query = "") {
  window.history.replaceState(null, "", `/projects${query}`);
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<ProjectsPage />)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

type Late = { project_ids: string[] } | { unavailable: "not_licensed" };

function mockApis(late: Late | Promise<Late>) {
  vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
  return vi.spyOn(overviewApi, "getLateProjects").mockImplementation(() => Promise.resolve(late));
}

const bodyRows = () => within(screen.getByRole("table")).getAllByRole("row").slice(1);
const card = (label: string) => screen.getByRole("button", { name: new RegExp(label) });
const summary = () => screen.getByRole("region", { name: en.projects.summaryLabel });
const figure = (label: string) => within(summary()).getByText(label).closest("div")!.parentElement!;

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

describe("Projects summary functions", () => {
  it("counts roles and late projects, none when the late ones are unknown", () => {
    expect(summariseProjects(PROJECTS, new Set(["1", "4"]))).toEqual({
      total: 6,
      contractor: 4,
      developer: 2,
      behind: 2,
    });
    expect(summariseProjects(PROJECTS, null).behind).toBeNull();
  });

  it("filters by role, search and behind", () => {
    expect(filterProjects(PROJECTS, { role: "developer" }, null).map((p) => p.id)).toEqual([
      "4",
      "5",
    ]);
    expect(filterProjects(PROJECTS, { q: "tower" }, null)).toHaveLength(2);
    expect(filterProjects(PROJECTS, { q: "to-1" }, null).map((p) => p.id)).toEqual(["1"]);
    expect(filterProjects(PROJECTS, { behind: "1" }, new Set(["2"])).map((p) => p.id)).toEqual([
      "2",
    ]);
  });
});

describe("Projects cards", () => {
  it("cards match rows", async () => {
    mockApis({ project_ids: ["2"] });
    renderPage();
    await screen.findByRole("table");
    await screen.findByRole("button", { name: /Behind schedule/ });
    expect(figure("Projects")).toHaveTextContent("6");
    expect(figure("As contractor")).toHaveTextContent("4");
    expect(figure("As developer")).toHaveTextContent("2");
    expect(card("Behind schedule")).toHaveTextContent("1");
    expect(bodyRows()).toHaveLength(6);

    await userEvent.click(card("Behind schedule"));
    expect(window.location.search).toBe("?behind=1");
    expect(card("Behind schedule")).toHaveAttribute("aria-pressed", "true");
    expect(bodyRows()).toHaveLength(1);
    expect(bodyRows()[0]).toHaveTextContent("Tower B");
  });

  it("clicking Developer leaves employer and employer_agent rows, as many as the card says", async () => {
    mockApis({ project_ids: [] });
    renderPage();
    await screen.findByRole("table");
    const developer = card("As developer");
    await userEvent.click(developer);
    expect(window.location.search).toBe("?role=developer");
    expect(developer).toHaveAttribute("aria-pressed", "true");
    expect(bodyRows().map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual([
      "Mall D",
      "Villas E",
    ]);
    expect(developer).toHaveTextContent(String(bodyRows().length));
    await userEvent.click(developer);
    expect(bodyRows()).toHaveLength(6);
  });

  it("the role filter calls the developer side Developer, as Portfolio does", async () => {
    mockApis({ project_ids: [] });
    renderPage();
    await screen.findByRole("table");
    const options = screen.getAllByRole("option").map((o) => o.textContent);
    expect(options).toContain("Developer");
    expect(options).not.toContain("Developer (employer)");
  });

  it("with ?behind=1 the role cards count only late projects and match the rows", async () => {
    // late: Tower A (contractor), Road C (contractor), Mall D (developer)
    mockApis({ project_ids: ["1", "3", "4"] });
    renderPage("?behind=1");
    await screen.findByRole("table");
    expect(figure("Projects")).toHaveTextContent("3");
    expect(card("As contractor")).toHaveTextContent("2");
    expect(card("As developer")).toHaveTextContent("1");
    await userEvent.click(card("As contractor"));
    expect(bodyRows()).toHaveLength(2);
    expect(card("As contractor")).toHaveTextContent("2");
    expect(card("Behind schedule")).toHaveTextContent("2");
  });

  it("clicking As contractor leaves the contractor rows, including a project with no role", async () => {
    mockApis({ project_ids: [] });
    renderPage("?role=contractor");
    await screen.findByRole("table");
    expect(bodyRows()).toHaveLength(4);
    expect(card("As contractor")).toHaveAttribute("aria-pressed", "true");
  });

  it("opens ?role=contractor&q=Tower with the same rows", async () => {
    mockApis({ project_ids: ["2"] });
    renderPage("?role=contractor&q=Tower");
    await screen.findByRole("table");
    expect(bodyRows().map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual([
      "Tower A",
      "Tower B",
    ]);
  });

  it("opens ?behind=1 filtered, never showing every project while the late ones load", async () => {
    let finish!: (v: Late) => void;
    mockApis(new Promise<Late>((res) => (finish = res)));
    renderPage("?behind=1");
    await screen.findByRole("region", { name: en.projects.summaryLabel });
    expect(screen.queryByRole("table")).toBeNull();
    finish({ project_ids: ["3"] });
    await screen.findByRole("table");
    expect(bodyRows()).toHaveLength(1);
  });

  it("with ?behind=1 the cards show loading, not unfiltered totals, while the late ones load", async () => {
    let finish!: (v: Late) => void;
    mockApis(new Promise<Late>((res) => (finish = res)));
    renderPage("?behind=1");
    await screen.findByRole("region", { name: en.projects.summaryLabel });
    expect(within(summary()).getByTestId("skeleton-cards")).toBeInTheDocument();
    expect(within(summary()).queryByRole("button")).toBeNull();
    expect(screen.queryByTestId("chart-panel")).toBeNull();
    finish({ project_ids: ["3"] });
    await screen.findByRole("table");
    expect(within(summary()).queryByTestId("skeleton-cards")).toBeNull();
    expect(figure("Projects")).toHaveTextContent("1");
  });

  it("late not licensed: no Behind schedule card, the others stay", async () => {
    mockApis({ unavailable: "not_licensed" });
    renderPage();
    await screen.findByRole("table");
    await vi.waitFor(() => expect(within(summary()).queryByText("…")).toBeNull());
    expect(screen.queryByText("Behind schedule")).toBeNull();
    expect(figure("Projects")).toHaveTextContent("6");
    expect(figure("As contractor")).toHaveTextContent("4");
    expect(figure("As developer")).toHaveTextContent("2");
  });

  it("shows zeros, not a blank strip, for a company with no projects", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([]);
    vi.spyOn(overviewApi, "getLateProjects").mockResolvedValue({ project_ids: [] });
    renderPage();
    await screen.findByText(en.projects.empty.title);
    expect(figure("Projects")).toHaveTextContent("0");
  });
});
