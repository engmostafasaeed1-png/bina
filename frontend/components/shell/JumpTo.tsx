"use client";

import { Search } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { navigateWithTransition } from "@/components/ui/NavLink";
import { useRouter } from "@/i18n/navigation";
import { jumpResults, type JumpResult } from "@/lib/jump";

import { useShellNav } from "./useShellNav";

/** A field the user is typing in keeps its `/`. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.closest("input, textarea, select")) return true;
  const editable = target.closest("[contenteditable]");
  return !!editable && editable.getAttribute("contenteditable") !== "false";
}

const GROUPS: JumpResult["kind"][] = ["project", "tool", "screen"];

/** The top bar's jump box: projects, the current project's tools and company screens. */
export function JumpTo() {
  const t = useTranslations("topbar");
  const router = useRouter();
  const { items, project, projects } = useShellNav();
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      if (isTyping(e.target)) return;
      e.preventDefault();
      input.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const results = jumpResults(query, projects, project?.tools ?? [], items);
  const shown = open && query.trim() !== "";
  const optionId = (i: number) => `${listId}-${i}`;

  const close = () => {
    setQuery("");
    setOpen(false);
    setActive(-1);
  };
  const go = (result: JumpResult | undefined) => {
    if (!result) return;
    close();
    void navigateWithTransition(router, result.href);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowDown" && results.length > 0) {
      e.preventDefault();
      setOpen(true);
      setActive((i) => (i + 1) % results.length);
    } else if (e.key === "ArrowUp" && results.length > 0) {
      e.preventDefault();
      setActive((i) => (i <= 0 ? results.length - 1 : i - 1));
    } else if (e.key === "Enter" && shown) {
      e.preventDefault();
      go(results[Math.max(active, 0)]);
    }
  };

  return (
    <div className="relative min-w-0 flex-[1_1_160px] md:max-w-xl">
      <div className="flex min-h-11 items-center gap-3 rounded-ctl border border-line bg-surface-2 px-3 text-muted hover:border-lapis focus-within:outline-2 focus-within:outline-lapis">
        <Search size={16} aria-hidden="true" className="shrink-0" />
        <input
          ref={input}
          type="text"
          role="combobox"
          aria-label={t("jump")}
          aria-expanded={shown}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={shown && active >= 0 ? optionId(active) : undefined}
          placeholder={t("jumpPlaceholder")}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          className="min-h-11 min-w-0 flex-1 bg-transparent text-sm text-text placeholder:text-muted focus-visible:outline-none"
        />
        <kbd
          aria-hidden="true"
          className="rounded-[var(--radius-ctl)] border border-line px-1.5 font-sans text-[11px] text-muted"
        >
          /
        </kbd>
      </div>
      {shown && (
        <div className="absolute inset-x-0 top-full z-30 mt-1 overflow-hidden rounded-ctl border border-line bg-surface py-1 shadow-hover transition-opacity duration-[120ms] starting:opacity-0 motion-reduce:transition-none">
          {results.length === 0 ? (
            <p className="px-3 py-2.5 text-sm text-muted">{t("noMatches")}</p>
          ) : (
            <div role="listbox" id={listId} aria-label={t("jump")}>
              {GROUPS.map((kind) => {
                const group = results.map((r, i) => ({ r, i })).filter(({ r }) => r.kind === kind);
                if (group.length === 0) return null;
                return (
                  <div key={kind} role="group" aria-label={t(`groups.${kind}`)}>
                    <p
                      aria-hidden="true"
                      className="px-3 pt-2 pb-1 text-[11px] font-medium tracking-[0.05em] text-muted uppercase"
                    >
                      {t(`groups.${kind}`)}
                    </p>
                    {group.map(({ r, i }) => (
                      <div
                        key={`${r.kind}-${r.href}`}
                        id={optionId(i)}
                        role="option"
                        aria-selected={i === active}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => go(r)}
                        onMouseEnter={() => setActive(i)}
                        className={`flex min-h-11 cursor-pointer items-center px-3 text-sm text-text ${
                          i === active ? "bg-tint-lapis" : ""
                        }`}
                      >
                        <span dir="auto" title={r.label} className="truncate">
                          {r.label}
                        </span>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
