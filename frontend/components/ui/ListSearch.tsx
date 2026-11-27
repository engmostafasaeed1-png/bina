"use client";

/**
 * The search box of a list-and-detail screen. Above the cards its label is for screen readers
 * only (the placeholder says it); inside a filter form, `showLabel` shows it like the form's
 * other labels.
 */
export function ListSearch({
  label,
  value,
  onChange,
  showLabel = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  showLabel?: boolean;
}) {
  return (
    <label className={showLabel ? "flex flex-col gap-1" : "block"}>
      <span className={showLabel ? "" : "sr-only"}>{label}</span>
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
