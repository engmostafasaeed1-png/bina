import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NavigationWatcher } from "@/components/shell/NavigationWatcher";
import { navigateWithTransition, NavLink } from "@/components/ui/NavLink";

const nav = vi.hoisted(() => ({ pathname: "/portfolio", push: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  useRouter: () => ({ push: nav.push }),
}));

type Doc = { startViewTransition?: unknown };
const doc = document as unknown as Doc;

/** A `startViewTransition` that runs the update callback and finishes when it settles. */
function installTransition() {
  const calls: { done: Promise<void>; finished: Promise<void> }[] = [];
  const start = vi.fn((update: () => Promise<void>) => {
    const done = Promise.resolve(update());
    const finished = done.then(() => undefined);
    calls.push({ done, finished });
    return { finished, ready: done, updateCallbackDone: done, skipTransition: vi.fn() };
  });
  doc.startViewTransition = start;
  return { start, calls };
}

function reduceMotion(matches: boolean) {
  window.matchMedia = vi.fn((query: string) => ({
    matches: matches && query === "(prefers-reduced-motion: reduce)",
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

beforeEach(() => {
  nav.pathname = "/portfolio";
  nav.push.mockReset();
  window.history.pushState({}, "", "/");
  reduceMotion(false);
});

afterEach(() => {
  cleanup();
  delete doc.startViewTransition;
  vi.useRealTimers();
});

describe("NavLink", () => {
  it("starts one view transition on a plain click and navigates inside it", async () => {
    const { start } = installTransition();
    render(<NavLink href="/projects/p1/overview">Tower</NavLink>);
    await userEvent.click(screen.getByRole("link", { name: "Tower" }));
    expect(start).toHaveBeenCalledTimes(1);
    expect(nav.push).toHaveBeenCalledTimes(1);
    expect(nav.push).toHaveBeenCalledWith("/projects/p1/overview");
  });

  it("does not let the browser follow the link as well (no double navigation)", () => {
    installTransition();
    render(<NavLink href="/projects/p1/overview">Tower</NavLink>);
    const link = screen.getByRole("link", { name: "Tower" });
    const notPrevented = fireEvent.click(link);
    expect(notPrevented).toBe(false); // defaultPrevented: the Link will not navigate too
    expect(nav.push).toHaveBeenCalledTimes(1);
  });

  it("leaves the click to the link when the browser has no view transitions", () => {
    render(<NavLink href="/projects">Projects</NavLink>);
    const notPrevented = fireEvent.click(screen.getByRole("link", { name: "Projects" }));
    expect(notPrevented).toBe(true);
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("does not start a transition when the user prefers reduced motion", () => {
    const { start } = installTransition();
    reduceMotion(true);
    render(<NavLink href="/projects">Projects</NavLink>);
    const notPrevented = fireEvent.click(screen.getByRole("link", { name: "Projects" }));
    expect(start).not.toHaveBeenCalled();
    expect(notPrevented).toBe(true); // the plain Link navigates, at once
  });

  it.each([
    ["Ctrl", { ctrlKey: true }],
    ["Meta", { metaKey: true }],
    ["Shift", { shiftKey: true }],
    ["Alt", { altKey: true }],
    ["middle button", { button: 1 }],
  ])("leaves a %s click to the browser", (_name, init) => {
    const { start } = installTransition();
    render(<NavLink href="/projects">Projects</NavLink>);
    const notPrevented = fireEvent.click(screen.getByRole("link", { name: "Projects" }), init);
    expect(start).not.toHaveBeenCalled();
    expect(notPrevented).toBe(true);
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("leaves target=_blank, download and other-origin links to the browser", () => {
    const { start } = installTransition();
    render(
      <>
        <NavLink href="/a" target="_blank">
          Blank
        </NavLink>
        <NavLink href="/b.pdf" download>
          Download
        </NavLink>
        <NavLink href="https://example.test/c">Away</NavLink>
      </>,
    );
    for (const name of ["Blank", "Download", "Away"]) {
      expect(fireEvent.click(screen.getByRole("link", { name }))).toBe(true);
    }
    expect(start).not.toHaveBeenCalled();
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("leaves a click that its own handler already handled", () => {
    const { start } = installTransition();
    render(
      <NavLink href="/projects" onClick={(e) => e.preventDefault()}>
        Projects
      </NavLink>,
    );
    fireEvent.click(screen.getByRole("link", { name: "Projects" }));
    expect(start).not.toHaveBeenCalled();
    expect(nav.push).not.toHaveBeenCalled();
  });

  it.each([
    ["replace", { replace: true }],
    ["scroll={false}", { scroll: false }],
    ["locale", { locale: "ar" }],
  ])("leaves a link with %s to the Link, which honours it", (_name, props) => {
    const { start } = installTransition();
    render(
      <NavLink href="/projects" {...props}>
        Projects
      </NavLink>,
    );
    expect(fireEvent.click(screen.getByRole("link", { name: "Projects" }))).toBe(true);
    expect(start).not.toHaveBeenCalled();
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("does not transition to the page it is already on", () => {
    window.history.pushState({}, "", "/en/portfolio");
    const { start } = installTransition();
    render(<NavLink href="/portfolio">Portfolio</NavLink>);
    expect(fireEvent.click(screen.getByRole("link", { name: "Portfolio" }))).toBe(true);
    expect(start).not.toHaveBeenCalled();
  });

  it("starts the transition on Enter as on a click", async () => {
    const { start } = installTransition();
    render(<NavLink href="/projects/p1/overview">Tower</NavLink>);
    screen.getByRole("link", { name: "Tower" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(start).toHaveBeenCalledTimes(1);
    expect(nav.push).toHaveBeenCalledTimes(1);
  });

  it("passes aria-current, class, title and the ref to the link", () => {
    const ref = vi.fn();
    render(
      <NavLink href="/x" aria-current="page" className="menu" title="Hint" ref={ref}>
        X
      </NavLink>,
    );
    const link = screen.getByRole("link", { name: "X" });
    expect(link).toHaveAttribute("aria-current", "page");
    expect(link).toHaveClass("menu");
    expect(link).toHaveAttribute("title", "Hint");
    expect(ref).toHaveBeenCalledWith(link);
  });

  it("names itself for the transition only during its own click", async () => {
    const { calls } = installTransition();
    render(
      <NavLink href="/projects/p1/overview" transitionName="page-title">
        Tower
      </NavLink>,
    );
    const link = screen.getByRole("link", { name: "Tower" });
    expect(link.style.viewTransitionName).toBeFalsy();
    fireEvent.click(link);
    expect(link.style.viewTransitionName).toBe("page-title");
    nav.pathname = "/projects/p1/overview"; // the screen has changed
    await act(async () => {
      await calls[0]?.finished;
    });
    expect(link.style.viewTransitionName).toBeFalsy();
  });

  it("takes the name from the element that already holds it, and gives it back", async () => {
    const { calls } = installTransition();
    render(
      <>
        <h1 style={{ viewTransitionName: "page-title" }}>Portfolio</h1>
        <NavLink href="/projects/p1/overview" transitionName="page-title">
          Tower
        </NavLink>
      </>,
    );
    const heading = screen.getByRole("heading");
    heading.style.setProperty("view-transition-name", "page-title");
    fireEvent.click(screen.getByRole("link", { name: "Tower" }));
    expect(heading.style.getPropertyValue("view-transition-name")).toBe("none");
    await act(async () => {
      await calls[0]?.finished;
    });
    expect(heading.style.getPropertyValue("view-transition-name")).toBe("page-title");
  });

  it("does not name itself when no transition runs", () => {
    render(
      <NavLink href="/projects/p1/overview" transitionName="page-title">
        Tower
      </NavLink>,
    );
    const link = screen.getByRole("link", { name: "Tower" });
    fireEvent.click(link);
    expect(link.style.viewTransitionName).toBeFalsy();
  });
});

describe("the transition's update", () => {
  it("is done when the address changes", async () => {
    const { calls } = installTransition();
    const ui = () => (
      <>
        <NavigationWatcher />
        <NavLink href="/projects/p1/overview">Tower</NavLink>
      </>
    );
    const view = render(ui());
    fireEvent.click(screen.getByRole("link", { name: "Tower" }));
    let settled = false;
    void calls[0]?.done.then(() => (settled = true));
    await act(async () => {});
    expect(settled).toBe(false); // the navigation has not rendered yet
    nav.pathname = "/projects/p1/overview";
    view.rerender(ui());
    await act(async () => {});
    expect(settled).toBe(true);
  });

  it("is done after 400 ms when the navigation never completes", async () => {
    vi.useFakeTimers();
    const { calls } = installTransition();
    render(<NavLink href="/projects/p1/overview">Tower</NavLink>);
    fireEvent.click(screen.getByRole("link", { name: "Tower" }));
    let settled = false;
    void calls[0]?.done.then(() => (settled = true));
    await vi.advanceTimersByTimeAsync(399);
    expect(settled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(settled).toBe(true);
  });
});

describe("navigateWithTransition", () => {
  it("pushes inside one view transition", async () => {
    const { start } = installTransition();
    const router = { push: vi.fn() };
    await navigateWithTransition(router, "/projects");
    expect(start).toHaveBeenCalledTimes(1);
    expect(router.push).toHaveBeenCalledWith("/projects");
  });

  it("only pushes, with no frozen frame, when the target is the current address", async () => {
    window.history.pushState({}, "", "/en/projects?tab=a");
    const { start } = installTransition();
    const router = { push: vi.fn() };
    await navigateWithTransition(router, "/projects?tab=a");
    expect(start).not.toHaveBeenCalled();
    expect(router.push).toHaveBeenCalledTimes(1);
    await navigateWithTransition(router, "/projects?tab=b");
    expect(start).toHaveBeenCalledTimes(1);
  });

  it("only pushes without view transitions", async () => {
    const router = { push: vi.fn() };
    await navigateWithTransition(router, "/projects");
    expect(router.push).toHaveBeenCalledTimes(1);
  });

  it("only pushes when the user prefers reduced motion", async () => {
    const { start } = installTransition();
    reduceMotion(true);
    const router = { push: vi.fn() };
    await navigateWithTransition(router, "/projects");
    expect(start).not.toHaveBeenCalled();
    expect(router.push).toHaveBeenCalledTimes(1);
  });
});
