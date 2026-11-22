"use client";

import { useTranslations } from "next-intl";

import { usePathname } from "@/i18n/navigation";
import { activeKeyForPath, buildNavItems } from "@/lib/nav";

import { Sidebar } from "./Sidebar";

export function SidebarNav() {
  const t = useTranslations("nav");
  const pathname = usePathname();
  return (
    <Sidebar
      items={buildNavItems((k) => t(k), activeKeyForPath(pathname))}
      label={t("label")}
      soonLabel={t("soon")}
    />
  );
}
