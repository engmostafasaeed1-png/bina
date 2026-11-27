"use client";

import { Link } from "@/i18n/navigation";

/**
 * Tabs chosen by `?tab=<key>` in the address (links, so a tab can be opened, shared and
 * reloaded). The first tab is the default when the query names none or an unknown tab.
 */
export function QueryTabs<K extends string>({
  label,
  basePath,
  tabs,
  current,
}: {
  label: string;
  basePath: string;
  tabs: readonly { key: K; label: string }[];
  current: K;
}) {
  return (
    <div role="tablist" aria-label={label} className="flex gap-1 border-b border-line">
      {tabs.map((tab) => {
        const selected = tab.key === current;
        return (
          <Link
            key={tab.key}
            href={`${basePath}?tab=${tab.key}`}
            role="tab"
            aria-selected={selected}
            className={`-mb-px border-b-2 px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-lapis ${
              selected
                ? "border-lapis font-medium"
                : "border-transparent text-muted hover:text-text"
            }`}
          >
            {tab.label}
          </Link>
        );
      })}
    </div>
  );
}

/** The tab the address names, else the first. */
export function pickTab<K extends string>(
  tabs: readonly { key: K }[],
  wanted: string | null | undefined,
): K {
  return tabs.find((t) => t.key === wanted)?.key ?? tabs[0].key;
}
