"use client";

import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Button } from "./Button";

/** A wrapping row of filter controls, with a "Clear filters" button while any filter is on. */
export function FilterBar({
  children,
  active,
  onClear,
}: {
  children: ReactNode;
  active: boolean;
  onClear: () => void;
}) {
  const t = useTranslations("filters");
  return (
    <div className="flex flex-wrap items-end gap-3">
      {children}
      {active ? (
        <Button kind="ghost" onClick={onClear}>
          {t("clear")}
        </Button>
      ) : null}
    </div>
  );
}
