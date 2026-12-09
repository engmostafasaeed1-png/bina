"use client";

import { History, Plus, X } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { pmoAgentApi, type PmoConversation } from "@/lib/pmo-agent-api";

import { PmoAgentChat } from "./PmoAgentChat";

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

const ICON_BUTTON =
  "inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-ctl)] px-2.5 text-sm text-muted hover:bg-surface-2 hover:text-text focus-visible:outline-2 focus-visible:outline-lapis";

/**
 * The PMO assistant as a drawer: a chat about the project (or, with no `projectId`, about the
 * portfolio) with its conversations a click away. It is a modal dialog: focus moves in, Tab stays
 * inside, Escape closes it and focus returns to what opened it. `extraActions` is a slot in the
 * header for actions that belong to the conversation (the status summary plugs in there); it is
 * rendered as passed.
 */
export function PmoAgentPanel({
  projectId,
  open,
  onClose,
  extraActions,
}: {
  projectId: string | null;
  open: boolean;
  onClose: () => void;
  extraActions?: ReactNode;
}) {
  const t = useTranslations("pmoAgent");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const dialog = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const historyId = useId();
  const [conversations, setConversations] = useState<PmoConversation[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  // Set once the person opens a conversation or starts a new one: a later read keeps it.
  const picked = useRef(false);

  const load = useCallback(() => {
    let cancelled = false;
    pmoAgentApi
      .listConversations(projectId)
      .then((list) => {
        if (cancelled) return;
        setConversations(list);
        // A fresh question is the calm start; a turn still being written is picked up.
        if (!picked.current) setSelected(list.find((c) => c.running)?.id ?? null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  useEffect(() => {
    if (!open) {
      picked.current = false;
      return;
    }
    setError(null);
    return load();
  }, [open, load]);

  // Another project's conversations are not this one's.
  useEffect(() => {
    picked.current = false;
    setSelected(null);
    setConversations(null);
  }, [projectId]);

  // Focus moves in on opening (to the message box) and back to the opener on closing.
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const box = dialog.current;
    (box?.querySelector<HTMLElement>("textarea") ?? box)?.focus();
    return () => opener?.focus();
  }, [open]);

  // Focus never leaves the drawer while it is open.
  useEffect(() => {
    if (!open) return;
    const pull = (e: FocusEvent) => {
      const box = dialog.current;
      if (box && e.target instanceof Node && !box.contains(e.target)) {
        (box.querySelector<HTMLElement>(FOCUSABLE) ?? box).focus();
      }
    };
    document.addEventListener("focusin", pull);
    return () => document.removeEventListener("focusin", pull);
  }, [open]);

  if (!open) return null;

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== "Tab") return;
    const box = dialog.current;
    if (!box) return;
    const items = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)];
    if (items.length === 0) {
      e.preventDefault();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const at = document.activeElement;
    if (e.shiftKey && (at === first || at === box)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && at === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const choose = (id: string | null) => {
    picked.current = true;
    setSelected(id);
    setShowHistory(false);
  };

  return (
    <>
      <div
        aria-hidden="true"
        className="fixed inset-0 z-40 bg-black/30"
        onMouseDown={onClose}
        data-testid="pmo-agent-backdrop"
      />
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        dir={locale === "ar" ? "rtl" : "ltr"}
        onKeyDown={onKeyDown}
        data-testid="pmo-agent-panel"
        className="fixed inset-y-0 end-0 z-50 flex w-full max-w-[30rem] flex-col border-s border-line bg-page shadow-xl outline-none"
      >
        <header className="space-y-2 border-b border-line bg-surface px-4 py-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h2 id={titleId} className="font-display text-lg font-semibold">
                {t("heading")}
              </h2>
              <p className="text-xs text-muted">
                {projectId === null ? t("scopePortfolio") : t("scopeProject")}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label={t("close")}
              className="inline-flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-ctl)] text-muted hover:bg-surface-2 hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <button
              type="button"
              aria-expanded={showHistory}
              aria-controls={historyId}
              onClick={() => setShowHistory(!showHistory)}
              className={ICON_BUTTON}
            >
              <History size={16} aria-hidden="true" />
              {t("history")}
            </button>
            <button type="button" onClick={() => choose(null)} className={ICON_BUTTON}>
              <Plus size={16} aria-hidden="true" />
              {t("newConversation")}
            </button>
            {extraActions}
          </div>
          {showHistory && (
            <div
              id={historyId}
              className="max-h-56 overflow-y-auto rounded-[var(--radius-ctl)] border border-line"
            >
              {conversations !== null && conversations.length === 0 ? (
                <p className="p-3 text-sm text-muted">{t("noConversations")}</p>
              ) : (
                <ul data-testid="pmo-agent-conversations" className="divide-y divide-line">
                  {(conversations ?? []).map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        aria-current={c.id === selected ? "true" : undefined}
                        onClick={() => choose(c.id)}
                        className="block w-full px-3 py-2 text-start text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis aria-[current=true]:bg-page aria-[current=true]:font-medium"
                      >
                        <span dir="auto" className="line-clamp-2">
                          {c.title || t("untitled")}
                        </span>
                        <span className="mt-0.5 block text-xs text-muted">
                          <DualDate value={c.updated_at} />
                          {c.running && <> · {t("runningConversation")}</>}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {error && <Notice notice={error} />}
        </header>
        <PmoAgentChat
          projectId={projectId}
          conversationId={selected}
          language={locale}
          onCreated={(c) => {
            picked.current = true;
            setConversations((list) => [c, ...(list ?? []).filter((x) => x.id !== c.id)]);
            setSelected(c.id);
          }}
          onChanged={load}
        />
      </div>
    </>
  );
}
