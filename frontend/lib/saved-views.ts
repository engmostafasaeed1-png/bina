/**
 * A screen's saved views: named sets of its filters and sort, kept in this browser
 * (`manara.views.<screen>`). A view is the part of the address's query it covers.
 */

export type SavedView = { name: string; query: string };

const PREFIX = "manara.views.";
const MAX_VIEWS = 12;

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function loadViews(screen: string): SavedView[] {
  try {
    const raw = storage()?.getItem(PREFIX + screen);
    const list: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(list)) return [];
    return list.filter(
      (v): v is SavedView =>
        !!v && typeof v === "object" && typeof v.name === "string" && typeof v.query === "string",
    );
  } catch {
    return [];
  }
}

function store(screen: string, views: SavedView[]): void {
  try {
    storage()?.setItem(PREFIX + screen, JSON.stringify(views));
  } catch {
    // A full or blocked storage keeps the views of this visit only.
  }
}

/** The given keys of a query, in their given order: `a=1&b=2` (no `?`), "" when none is set. */
export function pickQuery(search: string, keys: readonly string[]): string {
  const from = new URLSearchParams(search);
  const out = new URLSearchParams();
  for (const k of keys) {
    const v = from.get(k);
    if (v) out.set(k, v);
  }
  return out.toString();
}

/** `search` with the keys replaced by the view's values (and pages reset): `?…` or "". */
export function applyView(search: string, keys: readonly string[], view: string): string {
  const params = new URLSearchParams(search);
  for (const k of [...keys, "offset", "page"]) params.delete(k);
  for (const [k, v] of new URLSearchParams(view)) if (keys.includes(k)) params.set(k, v);
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** Saves (or replaces, by name) a view; the newest first, at most twelve. */
export function saveView(screen: string, name: string, query: string): SavedView[] {
  const clean = name.trim().slice(0, 60);
  if (!clean) return loadViews(screen);
  const rest = loadViews(screen).filter((v) => v.name !== clean);
  const views = [{ name: clean, query }, ...rest].slice(0, MAX_VIEWS);
  store(screen, views);
  return views;
}

export function deleteView(screen: string, name: string): SavedView[] {
  const views = loadViews(screen).filter((v) => v.name !== name);
  store(screen, views);
  return views;
}
