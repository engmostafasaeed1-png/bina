import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PortalShell } from "@/components/shell/PortalShell";
import { localeDirection } from "@/i18n/routing";
import type { Entitlements } from "@/lib/entitlements";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, VIEWER, withEntitlements } from "./helpers/entitlements";

const nav = vi.hoisted(() => ({
  pathname: "/documents",
  push: vi.fn(),
  back: vi.fn(),
  forward: vi.fn(),
}));

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: nav.push, back: nav.back, forward: nav.forward }),
}));
vi.mock("@/lib/auth", () => ({
  getProfile: vi.fn(async () => ({ name: "Mostafa Salem", email: "mostafa@example.test" })),
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const LONG_AR = "برج".padEnd(120, "ا");

function project(id: string, name: string): PmoProjectView {
  return {
    id,
    name,
    code: id.toUpperCase(),
    contract_role: "employer",
    created_at: "2026-11-01T00:00:00Z",
  };
}

const PROJECTS = [
  project("p1", "Tower A"),
  project("p2", "Mall extension"),
  project("p3", "Villas Phase 2"),
  project("p4", "School block C"),
  project("p5", "Bridge"),
  project("p6", "Hospital"),
];

let listProjects: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  localStorage.clear();
  nav.pathname = "/documents";
  nav.push.mockReset();
  listProjects = vi.spyOn(pmoApi, "listProjects").mockResolvedValue(PROJECTS);
});
afterEach(() => vi.restoreAllMocks());

function renderShell({
  pathname = "/documents",
  ent = entitlements({ is_admin: true }),
  locale = "en",
}: { pathname?: string; ent?: Entitlements; locale?: "en" | "ar" } = {}) {
  nav.pathname = pathname;
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <div lang={locale} dir={localeDirection(locale)} data-testid="frame">
        {withEntitlements(
          <PortalShell>
            <p>page</p>
            <input aria-label="Page field" />
            <textarea aria-label="Page notes" />
          </PortalShell>,
          ent,
        )}
      </div>
    </NextIntlClientProvider>,
  );
}

const menu = () => screen.getByRole("navigation", { name: en.nav.label });
const crumbs = () => screen.getByRole("navigation", { name: en.trail.label });
const jumpBox = () => screen.getByRole("combobox", { name: en.topbar.jump });

async function projectsLoaded() {
  await waitFor(() => expect(within(menu()).getByText("Bridge")).toBeInTheDocument());
}

describe("side menu", () => {
  it("lists the company items with one current page", async () => {
    renderShell();
    await projectsLoaded();
    for (const key of ["portfolio", "projects", "deadlines", "documents", "preview", "admin"]) {
      expect(
        within(menu()).getByRole("link", { name: en.nav[key as "portfolio"] }),
      ).toBeInTheDocument();
    }
    const current = within(menu())
      .getAllByRole("link")
      .filter((a) => a.getAttribute("aria-current") === "page");
    expect(current).toHaveLength(1);
    expect(current[0]).toHaveAccessibleName("Documents");
    expect(current[0]).toHaveAttribute("href", "/documents");
  });

  it("marks no item current on the home address while the project list loads", async () => {
    listProjects.mockReturnValue(new Promise(() => {}));
    renderShell({ pathname: "/" });
    await screen.findByRole("navigation", { name: en.nav.label });
    const current = within(menu())
      .getAllByRole("link")
      .filter((a) => a.getAttribute("aria-current") === "page");
    expect(current).toHaveLength(0);
  });

  it("renders the labels in Arabic with dir rtl", async () => {
    renderShell({ locale: "ar" });
    expect(screen.getByTestId("frame")).toHaveAttribute("dir", "rtl");
    const arMenu = screen.getByRole("navigation", { name: ar.nav.label });
    for (const label of [ar.nav.portfolio, ar.nav.projects, ar.nav.deadlines, ar.nav.documents]) {
      expect(within(arMenu).getByRole("link", { name: label })).toBeInTheDocument();
    }
    await waitFor(() => expect(within(arMenu).getByText("Bridge")).toBeInTheDocument());
  });

  it("inside a project shows its tools under its name, with the current tool", async () => {
    renderShell({ pathname: "/projects/p1/cost" });
    const tools = await within(menu()).findByRole("list", { name: "Tower A" });
    const links = within(tools).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      "Overview",
      "Schedule",
      "Cost",
      "Change records",
      "Correspondence",
      "Contract & letters",
      "Tenders",
      "Escrow", // Tower A is an employer project
      "Price escalation",
      "Deadlines",
      "Imports",
      "Settings",
    ]);
    const cost = within(tools).getByRole("link", { name: "Cost" });
    expect(cost).toHaveAttribute("aria-current", "page");
    expect(cost).toHaveAttribute("href", "/projects/p1/cost");
    const current = within(menu())
      .getAllByRole("link")
      .filter((a) => a.getAttribute("aria-current") === "page");
    expect(current).toEqual([cost]);
  });

  it("lists recent projects, then All projects", async () => {
    localStorage.setItem("manara.recentProjects", JSON.stringify(["p3", "p3", "p1"]));
    renderShell();
    const recent = await within(menu()).findByRole("list", { name: en.nav.recent });
    await waitFor(() => expect(within(recent).getAllByRole("link")).toHaveLength(6));
    const links = within(recent).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      "Villas Phase 2",
      "Tower A",
      "Bridge",
      "Hospital",
      "Mall extension",
      en.nav.allProjects,
    ]);
    expect(links[0]).toHaveAttribute("href", "/projects/p3/overview");
    expect(links[5]).toHaveAttribute("href", "/projects");
  });

  it("collapses to icons, keeps each name, and remembers it", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    const toggle = within(menu()).getByRole("button", { name: en.nav.collapse });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAccessibleName(en.nav.expand);
    expect(localStorage.getItem("manara.menuCollapsed")).toBe("1");
    const docs = within(menu()).getByRole("link", { name: "Documents" });
    expect(docs).toHaveAttribute("aria-label", "Documents");
    expect(docs).toHaveAttribute("title", "Documents");
    expect(within(docs).getByText("Documents")).toHaveClass("md:hidden");
    expect(within(menu()).queryByRole("list", { name: en.nav.recent })).toBeNull();
    expect(menu().className).toContain("md:w-[76px]");

    await user.click(toggle);
    expect(localStorage.getItem("manara.menuCollapsed")).toBe("0");
    expect(within(menu()).getByRole("link", { name: "Documents" })).not.toHaveAttribute(
      "aria-label",
    );
  });

  it("starts collapsed when storage says so", async () => {
    localStorage.setItem("manara.menuCollapsed", "1");
    renderShell();
    await waitFor(() =>
      expect(within(menu()).getByRole("button", { name: en.nav.expand })).toHaveAttribute(
        "aria-expanded",
        "false",
      ),
    );
  });

  it("renders expanded with the first five projects by name when storage is blocked", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    renderShell();
    const recent = await within(menu()).findByRole("list", { name: en.nav.recent });
    await waitFor(() =>
      expect(
        within(recent)
          .getAllByRole("link")
          .map((a) => a.textContent),
      ).toEqual([
        "Bridge",
        "Hospital",
        "Mall extension",
        "School block C",
        "Tower A",
        "All projects",
      ]),
    );
    expect(within(menu()).getByRole("button", { name: en.nav.collapse })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("gives the platform owner only the platform items, without the project list", async () => {
    renderShell({ pathname: "/platform/ai", ent: entitlements({ is_platform_owner: true }) });
    const links = within(menu()).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      en.nav.platformAi,
      en.nav.platformCompanies,
      en.nav.platformImportCheck,
    ]);
    expect(within(menu()).queryByRole("list", { name: en.nav.recent })).toBeNull();
    expect(screen.queryByRole("button", { name: en.trail.switchProject })).toBeNull();
    expect(screen.getByText(en.topbar.rolePlatformOwner)).toBeInTheDocument();
    await act(async () => {});
    expect(listProjects).not.toHaveBeenCalled();
  });

  it("asks for the project list once for the whole shell", async () => {
    renderShell({ pathname: "/projects/p1/cost" });
    await projectsLoaded();
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    expect(listProjects).toHaveBeenCalledTimes(1);
  });
});

describe("top bar", () => {
  it("has the jump box, the language switch and the user chip", async () => {
    renderShell();
    expect(jumpBox()).toHaveAttribute("placeholder", en.topbar.jumpPlaceholder);
    expect(screen.getByRole("link", { name: en.topbar.language })).toHaveAttribute("lang", "ar");
    expect(await screen.findByText("Mostafa Salem")).toBeInTheDocument();
    expect(screen.getByText(en.topbar.roleAdmin)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /notifications/i })).toBeNull();
    await projectsLoaded();
  });

  it("shows no role line for a member", async () => {
    renderShell({ ent: entitlements() });
    expect(await screen.findByText("Mostafa Salem")).toBeInTheDocument();
    expect(screen.queryByText(en.topbar.roleAdmin)).toBeNull();
    await projectsLoaded();
  });
});

describe("jump to", () => {
  it("pressing / focuses the jump box, but not while typing in a field", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    const field = screen.getByRole("textbox", { name: "Page field" });
    await user.click(field);
    await user.keyboard("/");
    expect(field).toHaveValue("/");
    expect(field).toHaveFocus();

    field.blur();
    await user.keyboard("/");
    expect(jumpBox()).toHaveFocus();
    expect(jumpBox()).toHaveValue("");
  });

  it("does not take / from a textarea or with Ctrl held", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    const notes = screen.getByRole("textbox", { name: "Page notes" });
    await user.click(notes);
    await user.keyboard("/");
    expect(notes).toHaveFocus();
    expect(notes).toHaveValue("/");

    notes.blur();
    const event = new KeyboardEvent("keydown", { key: "/", ctrlKey: true, bubbles: true });
    document.body.dispatchEvent(event);
    expect(jumpBox()).not.toHaveFocus();
    expect(event.defaultPrevented).toBe(false);
  });

  it("arrow keys and Enter go to the chosen result and clear the box", async () => {
    const user = userEvent.setup();
    renderShell({ pathname: "/projects/p1/overview" });
    await projectsLoaded();
    await user.click(jumpBox());
    await user.keyboard("co");
    const list = screen.getByRole("listbox");
    expect(jumpBox()).toHaveAttribute("aria-expanded", "true");
    expect(jumpBox()).toHaveAttribute("aria-controls", list.id);
    const options = within(list).getAllByRole("option");
    // The current project's tools, then the company screens.
    expect(options.map((o) => o.textContent)).toEqual([
      "Cost",
      "Change records",
      "Correspondence",
      "Contract & letters",
      "Coming next",
    ]);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(jumpBox()).toHaveAttribute("aria-activedescendant", options[1].id);
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{ArrowUp}{Enter}");
    expect(nav.push).toHaveBeenCalledWith("/projects/p1/cost");
    expect(jumpBox()).toHaveValue("");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("gives a viewer no Cost in the side menu or the jump box", async () => {
    const user = userEvent.setup();
    renderShell({ pathname: "/projects/p1/overview", ent: VIEWER });
    await projectsLoaded();
    expect(within(menu()).queryByRole("link", { name: "Cost" })).toBeNull();
    expect(within(menu()).getByRole("link", { name: "Schedule" })).toBeInTheDocument();
    await user.click(jumpBox());
    await user.keyboard("co");
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    // (no "Coming next": that screen is the admins')
    expect(options.map((o) => o.textContent)).toEqual([
      "Change records",
      "Correspondence",
      "Contract & letters",
    ]);
  });

  it("clicking a result goes to its address", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    await user.click(jumpBox());
    await user.keyboard("mall");
    await user.click(screen.getByRole("option", { name: "Mall extension" }));
    expect(nav.push).toHaveBeenCalledWith("/projects/p2/overview");
  });

  it("Escape closes the list; no match says so", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    await user.click(jumpBox());
    await user.keyboard("tower");
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(jumpBox()).toHaveValue("");
    expect(jumpBox()).toHaveAttribute("aria-expanded", "false");

    await user.keyboard("zzzz");
    expect(screen.getByText(en.topbar.noMatches)).toBeInTheDocument();
    expect(screen.queryAllByRole("option")).toHaveLength(0);
  });
});

describe("trail", () => {
  it("goes back and forward", async () => {
    const user = userEvent.setup();
    renderShell();
    await projectsLoaded();
    await user.click(screen.getByRole("button", { name: en.trail.back }));
    await user.click(screen.getByRole("button", { name: en.trail.forward }));
    expect(nav.back).toHaveBeenCalledTimes(1);
    expect(nav.forward).toHaveBeenCalledTimes(1);
  });

  it("a company screen reads Home, then the screen", async () => {
    renderShell();
    await projectsLoaded();
    const items = within(crumbs()).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([en.trail.home, "Documents"]);
    expect(within(crumbs()).getByRole("link", { name: en.trail.home })).toHaveAttribute(
      "href",
      "/",
    );
    expect(within(items[1]).getByText("Documents")).toHaveAttribute("aria-current", "page");
  });

  it("a project screen reads Home, Projects, the project, the tool", async () => {
    renderShell({ pathname: "/projects/p1/cost" });
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    const items = within(crumbs()).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      en.trail.home,
      en.nav.projects,
      "Tower A",
      "Cost",
    ]);
    expect(within(crumbs()).getByRole("link", { name: en.nav.projects })).toHaveAttribute(
      "href",
      "/projects",
    );
    const last = within(items[3]).getByText("Cost");
    expect(last).toHaveAttribute("aria-current", "page");
    expect(
      within(crumbs()).getAllByText((_, el) => el?.getAttribute("aria-current") === "page"),
    ).toEqual([last]);
  });

  it("the project switcher keeps the tool on another project", async () => {
    const user = userEvent.setup();
    renderShell({ pathname: "/projects/p1/cost" });
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    const button = within(crumbs()).getByRole("button", { name: /Tower A/ });
    expect(button).toHaveAttribute("aria-haspopup", "listbox");
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("listbox", { name: en.trail.switchProject });
    expect(within(list).queryByRole("option", { name: "Tower A" })).toBeNull();
    await user.keyboard("mall");
    expect(
      within(list)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Mall extension"]);
    await user.click(within(list).getByRole("option", { name: "Mall extension" }));
    expect(nav.push).toHaveBeenCalledWith("/projects/p2/cost");
    expect(screen.queryByRole("listbox", { name: en.trail.switchProject })).toBeNull();
  });

  it("the switcher chooses with the keyboard and closes on Escape", async () => {
    const user = userEvent.setup();
    renderShell({ pathname: "/projects/p1/cost" });
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    const button = within(crumbs()).getByRole("button", { name: /Tower A/ });
    await user.click(button);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("listbox", { name: en.trail.switchProject })).toBeNull();
    expect(button).toHaveFocus();
    await user.click(button);
    await user.keyboard("{ArrowDown}{Enter}");
    // The other projects in name order: Bridge first.
    expect(nav.push).toHaveBeenCalledWith("/projects/p5/cost");
  });

  it("in a notices-only company the switcher lands where the user may go", async () => {
    const user = userEvent.setup();
    const noticesOnly = entitlements({}, { pmo: { licensed: false, readable: false } });
    const { unmount } = renderShell({ pathname: "/projects/p1/deadlines", ent: noticesOnly });
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    await user.click(within(crumbs()).getByRole("button", { name: /Tower A/ }));
    await user.click(screen.getByRole("option", { name: "Mall extension" }));
    expect(nav.push).toHaveBeenLastCalledWith("/projects/p2/deadlines");
    unmount();

    renderShell({ pathname: "/projects/p1/cost", ent: noticesOnly });
    await waitFor(() => expect(within(crumbs()).getByText("Tower A")).toBeInTheDocument());
    await user.click(within(crumbs()).getByRole("button", { name: /Tower A/ }));
    await user.click(screen.getByRole("option", { name: "Mall extension" }));
    expect(nav.push).toHaveBeenLastCalledWith("/projects/p2/overview");
  });

  it("a 120-character Arabic name is kept whole in its title and truncated", async () => {
    listProjects.mockResolvedValue([project("p1", LONG_AR), ...PROJECTS.slice(1)]);
    expect(LONG_AR).toHaveLength(120);
    renderShell({ pathname: "/projects/p1/cost", locale: "ar" });
    const arMenu = screen.getByRole("navigation", { name: ar.nav.label });
    const arCrumbs = screen.getByRole("navigation", { name: ar.trail.label });
    await waitFor(() => expect(within(arCrumbs).getAllByTitle(LONG_AR).length).toBeGreaterThan(0));
    for (const area of [arMenu, arCrumbs]) {
      const named = within(area).getAllByTitle(LONG_AR);
      expect(named.some((el) => el.classList.contains("truncate"))).toBe(true);
      for (const el of named) expect(el.textContent).toBe(LONG_AR);
    }
  });
});
