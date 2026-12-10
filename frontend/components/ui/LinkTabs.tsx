import { Link } from "@/i18n/navigation";

/**
 * Tabs chosen by `?tab=<key>` in the address: a `<nav>` of links (so a tab can be opened, shared
 * and reloaded), the current one marked `aria-current="page"`, drawn like `Segmented`. The first
 * tab is the default when the query names none or an unknown tab (see `pickTab`).
 */
export function LinkTabs<K extends string>({
  label,
  basePath,
  tabs,
  current,
}: {
  label: string;
  basePath: string;
  /** `href` replaces the default `basePath?tab=<key>` (tabs that are pages of their own). */
  tabs: readonly { key: K; label: string; href?: string }[];
  current: K;
}) {
  return (
    <nav
      aria-label={label}
      className="inline-flex max-w-full overflow-x-auto rounded-[var(--radius-ctl)] border border-line bg-surface p-1"
    >
      {tabs.map((tab) => {
        const on = tab.key === current;
        return (
          <Link
            key={tab.key}
            href={tab.href ?? `${basePath}?tab=${tab.key}`}
            aria-current={on ? "page" : undefined}
            className={`inline-flex min-h-9 items-center whitespace-nowrap rounded-lg px-3 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
              on ? "bg-nav text-white" : "text-muted hover:bg-surface-2"
            }`}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}

/** The tab the address names, else the first. */
export function pickTab<K extends string>(
  tabs: readonly { key: K }[],
  wanted: string | null | undefined,
): K {
  return tabs.find((t) => t.key === wanted)?.key ?? tabs[0].key;
}
