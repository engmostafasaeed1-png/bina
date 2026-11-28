"use client";

import { useTranslations } from "next-intl";
import { useContext } from "react";

import { PageHeader } from "@/components/ui/PageHeader";
import type { ProjectTool } from "@/lib/nav";

import { PmoProjectContext } from "./usePmoProject";

/**
 * The page title of a project's tool: the tool's name, with the project's name under it once
 * the layout has the project. The one `<h1>` of the page.
 */
export function ToolHeader({ tool }: { tool: ProjectTool }) {
  const t = useTranslations("nav.tools");
  const project = useContext(PmoProjectContext)?.project;
  return <PageHeader title={t(tool)} sub={project?.name} />;
}
