"use client";

import { ChevronDown } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { navigateWithTransition } from "@/components/ui/NavLink";
import { useRouter } from "@/i18n/navigation";
import { switchProjectHref, type ProjectTool } from "@/lib/nav";
import type { PmoProjectView } from "@/lib/pmo-api";

type Props = {
  id: string;
  name: string;
  tool: ProjectTool;
  projects: PmoProjectView[];
};

/** The trail's project crumb: opens the other projects, filtered as you type. */
export function ProjectCrumb({ id, name, tool, projects }: Props) {
  const t = useTranslations("trail");
  const router = useRouter();
  const { data: ent } = useEntitlements();
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(-1);

  const q = query.trim().toLowerCase();
  const others = projects
    .filter((p) => p.id !== id)
    .filter((p) => !q || p.name.toLowerCase().includes(q) || p.code.toLowerCase().includes(q))
    .sort((a, b) => a.name.localeCompare(b.name));

  const close = (refocus: boolean) => {
    setOpen(false);
    setQuery("");
    setActive(-1);
    if (refocus) button.current?.focus();
  };
  const choose = (p: PmoProjectView | undefined) => {
    if (!p) return;
    close(false);
    void navigateWithTransition(router, switchProjectHref(p.id, tool, ent));
  };

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) close(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [open]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close(true);
    } else if (e.key === "ArrowDown" && others.length > 0) {
      e.preventDefault();
      setActive((i) => (i + 1) % others.length);
    } else if (e.key === "ArrowUp" && others.length > 0) {
      e.preventDefault();
      setActive((i) => (i <= 0 ? others.length - 1 : i - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(others[Math.max(active, 0)]);
    }
  };
  const optionId = (i: number) => `${listId}-${i}`;

  return (
    <div ref={root} className="relative min-w-0">
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => (open ? close(false) : setOpen(true))}
        className="flex min-h-11 max-w-60 min-w-0 items-center gap-1 rounded-sm px-1.5 text-text hover:bg-surface focus-visible:outline-2 focus-visible:outline-lapis"
      >
        <span dir="auto" title={name} className="truncate">
          {name}
        </span>
        <ChevronDown size={14} aria-hidden="true" className="shrink-0 text-muted" />
      </button>
      {open && (
        <div className="absolute start-0 top-full z-30 mt-1 w-72 max-w-[calc(100vw-2rem)] overflow-hidden rounded-ctl border border-line bg-surface shadow-hover transition-opacity duration-[120ms] starting:opacity-0 motion-reduce:transition-none">
          <div className="border-b border-line p-2">
            <input
              type="text"
              role="combobox"
              autoFocus
              aria-label={t("filterProjects")}
              aria-expanded="true"
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={active >= 0 ? optionId(active) : undefined}
              placeholder={t("filterProjects")}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setActive(-1);
              }}
              onKeyDown={onKeyDown}
              className="min-h-11 w-full rounded-sm border border-line bg-surface-2 px-3 text-sm text-text placeholder:text-muted focus-visible:outline-2 focus-visible:outline-lapis"
            />
          </div>
          <div
            role="listbox"
            id={listId}
            aria-label={t("switchProject")}
            className="max-h-72 overflow-y-auto py-1"
          >
            {others.map((p, i) => (
              <div
                key={p.id}
                id={optionId(i)}
                role="option"
                aria-selected={i === active}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(p)}
                onMouseEnter={() => setActive(i)}
                className={`flex min-h-11 cursor-pointer items-center px-3 text-sm text-text ${
                  i === active ? "bg-tint-lapis" : ""
                }`}
              >
                <span dir="auto" title={p.name} className="truncate">
                  {p.name}
                </span>
              </div>
            ))}
          </div>
          {others.length === 0 && (
            <p className="px-3 pb-2.5 text-sm text-muted">{t("noProjects")}</p>
          )}
        </div>
      )}
    </div>
  );
}
