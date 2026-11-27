"use client";

import { useLocale, useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { NavIcon } from "@/components/shell/icons";
import { ToolTile } from "@/components/ui/ToolTile";
import { buildProjectTools, type ProjectTool } from "@/lib/nav";
import type { ProjectOverview } from "@/lib/overview-api";
import { TOOL_GROUPS, toolFigure, type FigurePart } from "@/lib/project-overview";

const DOT_COLOUR = { lapis: "bg-lapis", brass: "bg-brass", teal: "bg-teal" } as const;

/** "24 November" / "24 نوفمبر": the day and month, Latin digits, in the reader's language. */
function dayMonth(value: string, locale: string): string {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return new Intl.DateTimeFormat(`${locale === "ar" ? "ar" : "en-GB"}-u-nu-latn`, {
    day: "numeric",
    month: "long",
  }).format(d);
}

/**
 * The project's tools as tiles in three groups, each with its figure. Only the tools this
 * company may see are shown (the same rule as the side menu); a group with none is left out.
 */
export function ProjectTools({ view }: { view: ProjectOverview }) {
  const t = useTranslations("projectOverview");
  const tn = useTranslations("nav");
  const ts = useTranslations("scheduleStatus");
  const locale = useLocale();
  const { data: ent } = useEntitlements();
  const shown = new Map(
    buildProjectTools((k) => tn(k), view.project_id, undefined, ent).map((i) => [i.key, i]),
  );

  const text = (p: FigurePart): string => {
    switch (p.id) {
      case "spi":
      case "cpi":
        return t(`figure.${p.id}`, { value: p.value });
      case "lastImport":
        return t("figure.lastImport", { date: dayMonth(p.at, locale) });
      case "role":
        return t("figure.role", { role: t(`roles.${p.role}`) });
      case "schedule":
        return ts(p.status, { days: p.days ?? 0 });
      case "open":
      case "approved":
      case "awaiting":
      case "mailOverdue":
      case "overdue":
      case "due7":
      case "due14":
      case "due30":
        return t(`figure.${p.id}`, { count: p.count });
      default:
        return t(`figure.${p.id}`);
    }
  };

  return (
    <div className="space-y-8">
      {TOOL_GROUPS.map((group) => {
        const tools = group.tools.filter((tool): tool is ProjectTool => shown.has(tool));
        if (tools.length === 0) return null;
        const headingId = `tools-${group.key}`;
        return (
          <section key={group.key} aria-labelledby={headingId} data-group={group.key}>
            <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span
                aria-hidden="true"
                className={`size-3 flex-none self-center rounded-full ${DOT_COLOUR[group.accent]}`}
              />
              <h2 id={headingId} className="font-display text-xl font-semibold">
                {t(`groups.${group.key}.title`)}
              </h2>
              <p className="text-muted">{t(`groups.${group.key}.sub`)}</p>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {tools.map((tool) => {
                const item = shown.get(tool)!;
                const parts = toolFigure(tool, view);
                return (
                  <ToolTile
                    key={tool}
                    href={item.href}
                    icon={<NavIcon name={item.icon} className="size-[22px]" />}
                    label={item.label}
                    description={t(`tools.${tool}`)}
                    figure={parts ? parts.map(text).join(t("figure.sep")) : undefined}
                    accent={group.accent}
                  />
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}
