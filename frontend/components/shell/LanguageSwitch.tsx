"use client";

import { useLocale, useTranslations } from "next-intl";

import { Link, usePathname } from "@/i18n/navigation";

export function LanguageSwitch() {
  const t = useTranslations("topbar");
  const locale = useLocale();
  const pathname = usePathname();
  const target = locale === "ar" ? "en" : "ar";
  return (
    <Link
      href={pathname}
      locale={target}
      lang={target}
      className="rounded-sm border border-white/40 px-3 py-1.5 text-sm hover:bg-white/10"
    >
      {t("language")}
    </Link>
  );
}
