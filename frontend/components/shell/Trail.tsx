"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { NavLink } from "@/components/ui/NavLink";
import { useRouter } from "@/i18n/navigation";

import { ProjectCrumb } from "./ProjectCrumb";
import { useShellNav } from "./useShellNav";

const STEP =
  "flex size-11 shrink-0 items-center justify-center rounded-[var(--radius-ctl)] text-text hover:bg-surface focus-visible:outline-2 focus-visible:outline-lapis";
const CRUMB_LINK =
  "inline-flex min-h-11 items-center rounded-[var(--radius-ctl)] px-1.5 hover:text-text focus-visible:outline-2 focus-visible:outline-lapis";

/** One crumb; every crumb after the first starts with a separator. */
function Crumb({
  first,
  grow,
  children,
}: {
  first?: boolean;
  grow?: boolean;
  children: React.ReactNode;
}) {
  return (
    <li className={`flex items-center gap-1.5 ${grow ? "min-w-0" : "shrink-0"}`}>
      {!first && (
        <ChevronRight size={14} aria-hidden="true" className="shrink-0 rtl:-scale-x-100" />
      )}
      {children}
    </li>
  );
}

/** The strip under the top bar: Back, Forward and where the user is. */
export function Trail() {
  const t = useTranslations();
  const router = useRouter();
  const { items, project, projects } = useShellNav();
  const screen = items.find((i) => i.active);
  const current = "truncate font-medium text-text";

  return (
    <div className="flex items-center gap-1.5 border-b border-line bg-surface-2/60 px-4 text-[13px] text-muted md:px-8">
      <button
        type="button"
        aria-label={t("trail.back")}
        onClick={() => router.back()}
        className={STEP}
      >
        <ChevronLeft size={16} aria-hidden="true" className="rtl:-scale-x-100" />
      </button>
      <button
        type="button"
        aria-label={t("trail.forward")}
        onClick={() => router.forward()}
        className={STEP}
      >
        <ChevronRight size={16} aria-hidden="true" className="rtl:-scale-x-100" />
      </button>
      <nav aria-label={t("trail.label")} className="ms-1.5 min-w-0">
        <ol className="flex min-w-0 items-center gap-1.5">
          {project ? (
            <>
              <Crumb first>
                <NavLink href="/" className={CRUMB_LINK}>
                  {t("trail.home")}
                </NavLink>
              </Crumb>
              <Crumb>
                <NavLink href="/projects" className={CRUMB_LINK}>
                  {t("nav.projects")}
                </NavLink>
              </Crumb>
              <Crumb grow>
                <ProjectCrumb
                  id={project.id}
                  name={project.name ?? t("trail.project")}
                  tool={project.tool}
                  projects={projects}
                />
              </Crumb>
              <Crumb grow>
                <span aria-current="page" className={current}>
                  {t(`nav.tools.${project.tool}`)}
                </span>
              </Crumb>
            </>
          ) : screen ? (
            <>
              <Crumb first>
                <NavLink href="/" className={CRUMB_LINK}>
                  {t("trail.home")}
                </NavLink>
              </Crumb>
              <Crumb grow>
                <span aria-current="page" title={screen.label} className={current}>
                  {screen.label}
                </span>
              </Crumb>
            </>
          ) : (
            <Crumb first>
              <span aria-current="page" className={current}>
                {t("trail.home")}
              </span>
            </Crumb>
          )}
        </ol>
      </nav>
    </div>
  );
}
