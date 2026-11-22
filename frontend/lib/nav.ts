export type NavItem = {
  key: string;
  label: string;
  href: string;
  enabled: boolean;
  active: boolean;
};

const ITEMS = [
  { key: "overview", href: "/", enabled: false },
  { key: "tenders", href: "/tenders", enabled: false },
  { key: "contracts", href: "/documents", enabled: true },
  { key: "notices", href: "/notices", enabled: false },
  { key: "quotes", href: "/quotes", enabled: false },
  { key: "erp", href: "/erp", enabled: false },
] as const;

/** Slugs (under /[locale]/) that render the "Coming soon" empty state. */
export const COMING_SOON_SLUGS: string[] = ITEMS.filter((i) => !i.enabled && i.href !== "/").map(
  (i) => i.href.slice(1),
);

export function buildNavItems(t: (key: string) => string, activeKey?: string): NavItem[] {
  return ITEMS.map((i) => ({ ...i, label: t(i.key), active: i.key === activeKey }));
}

/** Resolve the active nav key from a locale-less pathname. */
export function activeKeyForPath(pathname: string): string | undefined {
  if (pathname === "/" || pathname === "") return "overview";
  return ITEMS.find(
    (i) => i.href !== "/" && (pathname === i.href || pathname.startsWith(i.href + "/")),
  )?.key;
}
