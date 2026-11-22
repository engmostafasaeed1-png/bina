import { useTranslations } from "next-intl";

import { LanguageSwitch } from "./LanguageSwitch";

export function TopBar() {
  const t = useTranslations();
  return (
    <header className="flex h-14 items-center gap-4 bg-ink px-4 text-white">
      <span className="font-display text-lg font-medium">{t("brand.name")}</span>
      <button
        type="button"
        aria-label={t("topbar.switcher")}
        className="rounded-sm border border-white/30 px-3 py-1.5 text-sm hover:bg-white/10"
      >
        {t("topbar.tenant")} <span aria-hidden="true">&rsaquo;</span> {t("topbar.project")}
      </button>
      <form role="search" className="ms-auto max-w-md flex-1">
        <input
          type="search"
          aria-label={t("topbar.search")}
          placeholder={t("topbar.searchPlaceholder")}
          className="w-full rounded-sm border border-white/30 bg-white/10 px-3 py-1.5 text-sm text-white placeholder:text-white/60"
        />
      </form>
      <button
        type="button"
        aria-label={t("topbar.notifications")}
        className="rounded-sm border border-white/30 px-2.5 py-1.5 hover:bg-white/10"
      >
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          aria-hidden="true"
        >
          <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
      </button>
      <LanguageSwitch />
    </header>
  );
}
