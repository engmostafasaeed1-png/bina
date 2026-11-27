"use client";

import { useTranslations } from "next-intl";
import { use, useEffect } from "react";

import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext, usePmoProject } from "@/components/pmo/usePmoProject";
import { pushRecent } from "@/lib/recent-projects";

/**
 * One project's tools. The side menu names the project's tools and the Overview's tiles lead to
 * them, so the layout adds no header of its own (each tool's page title does); it loads the
 * project for them, notes it among the recent projects, and says so when it is not found.
 */
export default function ProjectLayout({
  params,
  children,
}: {
  params: Promise<{ id: string }>;
  children: React.ReactNode;
}) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo");
  const state = usePmoProject(projectId);
  const { project, error } = state;
  const exists = Boolean(project);

  useEffect(() => {
    if (exists) pushRecent(projectId);
  }, [exists, projectId]);

  return (
    <section className="space-y-4">
      {error && <Notice notice={error} />}
      {project === null && <Notice notice={{ text: t("notFound"), signInAgain: false }} />}
      {project !== null && (
        <PmoProjectContext.Provider value={state}>
          <div>{children}</div>
        </PmoProjectContext.Provider>
      )}
    </section>
  );
}
