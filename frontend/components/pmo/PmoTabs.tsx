"use client";

import { useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { Link, usePathname } from "@/i18n/navigation";
import { isReadable, type ModuleKey } from "@/lib/entitlements";
import { projectHref, type ProjectTool } from "@/lib/nav";

/** `module`: the licence module the tool belongs to; none means Core (always shown). */
const TABS: readonly { tool: ProjectTool; label: string; module?: ModuleKey }[] = [
  { tool: "overview", label: "overview" },
  { tool: "schedule", label: "schedule", module: "pmo" },
  { tool: "correspondence", label: "correspondence", module: "pmo" },
  { tool: "change-records", label: "changeRecords", module: "pmo" },
  { tool: "cost", label: "cost", module: "pmo" },
  { tool: "contract", label: "contract" },
  { tool: "deadlines", label: "deadlines", module: "notices_claims" },
  { tool: "imports", label: "imports", module: "pmo" },
  { tool: "settings", label: "settings", module: "pmo" },
];

/** The tools of one project; those of a module the company cannot read are left out. */
export function PmoTabs({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo.tabs");
  const pathname = usePathname();
  const { data: ent } = useEntitlements();
  return (
    <nav aria-label={t("label")} className="flex flex-wrap gap-1 border-b border-line">
      {TABS.filter((tab) => !tab.module || isReadable(ent, tab.module)).map(({ tool, label }) => {
        const href = projectHref(projectId, tool);
        const active = pathname === href || pathname.startsWith(href + "/");
        return (
          <Link
            key={tool}
            href={href}
            aria-current={active ? "page" : undefined}
            className={`-mb-px border-b-2 px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-lapis ${
              active ? "border-lapis font-medium" : "border-transparent text-muted hover:text-text"
            }`}
          >
            {t(label)}
          </Link>
        );
      })}
    </nav>
  );
}
