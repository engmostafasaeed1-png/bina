"use client";

import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Button } from "./Button";
import { SavedViews } from "./SavedViews";

/**
 * A wrapping row of filter controls, with a "Clear filters" button while any filter is on; with
 * `views`, the screen's saved views (its filters and sort under a name) below them.
 */
export function FilterBar({
  children,
  active,
  onClear,
  views,
}: {
  children: ReactNode;
  active: boolean;
  onClear: () => void;
  /** The screen's name for its saved views, and the address keys a view covers. */
  views?: { screen: string; keys: readonly string[] };
}) {
  const t = useTranslations("filters");
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        {children}
        {active ? (
          <Button kind="ghost" onClick={onClear}>
            {t("clear")}
          </Button>
        ) : null}
      </div>
      {views ? <SavedViews screen={views.screen} keys={views.keys} /> : null}
    </div>
  );
}
