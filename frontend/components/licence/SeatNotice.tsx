"use client";

import { useTranslations } from "next-intl";

import { NOTICE } from "@/components/ui/notice";
import type { ModuleKey } from "@/lib/entitlements";

import { useEntitlements } from "./EntitlementsProvider";

/** Top of a module page: the user holds a role that writes but has no seat in the module. */
export function SeatNotice({ module }: { module: ModuleKey }) {
  const t = useTranslations("licence");
  const needsSeat = useEntitlements().data?.modules.find((m) => m.key === module)?.needs_seat;
  if (!needsSeat) return null;
  return (
    <p role="status" data-testid="seat-notice" className={`font-medium ${NOTICE.warn}`}>
      <span aria-hidden="true">ⓘ </span>
      {t("seatNotice")}
    </p>
  );
}
