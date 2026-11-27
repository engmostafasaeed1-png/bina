"use client";

import { useTranslations } from "next-intl";
import { use } from "react";

import { PmoTabs } from "@/components/pmo/PmoTabs";
import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext, usePmoProject } from "@/components/pmo/usePmoProject";
import { Link } from "@/i18n/navigation";

/** One project: its name, our role, and the tool tabs above the tool. */
export default function ProjectLayout({
  params,
  children,
}: {
  params: Promise<{ id: string }>;
  children: React.ReactNode;
}) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo");
  const tp = useTranslations("projects");
  const state = usePmoProject(projectId);
  const { project, error } = state;

  return (
    <section className="space-y-4">
      <Link href="/projects" className="text-sm underline-offset-2 hover:underline">
        {tp("back")}
      </Link>
      {error && <Notice notice={error} />}
      {project === null && <Notice notice={{ text: t("notFound"), signInAgain: false }} />}
      {project && (
        <header>
          <h1 dir="auto" className="font-display text-2xl font-medium">
            {project.name}
          </h1>
          <p className="mt-1 text-sm text-muted">
            <span dir="auto" className="tabular-nums">
              {project.code}
            </span>
            {" · "}
            {t(`roles.${project.contract_role}`)}
          </p>
        </header>
      )}
      <PmoTabs projectId={projectId} />
      {project !== null && (
        <PmoProjectContext.Provider value={state}>
          <div>{children}</div>
        </PmoProjectContext.Provider>
      )}
    </section>
  );
}
