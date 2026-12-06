"use client";

import { useTranslations } from "next-intl";
import { useContext } from "react";

import { PageHeader } from "@/components/ui/PageHeader";
import type { GuideKey } from "@/lib/guides";
import type { ProjectTool } from "@/lib/nav";

import { PmoProjectContext } from "./usePmoProject";

/** Each project tool's guide; a tool missing here has none. */
const TOOL_GUIDES: Partial<Record<ProjectTool, GuideKey>> = {
  overview: "overview",
  schedule: "schedule",
  cost: "cost",
  "change-records": "changeRecords",
  correspondence: "correspondence",
  contract: "contract",
  deadlines: "deadlines",
  imports: "imports",
  settings: "projectSettings",
  tenders: "tenders",
  escrow: "escrow",
  escalation: "escalation",
};

/**
 * The page title of a project's tool: the tool's name, with the project's name under it once
 * the layout has the project, and the tool's guide under that (`guide={false}` leaves it out,
 * for a page inside a tool such as one import's report). The one `<h1>` of the page.
 */
export function ToolHeader({ tool, guide = true }: { tool: ProjectTool; guide?: boolean }) {
  const t = useTranslations("nav.tools");
  const project = useContext(PmoProjectContext)?.project;
  const screen = guide ? TOOL_GUIDES[tool] : undefined;
  return (
    <PageHeader
      title={t(tool)}
      sub={project?.name}
      guide={screen ? { screen, projectId: project?.id } : undefined}
    />
  );
}
