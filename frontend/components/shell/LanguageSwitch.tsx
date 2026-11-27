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
      className="inline-flex min-h-11 items-center rounded-ctl px-3 text-sm text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
    >
      {t("language")}
    </Link>
  );
}
