/**
 * Whether any of a row's words contains the search, case-insensitively (an empty search keeps
 * every row; a missing word matches nothing).
 */
export function matchesSearch(search: string, ...words: (string | null | undefined)[]): boolean {
  const needle = search.trim().toLocaleLowerCase();
  if (!needle) return true;
  return words.some((w) => w?.toLocaleLowerCase().includes(needle));
}
