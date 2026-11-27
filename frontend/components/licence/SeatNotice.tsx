"use client";

import { useTranslations } from "next-intl";

import type { ModuleKey } from "@/lib/entitlements";

import { useEntitlements } from "./EntitlementsProvider";

/** Top of a module page: the user holds a role that writes but has no seat in the module. */
export function SeatNotice({ module }: { module: ModuleKey }) {
  const t = useTranslations("licence");
  const needsSeat = useEntitlements().data?.modules.find((m) => m.key === module)?.needs_seat;
  if (!needsSeat) return null;
  return (
    <p
      role="status"
      data-testid="seat-notice"
      className="rounded-sm border-s-4 border-s-amber bg-surface p-4 text-sm font-medium"
    >
      <span aria-hidden="true">ⓘ </span>
      {t("seatNotice")}
    </p>
  );
}
