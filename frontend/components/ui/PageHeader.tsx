import type { ReactNode } from "react";

import type { GuideKey } from "@/lib/guides";

import { GuideToggle, ScreenGuide } from "./ScreenGuide";

export function PageHeader({
  title,
  sub,
  actions,
  titleDir,
  guide,
}: {
  title: string;
  /** One line under the title: words, or a node when the line carries pills or test ids. */
  sub?: ReactNode;
  actions?: ReactNode;
  /** `auto` when the title is a user's own text (a contract or letter title). */
  titleDir?: "auto";
  /** The screen's guide ("How this screen helps you") under the title; `projectId` fills its links. */
  guide?: { screen: GuideKey; projectId?: string };
}) {
  return (
    <>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1
            dir={titleDir}
            className="font-display text-3xl font-semibold leading-tight"
            style={{ viewTransitionName: "page-title" }}
          >
            {title}
          </h1>
          {sub ? <div className="mt-1 text-muted">{sub}</div> : null}
        </div>
        {actions || guide ? (
          <div className="flex flex-wrap items-center gap-2">
            {guide ? <GuideToggle screen={guide.screen} /> : null}
            {actions}
          </div>
        ) : null}
      </div>
      {guide ? <ScreenGuide screen={guide.screen} projectId={guide.projectId} /> : null}
    </>
  );
}
