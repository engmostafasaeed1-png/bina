const KEY = "manara.recentProjects";
const MAX = 5;

/** The ids of the projects opened last, newest first; [] when storage is unavailable or odd. */
export function readRecent(): string[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === null) return [];
    const value: unknown = JSON.parse(raw);
    if (Array.isArray(value) && value.every((v) => typeof v === "string")) return value;
  } catch {
    // Storage blocked or not JSON: no history.
  }
  return [];
}

/** Put a project at the head of the list (at most five); does nothing when storage throws. */
export function pushRecent(id: string): void {
  try {
    const next = [id, ...readRecent().filter((x) => x !== id)].slice(0, MAX);
    window.localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    // Storage blocked: the list is a convenience only.
  }
}

/** The stored ids that are still projects, in stored order and each once, then filled to five by name. */
export function recentProjects<P extends { id: string; name: string }>(
  all: P[],
  recent: string[],
): P[] {
  const byId = new Map(all.map((p) => [p.id, p]));
  const picked = [...new Set(recent)].flatMap((id) => byId.get(id) ?? []).slice(0, MAX);
  const taken = new Set(picked.map((p) => p.id));
  const fill = all.filter((p) => !taken.has(p.id)).sort((a, b) => a.name.localeCompare(b.name));
  return [...picked, ...fill].slice(0, MAX);
}
