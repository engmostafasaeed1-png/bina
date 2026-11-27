"use client";

import { useTranslations } from "next-intl";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";

/** Shared styles of the PMO screens. */
export const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-lapis disabled:bg-page";
export const primary =
  "rounded-sm bg-lapis px-4 py-2 text-sm font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:opacity-50";
export const cell = "px-3 py-2 text-start align-top";

/** A failed call, said in words (with "Sign in again" when the session needs it). */
export function Notice({ notice }: { notice: ErrorNotice }) {
  return (
    <p
      role="alert"
      dir="auto"
      className="rounded-sm border-s-4 border-s-coral bg-surface p-2 text-sm"
    >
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
  const button =
    "min-h-11 rounded-sm border border-line px-3 py-1 text-sm focus-visible:outline-2 focus-visible:outline-lapis disabled:opacity-50";
  return (
    <nav aria-label={t("label")} className="flex items-center gap-3 text-sm">
      <button
        type="button"
        className={button}
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - pageSize))}
      >
        {t("previous")}
      </button>
      <span className="tabular-nums text-muted">
        {t("shown", { from: offset + 1, to: Math.min(offset + pageSize, total), total })}
      </span>
      <button
        type="button"
        className={button}
        disabled={offset + pageSize >= total}
        onClick={() => onChange(offset + pageSize)}
      >
        {t("next")}
      </button>
    </nav>
  );
}
