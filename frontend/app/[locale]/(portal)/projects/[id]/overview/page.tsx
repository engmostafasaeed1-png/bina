"use client";

import { useTranslations } from "next-intl";
import { use, useContext, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ProjectDashboard } from "@/components/overview/ProjectDashboard";
import { ProjectHero } from "@/components/overview/ProjectHero";
import { ProjectTools } from "@/components/overview/ProjectTools";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { overviewApi, type ProjectOverview } from "@/lib/overview-api";

/** The shape of the page while it loads: the banner, then a grid of tiles. */
function OverviewSkeleton({ label }: { label: string }) {
  return (
    <div data-testid="overview-skeleton" aria-busy="true">
      <p role="status" className="sr-only">
        {label}
      </p>
      <div
        aria-hidden="true"
        className="mb-6 min-h-[220px] animate-pulse rounded-[var(--radius-hero)] bg-line motion-reduce:animate-none"
      />
      <div aria-hidden="true" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, i) => (
          <div
            key={i}
            className="rounded-[var(--radius-card)] border border-line bg-surface p-4"
          >
            <Skeleton lines={3} />
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * The project's module screen: a banner with its key figures, its tools as tiles, and below
 * them the detail blocks (every reader role may open it; the API answers per block).
 */
export default function ProjectOverviewPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const tp = useTranslations("projectOverview");
  const tn = useTranslations("nav.tools");
  const toNotice = usePmoErrorNotice();
  const project = useContext(PmoProjectContext)?.project;
  const [view, setView] = useState<ProjectOverview | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    overviewApi
      .getProjectOverview(id)
      .then((v) => !cancelled && setView(v))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [id, toNotice]);

  const shown = view && view.project_id === id ? view : null;
  return (
    <section data-testid="project-overview">
      {error && (
        <>
          <PageHeader title={tn("overview")} sub={project?.name} />
          <Notice notice={error} />
        </>
      )}
      {!shown && !error && <OverviewSkeleton label={tp("loading")} />}
      {shown && (
        <div>
          <ProjectHero view={shown} code={project?.code} />
          <ProjectTools view={shown} />
          <section aria-labelledby="project-details" className="mt-10 space-y-3">
            <h2 id="project-details" className="font-display text-xl font-semibold">
              {tp("details")}
            </h2>
            <ProjectDashboard view={shown} />
          </section>
        </div>
      )}
    </section>
  );
}
