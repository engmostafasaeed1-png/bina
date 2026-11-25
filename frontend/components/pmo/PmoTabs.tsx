"use client";

import { useTranslations } from "next-intl";

import { Link, usePathname } from "@/i18n/navigation";

const TABS = [
  { slug: "schedule", label: "schedule" },
  { slug: "correspondence", label: "correspondence" },
  { slug: "change-records", label: "changeRecords" },
  { slug: "cost", label: "cost" },
  { slug: "imports", label: "imports" },
  { slug: "links", label: "links" },
  { slug: "settings", label: "settings" },
] as const;

/** The sections of one PMO project. */
export function PmoTabs({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo.tabs");
  const pathname = usePathname();
  const base = `/pmo/${encodeURIComponent(projectId)}`;
  return (
    <nav aria-label={t("label")} className="flex flex-wrap gap-1 border-b border-line">
      {TABS.map(({ slug, label }) => {
        const href = `${base}/${slug}`;
        const active = pathname === href || pathname.startsWith(href + "/");
        return (
          <Link
            key={slug}
            href={href}
            aria-current={active ? "page" : undefined}
            className={`-mb-px border-b-2 px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-steel ${
              active ? "border-safety font-medium" : "border-transparent text-muted hover:text-text"
            }`}
          >
            {t(label)}
          </Link>
        );
      })}
    </nav>
  );
}
