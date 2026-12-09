"use client";

import { useTranslations } from "next-intl";
import { use, useContext } from "react";

import { AskPmoAgent } from "@/components/overview/AskPmoAgent";
import { ProjectDashboard } from "@/components/overview/ProjectDashboard";
import { ProjectHero } from "@/components/overview/ProjectHero";
import { ProjectTools } from "@/components/overview/ProjectTools";
import { StatusSummary } from "@/components/overview/StatusSummary";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { PageHeader } from "@/components/ui/PageHeader";
import { GuideToggle, ScreenGuide } from "@/components/ui/ScreenGuide";
import { Skeleton } from "@/components/ui/Skeleton";
import { CACHE_KEYS, useCached } from "@/lib/cache";
import { overviewApi } from "@/lib/overview-api";

/** The shape of the page while it loads: the banner, then a grid of tiles. */
function OverviewSkeleton({ label }: { label: string }) {
  return (
    <div data-testid="overview-skeleton" aria-busy="true">
      <p role="status" className="sr-only">
        {label}
      </p>
      <div
        aria-hidden="true"
        className="mb-6 min-h-[371px] animate-pulse sm:min-h-[242px] rounded-[var(--radius-hero)] bg-line motion-reduce:animate-none"
      />
      <div aria-hidden="true" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 8 }, (_, i) => (
          <div
            key={i}
            className="min-h-[122px] rounded-[var(--radius-card)] border border-line bg-surface p-4"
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
  const { data: view, error: failure } = useCached(CACHE_KEYS.projectOverview(id), () =>
    overviewApi.getProjectOverview(id),
  );
  const error = failure ? toNotice(failure) : null;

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
          <div className="print:hidden">
            <ProjectHero view={shown} code={project?.code} />
            <div className="-mt-3 mb-3 flex flex-wrap items-center justify-end gap-2 empty:hidden">
              <AskPmoAgent projectId={id} />
              <GuideToggle screen="overview" />
            </div>
            <ScreenGuide screen="overview" projectId={id} />
            <ProjectTools view={shown} />
          </div>
          <StatusSummary projectId={id} />
          <section aria-labelledby="project-details" className="mt-10 space-y-3 print:hidden">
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
