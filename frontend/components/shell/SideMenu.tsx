"use client";

import { Building2, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { NavLink } from "@/components/ui/NavLink";
import type { NavItem } from "@/lib/nav";
import { projectHref } from "@/lib/nav";
import { readRecent, recentProjects } from "@/lib/recent-projects";

import { NavIcon } from "./icons";
import { useShellNav } from "./useShellNav";

const COLLAPSED_KEY = "manara.menuCollapsed";

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false; // storage blocked: expanded
  }
}

function writeCollapsed(value: boolean): void {
  try {
    window.localStorage.setItem(COLLAPSED_KEY, value ? "1" : "0");
  } catch {
    // storage blocked: the choice lasts for this page only
  }
}

const LINK =
  "flex min-h-11 shrink-0 items-center gap-3 rounded-ctl px-3 text-sm whitespace-nowrap transition-colors duration-[120ms] hover:bg-white/6 hover:text-white focus-visible:outline-2 focus-visible:outline-white/70 motion-reduce:transition-none";

function MenuLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  return (
    <NavLink
      href={item.href}
      aria-current={item.active ? "page" : undefined}
      aria-label={collapsed ? item.label : undefined}
      title={collapsed ? item.label : undefined}
      className={`${LINK} ${item.active ? "bg-white/12 font-medium text-white" : "text-navfg"}`}
    >
      <NavIcon name={item.icon} className="shrink-0" />
      <span className={collapsed ? "md:hidden" : undefined}>{item.label}</span>
      {item.badge !== undefined && item.badge > 0 && (
        <span
          className={`ms-auto min-w-[22px] rounded-full bg-on-red px-1.5 text-center text-[11px] font-semibold text-white tabular-nums ${
            collapsed ? "md:hidden" : ""
          }`}
        >
          {item.badge}
        </span>
      )}
    </NavLink>
  );
}

function MenuList({
  items,
  collapsed,
  labelledBy,
}: {
  items: NavItem[];
  collapsed: boolean;
  labelledBy?: string;
}) {
  return (
    <ul aria-labelledby={labelledBy} className="flex shrink-0 gap-0.5 md:flex-col">
      {items.map((item) => (
        <li key={item.key} className="shrink-0">
          <MenuLink item={item} collapsed={collapsed} />
        </li>
      ))}
    </ul>
  );
}

const HEADING =
  "hidden shrink-0 px-3 pt-4 pb-1.5 text-[11px] font-medium tracking-[0.05em] text-navfg/80 uppercase md:block";
const PROJECT_HEADING =
  "hidden shrink-0 truncate px-3 pt-4 pb-1.5 text-xs font-semibold text-white md:block";

/**
 * The dark side menu: brand, company items, inside a project that project's tools, recent
 * projects, and a collapse button (256 px or 76 px, kept in `manara.menuCollapsed`). Below
 * 768 px it is a horizontal strip of the same links under the top bar.
 */
export function SideMenu() {
  const t = useTranslations();
  const { pathname, owner, items, project, projects } = useShellNav();
  const toolsHeading = useId();
  const recentHeading = useId();
  const menuId = useId();
  const [collapsed, setCollapsed] = useState(false);
  const [recent, setRecent] = useState<string[]>([]);

  // Read after hydration: the server render is always expanded.
  useEffect(() => setCollapsed(readCollapsed()), []);
  useEffect(() => setRecent(readRecent()), [pathname]);

  const toggle = () => {
    writeCollapsed(!collapsed);
    setCollapsed(!collapsed);
  };
  const recents = owner ? [] : recentProjects(projects, recent);
  const projectName = project ? (project.name ?? t("trail.project")) : "";

  return (
    <nav
      id={menuId}
      aria-label={t("nav.label")}
      className={`flex shrink-0 gap-0.5 overflow-x-auto bg-nav px-3 py-2 text-navfg md:sticky md:top-0 md:h-dvh md:flex-col md:overflow-x-hidden md:overflow-y-auto md:py-4 ${
        collapsed ? "md:w-[76px]" : "md:w-64"
      }`}
    >
      <div className="mb-3 hidden items-center gap-3 px-1 py-1 md:flex">
        <span
          aria-hidden="true"
          className="flex size-10 shrink-0 items-center justify-center rounded-ctl bg-[linear-gradient(135deg,#e8c77b,#c79a3b)] text-nav"
        >
          <Building2 size={20} />
        </span>
        <span
          className={`font-display text-base font-semibold text-white ${collapsed ? "sr-only" : ""}`}
        >
          {t("brand.name")}
        </span>
      </div>

      <MenuList items={items} collapsed={collapsed} />

      {project && (
        <>
          <p
            id={toolsHeading}
            title={projectName}
            className={`${PROJECT_HEADING} ${collapsed ? "md:sr-only" : ""}`}
          >
            {projectName}
          </p>
          <span
            aria-hidden="true"
            className={`mx-1 w-px shrink-0 self-stretch bg-white/12 md:mx-3 md:my-2 md:h-px md:w-auto ${
              collapsed ? "" : "md:hidden"
            }`}
          />
          <MenuList items={project.tools} collapsed={collapsed} labelledBy={toolsHeading} />
        </>
      )}

      {!owner && !collapsed && (
        <div className="hidden shrink-0 md:block">
          <p id={recentHeading} className={HEADING}>
            {t("nav.recent")}
          </p>
          <ul aria-labelledby={recentHeading} className="flex flex-col gap-0.5">
            {recents.map((p) => (
              <li key={p.id}>
                <NavLink href={projectHref(p.id, "overview")} className={`${LINK} text-navfg`}>
                  <span
                    aria-hidden="true"
                    className="mx-1.5 size-1.5 shrink-0 rounded-full bg-navfg/60"
                  />
                  <span dir="auto" title={p.name} className="min-w-0 truncate">
                    {p.name}
                  </span>
                </NavLink>
              </li>
            ))}
            <li>
              <NavLink href="/projects" className={`${LINK} text-navfg`}>
                <span aria-hidden="true" className="mx-1.5 size-1.5 shrink-0" />
                {t("nav.allProjects")}
              </NavLink>
            </li>
          </ul>
        </div>
      )}

      <div className="hidden flex-1 md:block" />
      <button
        type="button"
        onClick={toggle}
        aria-expanded={!collapsed}
        aria-controls={menuId}
        aria-label={collapsed ? t("nav.expand") : undefined}
        title={collapsed ? t("nav.expand") : undefined}
        className={`${LINK} hidden text-navfg/80 md:flex`}
      >
        {collapsed ? (
          <PanelLeftOpen size={18} aria-hidden="true" className="shrink-0 rtl:-scale-x-100" />
        ) : (
          <PanelLeftClose size={18} aria-hidden="true" className="shrink-0 rtl:-scale-x-100" />
        )}
        {!collapsed && <span>{t("nav.collapse")}</span>}
      </button>
    </nav>
  );
}
