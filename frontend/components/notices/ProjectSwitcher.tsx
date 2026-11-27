"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { Link, usePathname } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  noticesApi,
  PROJECT_EVENT,
  rememberedProject,
  rememberProject,
  type ProjectView,
} from "@/lib/notices-api";

const PROJECT_PATH = /^\/projects\/([^/]+)/;

/** Top-bar "Company › Project" switcher: lists the tenant's projects and opens one. */
export function ProjectSwitcher() {
  const t = useTranslations("topbar");
  const pathname = usePathname();
  const menuId = useId();
  const root = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<ProjectView[] | null>(null);
  const [remembered, setRemembered] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listProjects()
      .then((list) => !cancelled && setProjects(list))
      .catch(() => !cancelled && setProjects([])); // the page shows the error, not the top bar
    return () => {
      cancelled = true;
    };
  }, []);

  const fromPath = PROJECT_PATH.exec(pathname)?.[1] ?? null;
  useEffect(() => {
    if (fromPath) rememberProject(fromPath);
  }, [fromPath]);

  useEffect(() => {
    setRemembered(rememberedProject());
    const onProject = (e: Event) => setRemembered((e as CustomEvent<string>).detail);
    window.addEventListener(PROJECT_EVENT, onProject);
    return () => window.removeEventListener(PROJECT_EVENT, onProject);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onClick = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  const currentId = fromPath ?? remembered;
  const current = projects?.find((p) => p.id === currentId);
  const item =
    "block px-3 py-2 text-sm text-text hover:bg-page focus-visible:outline-2 focus-visible:outline-lapis";

  return (
    <div ref={root} className="relative">
      <button
        type="button"
        aria-label={t("switcher")}
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen(!open)}
        className="rounded-sm border border-white/30 px-3 py-1.5 text-sm hover:bg-white/10"
      >
        {t("tenant")} <span aria-hidden="true">&rsaquo;</span>{" "}
        <span dir="auto">{current ? current.name : t("project")}</span>
      </button>
      {open && (
        <div
          id={menuId}
          className="absolute start-0 top-full z-20 mt-1 min-w-64 overflow-hidden rounded-sm border border-line bg-surface shadow-lg"
        >
          <p className="px-3 pt-2 pb-1 text-xs text-muted">{t("chooseProject")}</p>
          {projects && projects.length === 0 && (
            <p className="px-3 pb-2 text-sm text-muted">{t("noProjects")}</p>
          )}
          <ul>
            {projects?.map((p) => (
              <li key={p.id}>
                <Link
                  href={projectHref(p.id, "overview")}
                  aria-current={p.id === currentId ? "true" : undefined}
                  onClick={() => setOpen(false)}
                  className={`${item} border-s-[3px] ${
                    p.id === currentId ? "border-s-lapis font-medium" : "border-s-transparent"
                  }`}
                >
                  <span dir="auto">{p.name}</span>{" "}
                  <span className="text-xs text-muted tabular-nums">{p.code}</span>
                </Link>
              </li>
            ))}
          </ul>
          <Link
            href="/projects"
            onClick={() => setOpen(false)}
            className={`${item} border-t border-line text-lapis`}
          >
            {t("allProjects")}
          </Link>
        </div>
      )}
    </div>
  );
}
