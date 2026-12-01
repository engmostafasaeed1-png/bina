"use client";

import { Card } from "@/components/ui/Card";
import { Skeleton, SkeletonCards } from "@/components/ui/Skeleton";
import type { ProjectTool } from "@/lib/nav";

import { ToolHeader } from "./ToolHeader";

/**
 * What a project's tool shows the moment it is opened, while its page and data load: the tool's
 * title (the page's one `<h1>`) and placeholders. Each tool's `loading.tsx` renders it, so
 * switching tools never waits on the next page's code to show where you are.
 */
export function ToolLoading({ tool }: { tool: ProjectTool }) {
  return (
    <div className="space-y-6" aria-busy="true">
      <ToolHeader tool={tool} guide={false} />
      <SkeletonCards count={3} />
      <Card>
        <Skeleton lines={6} />
      </Card>
    </div>
  );
}
