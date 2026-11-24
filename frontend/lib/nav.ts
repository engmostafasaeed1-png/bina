export type NavItem = {
  key: string;
  label: string;
  href: string;
  enabled: boolean;
  active: boolean;
};

// `also`: other path prefixes that belong to the item (projects, registers and letters are
// Contracts).
const ITEMS: readonly {
  key: string;
  href: string;
  enabled: boolean;
  also?: readonly string[];
}[] = [
  { key: "overview", href: "/overview", enabled: false },
  { key: "tenders", href: "/tenders", enabled: false },
  {
    key: "contracts",
    href: "/documents",
    enabled: true,
    also: ["/projects", "/contracts", "/letters"],
  },
  { key: "notices", href: "/notices", enabled: true },
  { key: "quotes", href: "/quotes", enabled: false },
  { key: "erp", href: "/erp", enabled: false },
];

/** Slugs (under /[locale]/) that render the "Coming soon" empty state. */
export const COMING_SOON_SLUGS: string[] = ITEMS.filter((i) => !i.enabled && i.href !== "/").map(
  (i) => i.href.slice(1),
);

export function buildNavItems(t: (key: string) => string, activeKey?: string): NavItem[] {
  return ITEMS.map(({ key, href, enabled }) => ({
    key,
    href,
    enabled,
    label: t(key),
    active: key === activeKey,
  }));
}

/** Resolve the active nav key from a locale-less pathname. */
export function activeKeyForPath(pathname: string): string | undefined {
  // The home screen is Deadlines.
  if (pathname === "/" || pathname === "") return "notices";
  const under = (prefix: string) => pathname === prefix || pathname.startsWith(prefix + "/");
  return ITEMS.find((i) => i.href !== "/" && [i.href, ...(i.also ?? [])].some(under))?.key;
}
