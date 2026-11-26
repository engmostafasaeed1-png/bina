import { isReadable, type Entitlements, type ModuleKey } from "@/lib/entitlements";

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
  /** "admin": open for admins, "Soon" for everyone else (the page shows them the placeholder). */
  enabled: boolean | "admin";
  also?: readonly string[];
  /** The licence module that owns the item; no module means Core (always shown). */
  module?: ModuleKey;
  adminOnly?: boolean;
}[] = [
  { key: "overview", href: "/overview", enabled: "admin" },
  { key: "tenders", href: "/tenders", enabled: false, module: "tender_analysis" },
  {
    key: "contracts",
    href: "/documents",
    enabled: true,
    also: ["/projects", "/contracts", "/letters"],
  },
  { key: "notices", href: "/notices", enabled: true, module: "notices_claims" },
  { key: "quotes", href: "/quotes", enabled: false, module: "quote_levelling" },
  { key: "pmo", href: "/pmo", enabled: true, module: "pmo" },
  { key: "admin", href: "/admin/licence", enabled: true, adminOnly: true },
];

/**
 * Slugs (under /[locale]/) that `[section]` renders as the "Coming soon" empty state. An item
 * open for admins only has its own page, which shows everyone else the same placeholder.
 */
export const COMING_SOON_SLUGS: string[] = ITEMS.filter(
  (i) => i.enabled === false && i.href !== "/",
).map((i) => i.href.slice(1));

/**
 * The items this user may see: a module item only while the module is readable, the admin item
 * only for admins. An admin-open item is enabled for admins and "Soon" for everyone else. Until
 * the entitlements load, only Core items show.
 */
export function buildNavItems(
  t: (key: string) => string,
  activeKey: string | undefined,
  ent: Entitlements | null,
): NavItem[] {
  return ITEMS.filter((i) => {
    if (i.adminOnly) return ent?.is_admin === true;
    return !i.module || isReadable(ent, i.module);
  }).map(({ key, href, enabled }) => ({
    key,
    href,
    enabled: enabled === "admin" ? ent?.is_admin === true : enabled,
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
