import { render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import ProjectsPage from "@/app/[locale]/(portal)/projects/page";
import { getAccessToken } from "@/lib/auth";
import { noticesApi, type ProjectView } from "@/lib/notices-api";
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

const PROJECTS: ProjectView[] = [
  {
    id: "p1",
    name: "Tower A",
    code: "TA-01",
    created_at: "2026-01-01T00:00:00Z",
    contract_role: "employer",
  },
  {
    id: "p2",
    name: "Mall B",
    code: "MB-02",
    created_at: "2026-02-01T00:00:00Z",
    contract_role: "employer_agent",
  },
  {
    id: "p3",
    name: "Road C",
    code: "RC-03",
    created_at: "2026-03-01T00:00:00Z",
    contract_role: "contractor",
  },
  // older responses carry no role: then contractor
  { id: "p/4", name: "Old D", code: "OD-04", created_at: "2026-04-01T00:00:00Z" },
];

function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}

function page() {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      {withEntitlements(<ProjectsPage />)}
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("All projects", () => {
  it("is one h1 over one table with a caption, columns and a role pill per project", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
    page();
    const table = await screen.findByRole("table");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.projects.title);
    expect(table.querySelector("caption")).toHaveTextContent(en.projects.tableCaption);
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      en.projects.columns.name,
      en.projects.columns.code,
      en.pmo.projects.columns.role,
      en.projects.columns.created,
    ]);
    const rows = within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row");
    expect(rows).toHaveLength(4);
    const roles = rows.map((r) => within(r).getAllByRole("cell")[2].textContent);
    expect(roles).toEqual([
      en.projectOverview.roles.employer,
      en.projectOverview.roles.employer_agent,
      en.projectOverview.roles.contractor,
      en.projectOverview.roles.contractor,
    ]);
  });

  it("links every row to the project's Overview, with the code beside the name", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
    page();
    await screen.findByRole("table");
    const rows = within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row");
    rows.forEach((row, i) => {
      const link = within(row).getByRole("link");
      expect(link).toHaveAttribute(
        "href",
        `/projects/${encodeURIComponent(PROJECTS[i].id)}/overview`,
      );
      expect(link).toHaveTextContent(PROJECTS[i].name);
    });
    expect(within(rows[0]).getAllByRole("cell")[1]).toHaveTextContent("TA-01");
  });

  it("says when there are no projects, and why a call failed", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([]);
    const first = page();
    expect(await screen.findByText(en.projects.empty.title)).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByRole("table")).toBeNull();
    first.unmount();
    vi.spyOn(noticesApi, "listProjects").mockRejectedValue(new Error("offline"));
    page();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("offers the create form to a contracts manager only", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
    vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles("viewer"));
    const viewer = page();
    await screen.findByRole("table");
    expect(screen.queryByRole("button", { name: en.projects.create })).toBeNull();
    viewer.unmount();
    vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles("contracts_manager"));
    page();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: en.projects.create })).toBeEnabled(),
    );
  });

  it("the new project form sends the chosen role, developer by default", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
    const create = vi.spyOn(noticesApi, "createProject").mockResolvedValue({
      id: "p8",
      name: "Builder job",
      code: "BJ-01",
      created_at: "2026-05-01T00:00:00Z",
      contract_role: "contractor",
    });
    vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles("contracts_manager"));
    page();
    await screen.findByRole("table");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: en.projects.create }));
    const role = screen.getByLabelText(en.projects.form.role);
    expect(role).toHaveValue("employer");
    expect(
      within(role as HTMLElement)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual([
      en.projectOverview.roles.employer,
      en.projectOverview.roles.employer_agent,
      en.projectOverview.roles.contractor,
    ]);
    await user.type(screen.getByLabelText(en.projects.form.name), "Builder job");
    await user.type(screen.getByLabelText(en.projects.form.code), "BJ-01");
    await user.selectOptions(role, "contractor");
    await user.click(screen.getByRole("button", { name: en.projects.form.submit }));
    expect(create).toHaveBeenCalledWith({
      name: "Builder job",
      code: "BJ-01",
      contract_role: "contractor",
    });
  });

  it("creates a project from the form and puts it first", async () => {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue(PROJECTS);
    const created: ProjectView = {
      id: "p9",
      name: "New E",
      code: "NE-09",
      created_at: "2026-05-01T00:00:00Z",
      contract_role: "contractor",
    };
    const create = vi.spyOn(noticesApi, "createProject").mockResolvedValue(created);
    vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles("contracts_manager"));
    page();
    await screen.findByRole("table");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: en.projects.create }));
    expect(screen.getByRole("button", { name: en.projects.form.submit })).toBeDisabled();
    await user.type(screen.getByLabelText(en.projects.form.name), " New E ");
    await user.type(screen.getByLabelText(en.projects.form.code), "NE-09");
    await user.click(screen.getByRole("button", { name: en.projects.form.submit }));
    expect(create).toHaveBeenCalledWith({
      name: "New E",
      code: "NE-09",
      contract_role: "employer",
    });
    const rows = within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row");
    expect(rows).toHaveLength(5);
    expect(within(rows[0]).getByRole("link")).toHaveTextContent("New E");
  });
});
