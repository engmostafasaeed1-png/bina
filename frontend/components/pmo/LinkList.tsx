"use client";

import { useTranslations } from "next-intl";

import type { LinkItem } from "@/lib/pmo-api";

import { cell } from "./ui";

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
  if (links.length === 0) return <p className="text-muted">{t("empty")}</p>;
  const allSelected = links.every((l) => selected.has(l.id));
  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start text-sm">
        <thead>
          <tr className="border-b border-line text-muted">
            {selectable && (
              <th scope="col" className={cell}>
                <input
                  type="checkbox"
                  aria-label={t("selectAll")}
                  checked={allSelected}
                  onChange={onToggleAll}
                />
              </th>
            )}
            {(["link", "basis", "confidence", "reason"] as const).map((c) => (
              <th key={c} scope="col" className={`${cell} font-medium`}>
                {t(`columns.${c}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {links.map((l) => (
            <tr key={l.id} data-testid="link-row" className="border-b border-line last:border-b-0">
              {selectable && (
                <td className={cell}>
                  <input
                    type="checkbox"
                    aria-label={t("select", { left: l.left.label, right: l.right.label })}
                    checked={selected.has(l.id)}
                    onChange={() => onToggle(l.id)}
                  />
                </td>
              )}
              <td className={cell}>
                <span dir="auto">{l.left.label}</span>
                <span className="mx-2 text-muted">↔</span>
                <span dir="auto">{l.right.label}</span>
                {l.basis === "ai" && (
                  <span
                    data-testid="ai-badge"
                    className="ms-2 inline-block rounded-sm bg-concrete px-1.5 py-0.5 text-xs"
                  >
                    {t("aiBadge")}
                  </span>
                )}
              </td>
              <td className={cell}>{t(`basis.${l.basis}`)}</td>
              <td className={cell}>{t(`confidence.${l.confidence}`)}</td>
              <td className={cell} dir="auto">
                {l.reason}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
