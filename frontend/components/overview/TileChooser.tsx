"use client";

import { LayoutGrid } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

const KEY = "manara.overview.hidden";

/** The overview tiles this browser hides (by tile name); empty when none or unreadable. */
export function loadHiddenTiles(): string[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    const list: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function saveHiddenTiles(hidden: readonly string[]): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(hidden));
  } catch {
    // Blocked storage: the choice lasts for this visit.
  }
}

/** The overview tiles hidden in this browser, read after the first render. */
export function useHiddenTiles() {
  const [hidden, setHidden] = useState<string[]>([]);
  useEffect(() => setHidden(loadHiddenTiles()), []);
  const update = (next: string[]) => {
    setHidden(next);
    saveHiddenTiles(next);
  };
  return { hidden, update };
}

/**
 * "Tiles": a menu of the overview's tiles with a tick for each one shown, kept in this browser.
 * At least one tile stays shown.
 */
export function TileChooser({
  tiles,
  hidden,
  onChange,
}: {
  tiles: { name: string; title: string }[];
  hidden: readonly string[];
  onChange: (hidden: string[]) => void;
}) {
  const t = useTranslations("overview.chooser");
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const box = useRef<HTMLDivElement>(null);
  const shown = tiles.filter((x) => !hidden.includes(x.name));

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (
        e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)
      )
        setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return (
    <div ref={box} className="relative flex justify-end">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex min-h-11 items-center gap-2 rounded-ctl border border-line bg-surface px-3 text-sm font-medium hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
      >
        <LayoutGrid size={16} aria-hidden="true" />
        {t("button", { shown: shown.length, total: tiles.length })}
      </button>
      {open && (
        <fieldset
          id={menuId}
          className="absolute end-0 top-full z-20 mt-2 w-64 space-y-1 rounded-card border border-line bg-surface p-3 shadow-lg"
        >
          <legend className="sr-only">{t("legend")}</legend>
          <p className="pb-1 text-xs text-muted">{t("legend")}</p>
          {tiles.map((x) => {
            const on = !hidden.includes(x.name);
            return (
              <label key={x.name} className="flex min-h-9 items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={on}
                  disabled={on && shown.length === 1}
                  onChange={() =>
                    onChange(on ? [...hidden, x.name] : hidden.filter((n) => n !== x.name))
                  }
                  className="size-4 accent-lapis"
                />
                {x.title}
              </label>
            );
          })}
          {hidden.length > 0 && (
            <button
              type="button"
              onClick={() => onChange([])}
              className="mt-1 min-h-9 text-sm font-medium text-lapis hover:underline"
            >
              {t("showAll")}
            </button>
          )}
        </fieldset>
      )}
    </div>
  );
}
