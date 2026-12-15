"use client";

import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { NavLink } from "@/components/ui/NavLink";
import type { NavItem } from "@/lib/nav";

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
  "flex min-h-10 shrink-0 items-center gap-3 rounded-xl px-3 text-[13px] whitespace-nowrap outline-none transition-colors duration-[120ms] hover:bg-white/6 hover:text-white focus-visible:ring-2 focus-visible:ring-white/50 motion-reduce:transition-none";

function MenuLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  return (
    <NavLink
      href={item.href}
      aria-current={item.active ? "page" : undefined}
      aria-label={collapsed ? item.label : undefined}
      title={collapsed ? item.label : undefined}
      className={`${LINK} ${item.active ? "bg-white/10 font-medium text-white" : "text-navfg"}`}
    >
      <NavIcon name={item.icon} className="shrink-0" />
      <span className={collapsed ? "md:hidden" : undefined}>{item.label}</span>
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

const PROJECT_HEADING =
  "hidden shrink-0 truncate px-3 pt-4 pb-1.5 text-xs font-semibold text-white md:block";

/**
 * The dark side menu: brand, company items, inside a project that project's tools, and a collapse button (256 px or 76 px, kept in `manara.menuCollapsed`). Below
 * 768 px it is a horizontal strip of the same links under the top bar.
 */
export function SideMenu() {
  const t = useTranslations();
  const { items, project } = useShellNav();
  const toolsHeading = useId();
  const menuId = useId();
  const [collapsed, setCollapsed] = useState(false);

  // Read after hydration: the server render is always expanded.
  useEffect(() => setCollapsed(readCollapsed()), []);

  const toggle = () => {
    writeCollapsed(!collapsed);
    setCollapsed(!collapsed);
  };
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
          className="flex size-10 shrink-0 items-center justify-center rounded-ctl bg-white p-1"
        >
          {/* eslint-disable-next-line @next/next/no-img-element -- a small static SVG */}
          <img src="/brand/projectpulse-mark.svg" alt="" width={32} height={32} />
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
