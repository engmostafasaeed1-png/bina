"use client";

import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import type { LinkItem } from "@/lib/pmo-api";

/**
 * One page of links: left ↔ right, the basis and confidence in words, and the reason. Links
 * Claude suggested carry "Suggested by Claude". With `selectable`, each row and the whole page
 * can be selected for the bulk bar.
 */
export function LinkList({
  links,
  selectable,
  selected,
  onToggle,
  onToggleAll,
}: {
  links: readonly LinkItem[];
  selectable: boolean;
  selected: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onToggleAll: () => void;
}) {
  const t = useTranslations("pmo.links");
  if (links.length === 0) return <EmptyState compact title={t("empty")} />;
  const allSelected = links.every((l) => selected.has(l.id));
  const columns: Column<LinkItem>[] = [
    ...(selectable
      ? [
          {
            key: "select",
            header: (
              <input
                type="checkbox"
                className="size-5"
                aria-label={t("selectAll")}
                checked={allSelected}
                onChange={onToggleAll}
              />
            ),
            cell: (l: LinkItem) => (
              <input
                type="checkbox"
                className="size-5"
                aria-label={t("select", { left: l.left.label, right: l.right.label })}
                checked={selected.has(l.id)}
                onChange={() => onToggle(l.id)}
              />
            ),
          } satisfies Column<LinkItem>,
        ]
      : []),
    {
      key: "link",
      header: t("columns.link"),
      cell: (l) => (
        <>
          <span dir="auto">{l.left.label}</span>
          <span className="mx-2 text-muted">↔</span>
          <span dir="auto">{l.right.label}</span>
          {l.basis === "ai" && (
            <span className="ms-2 inline-block">
              <Pill tone="lapis" data-testid="ai-badge">
                {t("aiBadge")}
              </Pill>
            </span>
          )}
        </>
      ),
    },
    { key: "basis", header: t("columns.basis"), cell: (l) => t(`basis.${l.basis}`) },
    {
      key: "confidence",
      header: t("columns.confidence"),
      cell: (l) => t(`confidence.${l.confidence}`),
    },
    { key: "reason", header: t("columns.reason"), cell: (l) => <span dir="auto">{l.reason}</span> },
  ];
  return (
    <DataTable
      caption={t("tableCaption")}
      columns={columns}
      rows={[...links]}
      rowKey={(l) => l.id}
      rowTestId="link-row"
    />
  );
}
