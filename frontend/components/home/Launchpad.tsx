"use client";

import { ChevronRight, Lock } from "lucide-react";
import Image from "next/image";
import { useTranslations } from "next-intl";
import { useEffect, useId, useMemo, useState } from "react";

import { HomeStats } from "@/components/home/HomeStats";
import { NavIcon } from "@/components/shell/icons";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Link } from "@/i18n/navigation";
import type { Entitlements } from "@/lib/entitlements";
import {
  functionHref,
  functionShown,
  jobRoleKeys,
  launchModules,
  loadRole,
  orderForRole,
  saveRole,
  type JobRole,
} from "@/lib/launchpad";
import { homeFor } from "@/lib/nav";
import type { PmoProjectView } from "@/lib/pmo-api";
import { readRecent, recentProjects } from "@/lib/recent-projects";

/**
 * Home: the modules as tiles, the job role that brings its modules first, and on the side the
 * chosen module's main functions as direct links (those of one project open the project chosen
 * there, the one opened last by default).
 */
export function Launchpad({
  ent,
  projects,
  children,
}: {
  ent: Entitlements | null;
  projects: readonly PmoProjectView[];
  /** Notices shown above the tiles (the licence upload card). */
  children?: React.ReactNode;
}) {
  const t = useTranslations("home");
  const [role, setRole] = useState<JobRole | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [projectId, setProjectId] = useState<string | null>(null);
  const panelId = useId();

  // Read after the first render: the server knows no role or recent project.
  useEffect(() => setRole(loadRole()), []);
  useEffect(() => {
    if (projectId && projects.some((p) => p.id === projectId)) return;
    setProjectId(recentProjects([...projects], readRecent())[0]?.id ?? null);
  }, [projects, projectId]);

  const roleKeys = useMemo(() => jobRoleKeys(projects), [projects]);
  // A saved role that is not on offer (no supervised project) shows all modules.
  const activeRole = role && roleKeys.includes(role) ? role : null;
  const modules = useMemo(() => orderForRole(launchModules(ent), activeRole), [ent, activeRole]);
  const selected = modules.find((m) => m.module.key === chosen) ?? modules[0];

  // Below the `lg` breakpoint the functions panel sits under every tile, far down the page, so a
  // click there would seem to do nothing: bring the panel into view and move focus to it.
  const pickModule = (key: string) => {
    setChosen(key);
    if (window.matchMedia?.("(min-width: 64rem)").matches) return;
    requestAnimationFrame(() => {
      const panel = document.getElementById(panelId);
      if (!panel) return;
      const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      panel.scrollIntoView?.({ behavior: still ? "auto" : "smooth", block: "start" });
      panel.focus({ preventScroll: true });
    });
  };

  const pickRole = (next: JobRole | null) => {
    setRole(next);
    saveRole(next);
    setChosen(null); // the role's first module comes to the side panel
  };

  return (
    <section className="space-y-6" data-testid="launchpad">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-[var(--radius-card)] border border-line bg-white px-5 py-4">
        {/* eslint-disable-next-line @next/next/no-img-element -- a static SVG logo */}
        <img
          src="/brand/projectpulse-logo.svg"
          alt={t("logoAlt")}
          width={320}
          height={95}
          className="h-auto w-64 max-w-full sm:w-80"
        />
      </div>
      {/* The portfolio's figures, for whoever's home is the Portfolio (a company with a project
          it runs as employer). */}
      {homeFor(ent, projects) === "portfolio" && <HomeStats />}
      <PageHeader title={t("title")} sub={t("sub")} />
      {children}

      <div
        role="radiogroup"
        aria-label={t("roleLabel")}
        className="flex flex-wrap items-center gap-2"
      >
        <span className="me-1 text-sm text-muted">{t("roleLabel")}</span>
        {[null, ...roleKeys].map((r) => {
          const on = activeRole === r;
          return (
            <button
              key={r ?? "all"}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => pickRole(r)}
              className={`min-h-11 rounded-full border px-4 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
                on
                  ? "border-lapis bg-lapis text-white"
                  : "border-line bg-surface text-text hover:bg-surface-2"
              }`}
            >
              {t(`roles.${r ?? "all"}`)}
            </button>
          );
        })}
      </div>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-label={t("modulesLabel")}>
          {modules.map(({ module: m, access, forRole }) => {
            const on = selected?.module.key === m.key;
            return (
              <li key={m.key}>
                <button
                  type="button"
                  aria-pressed={on}
                  aria-controls={panelId}
                  data-testid={`module-${m.key}`}
                  onClick={() => pickModule(m.key)}
                  className={`group flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-card)] border bg-surface text-start transition-shadow hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
                    on ? "border-lapis ring-2 ring-lapis/30" : "border-line"
                  } ${access === "locked" ? "opacity-70" : ""}`}
                >
                  {/* A photo of the module's work; decorative, the name below says what it is.
                      Sources and licence: public/modules/CREDITS.md. */}
                  <span className="relative block aspect-[16/9] w-full overflow-hidden bg-surface-2">
                    <Image
                      src={`/modules/${m.key}.webp`}
                      alt=""
                      fill
                      sizes="(min-width: 1280px) 22rem, (min-width: 640px) 50vw, 100vw"
                      data-testid={`tile-photo-${m.key}`}
                      className={`object-cover transition-transform duration-500 motion-safe:group-hover:scale-105 ${
                        access === "locked" ? "grayscale" : ""
                      }`}
                    />
                    <span
                      aria-hidden="true"
                      className="absolute inset-0 bg-[linear-gradient(180deg,rgb(10_26_34/0.35),transparent_45%)]"
                    />
                    <span className="absolute inset-x-3 top-3 flex items-center justify-between gap-2">
                      <span
                        className={`grid size-10 place-items-center rounded-ctl shadow-sm ${
                          on ? "bg-lapis text-white" : "bg-white/95 text-lapis"
                        }`}
                      >
                        <NavIcon name={m.icon} />
                      </span>
                      {access === "locked" ? (
                        <Pill tone="grey">
                          <Lock size={12} aria-hidden="true" /> {t("locked")}
                        </Pill>
                      ) : forRole ? (
                        <Pill tone="lapis">{t("forRole")}</Pill>
                      ) : null}
                    </span>
                  </span>
                  <span className="flex flex-col gap-2 p-4">
                    <span className="font-display text-base font-semibold text-text">
                      {t(`modules.${m.key}.name`)}
                    </span>
                    <span className="text-sm text-muted">{t(`modules.${m.key}.value`)}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>

        {selected && (
          <Card
            as="section"
            id={panelId}
            tabIndex={-1}
            aria-labelledby={`${panelId}-title`}
            data-testid="module-functions"
            className="space-y-4 p-4 lg:sticky lg:top-4"
          >
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-muted">
                {t("functionsTitle")}
              </p>
              <h2 id={`${panelId}-title`} className="font-display text-lg font-semibold">
                {t(`modules.${selected.module.key}.name`)}
              </h2>
            </div>
            {selected.access === "locked" ? (
              <p className="text-sm text-muted">{t("lockedBody")}</p>
            ) : (
              <>
                {selected.module.functions.some((f) => f.tool) && (
                  <ProjectPicker projects={projects} value={projectId} onChange={setProjectId} />
                )}
                <ul className="divide-y divide-line">
                  {selected.module.functions
                    .filter((f) =>
                      functionShown(
                        f,
                        projects.find((p) => p.id === projectId),
                      ),
                    )
                    .map((f) => {
                      const href = functionHref(f, projectId);
                      const label = t(`functions.${selected.module.key}.${f.key}`);
                      return (
                        <li key={f.key}>
                          {href ? (
                            <Link
                              href={href}
                              className="group flex min-h-11 items-center justify-between gap-2 py-2 font-medium text-text hover:text-lapis focus-visible:outline-2 focus-visible:outline-lapis"
                            >
                              {label}
                              <ChevronRight
                                size={16}
                                aria-hidden="true"
                                className="flex-none text-muted group-hover:text-lapis rtl:rotate-180"
                              />
                            </Link>
                          ) : (
                            <span
                              aria-disabled="true"
                              className="flex min-h-11 items-center py-2 text-muted"
                            >
                              {label}
                            </span>
                          )}
                        </li>
                      );
                    })}
                </ul>
                {!projectId && selected.module.functions.some((f) => f.tool) && (
                  <p className="text-sm text-muted">{t("noProject")}</p>
                )}
              </>
            )}
          </Card>
        )}
      </div>
    </section>
  );
}

function ProjectPicker({
  projects,
  value,
  onChange,
}: {
  projects: readonly PmoProjectView[];
  value: string | null;
  onChange: (id: string) => void;
}) {
  const t = useTranslations("home");
  if (projects.length === 0) return null;
  return (
    <Field
      as="select"
      label={t("project")}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value)}
    >
      {projects.map((p) => (
        <option key={p.id} value={p.id}>
          {p.name}
        </option>
      ))}
    </Field>
  );
}
