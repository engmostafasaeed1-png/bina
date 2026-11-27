"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ProjectDashboard } from "@/components/overview/ProjectDashboard";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { overviewApi, type ProjectOverview } from "@/lib/overview-api";

/** The project's dashboard (every reader role may open it; the API answers per tile). */
export default function ProjectOverviewPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const t = useTranslations("overview");
  const toNotice = usePmoErrorNotice();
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
    <section data-testid="project-overview" className="space-y-3">
      {error && <Notice notice={error} />}
      {!shown && !error && <p className="text-muted">{t("loading")}</p>}
      {shown && <ProjectDashboard view={shown} />}
    </section>
  );
}
