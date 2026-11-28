"use client";

import { useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { usePathname } from "@/i18n/navigation";
import { activeKeyForPath, buildNavItems } from "@/lib/nav";

import { Sidebar } from "./Sidebar";

export function SidebarNav() {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const { data: ent } = useEntitlements();
  return (
    <Sidebar
      items={buildNavItems((k) => t(k), activeKeyForPath(pathname), ent)}
      label={t("label")}
      soonLabel={t("soon")}
    />
  );
}
