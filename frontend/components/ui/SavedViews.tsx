"use client";

import { Bookmark, BookmarkPlus, X } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import {
  applyView,
  deleteView,
  loadViews,
  pickQuery,
  saveView,
  type SavedView,
} from "@/lib/saved-views";

import { Button } from "./Button";
import { FIELD_BASE } from "./Field";

/**
 * Saved views of a screen: the current filters and sort saved under a name, shown as chips
 * that bring them back in one click. Kept in this browser.
 */
export function SavedViews({ screen, keys }: { screen: string; keys: readonly string[] }) {
  const t = useTranslations("filters.views");
  const params = useSearchParams();
  const current = pickQuery(params?.toString() ?? "", keys);
  const [views, setViews] = useState<SavedView[]>([]);
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const inputId = useId();

  // Read after the first render: the server has no saved views.
  useEffect(() => setViews(loadViews(screen)), [screen]);

  const open = (view: SavedView) => {
    const { pathname, search, hash } = window.location;
    window.history.replaceState(
      null,
      "",
      `${pathname}${applyView(search, keys, view.query)}${hash}`,
    );
  };

  const save = () => {
    if (!name.trim()) return;
    setViews(saveView(screen, name, current));
    setName("");
    setNaming(false);
  };

  if (views.length === 0 && !current && !naming) return null;

  return (
    <div
      role="group"
      aria-label={t("label")}
      data-testid="saved-views"
      className="flex flex-wrap items-center gap-2 text-sm"
    >
      <span className="flex items-center gap-1 text-muted">
        <Bookmark size={14} aria-hidden="true" />
        {t("label")}
      </span>
      {views.map((v) => {
        const on = v.query === current;
        return (
          <span
            key={v.name}
            className={`inline-flex items-center rounded-full border ${
              on ? "border-lapis bg-tint-lapis text-lapis" : "border-line bg-surface text-text"
            }`}
          >
            <button
              type="button"
              aria-pressed={on}
              onClick={() => open(v)}
              className="min-h-9 ps-3 pe-1 font-medium focus-visible:outline-2 focus-visible:outline-lapis"
            >
              {v.name}
            </button>
            <button
              type="button"
              aria-label={t("delete", { name: v.name })}
              onClick={() => setViews(deleteView(screen, v.name))}
              className="grid size-8 place-items-center rounded-full text-muted hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
            >
              <X size={12} aria-hidden="true" />
            </button>
          </span>
        );
      })}
      {naming ? (
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <label htmlFor={inputId} className="sr-only">
            {t("name")}
          </label>
          <input
            id={inputId}
            autoFocus
            value={name}
            maxLength={60}
            placeholder={t("name")}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setNaming(false);
            }}
            className={`${FIELD_BASE} w-44`}
          />
          <Button type="submit" kind="ghost" disabled={!name.trim()}>
            {t("save")}
          </Button>
          <Button kind="ghost" onClick={() => setNaming(false)}>
            {t("cancel")}
          </Button>
        </form>
      ) : current && !views.some((v) => v.query === current) ? (
        <Button kind="ghost" onClick={() => setNaming(true)}>
          <BookmarkPlus size={14} aria-hidden="true" />
          {t("saveCurrent")}
        </Button>
      ) : null}
    </div>
  );
}
