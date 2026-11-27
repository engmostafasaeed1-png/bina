"use client";

/** The search box above a list-and-detail screen's cards: filters them as the user types. */
export function ListSearch({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="block">
      <span className="sr-only">{label}</span>
      <input
        type="search"
        dir="auto"
        value={value}
        placeholder={label}
        onChange={(e) => onChange(e.target.value)}
        className="min-h-11 w-full rounded-[var(--radius-ctl)] border border-line bg-surface px-3 outline-none focus:border-lapis focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
      />
    </label>
  );
}

/** Whether a card's words contain the search, case-insensitively (an empty search keeps all). */
export function matchesSearch(search: string, ...words: (string | null | undefined)[]): boolean {
  const needle = search.trim().toLocaleLowerCase();
  if (!needle) return true;
  return words.some((w) => w?.toLocaleLowerCase().includes(needle));
}
