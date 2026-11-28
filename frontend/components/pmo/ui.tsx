"use client";

import { useTranslations } from "next-intl";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Button, buttonClass } from "@/components/ui/Button";
import { FIELD_BASE, FIELD_TEXTAREA } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";

/** Shared styles of the PMO screens: aliases of the kit's classes, for the screens not yet moved. */
export const field = FIELD_BASE;
export const fieldTextarea = FIELD_TEXTAREA;
export const primary = buttonClass("brass");
// Intentionally separate from the kit's `TD_CLASS`: the dashboard table has no row borders.
export const cell = "px-3 py-2 text-start align-top";

/** A failed call, said in words (with "Sign in again" when the session needs it). */
export function Notice({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

/** Previous / next over a list the API pages (`limit` / `offset`), with "1–50 of 120". */
export function Pager({
  total,
  offset,
  pageSize,
  onChange,
}: {
  total: number;
  offset: number;
  pageSize: number;
  onChange: (offset: number) => void;
}) {
  const t = useTranslations("pmo.pager");
  if (total <= pageSize && offset === 0) return null;
  return (
    <nav aria-label={t("label")} className="flex items-center gap-3 text-sm">
      <Button
        kind="ghost"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - pageSize))}
      >
        {t("previous")}
      </Button>
      <span className="tabular-nums text-muted">
        {t("shown", { from: offset + 1, to: Math.min(offset + pageSize, total), total })}
      </span>
      <Button
        kind="ghost"
        disabled={offset + pageSize >= total}
        onClick={() => onChange(offset + pageSize)}
      >
        {t("next")}
      </Button>
    </nav>
  );
}
