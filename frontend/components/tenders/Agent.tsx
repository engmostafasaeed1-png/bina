"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { tendersApi, useTenderError, type AgentConversationView } from "@/lib/tenders-api";

import { AgentChat } from "./AgentChat";
import { EarlierQuestions } from "./EarlierQuestions";

/**
 * The tender agent tab: the tender's conversations (the latest opened first), "New
 * conversation", the open conversation's chat, and below it the questions asked of the old
 * assistant, read only. Every reader can talk to the agent; only an editor confirms a run it
 * proposes or asks for a second opinion.
 */
export function AgentTab({
  tenderId,
  canEdit,
  decided = false,
}: {
  tenderId: string;
  canEdit: boolean;
  /** Awarded or cancelled: the agent still answers, but its proposed runs can't be confirmed. */
  decided?: boolean;
}) {
  const t = useTranslations("tenders.agent");
  const toNotice = useTenderError();
  const [conversations, setConversations] = useState<AgentConversationView[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  // Set once the person picks a conversation (or a new one): a later read no longer opens one.
  const picked = useRef(false);

  const load = useCallback(() => {
    let cancelled = false;
    tendersApi
      .listConversations(tenderId)
      .then((list) => {
        if (cancelled) return;
        setConversations(list);
        if (!picked.current) setSelected(list[0]?.id ?? null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tenderId, toNotice]);

  useEffect(() => load(), [load]);

  const open = (id: string | null) => {
    picked.current = true;
    setSelected(id);
  };

  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <Card
          as="section"
          className="space-y-3 self-start p-4"
          aria-labelledby="conversations-heading"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 id="conversations-heading" className="font-display text-base font-semibold">
              {t("conversations")}
            </h2>
            <Button kind="ghost" onClick={() => open(null)}>
              {t("newConversation")}
            </Button>
          </div>
          {error && <Notice notice={error} />}
          {conversations !== null && conversations.length === 0 && (
            <p className="text-sm text-muted">{t("noConversations")}</p>
          )}
          {conversations !== null && conversations.length > 0 && (
            <ul
              className="space-y-1"
              aria-labelledby="conversations-heading"
              data-testid="conversations"
            >
              {conversations.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    aria-current={c.id === selected ? "true" : undefined}
                    onClick={() => open(c.id)}
                    className="block w-full rounded-[var(--radius-ctl)] px-3 py-2 text-start text-sm hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis aria-[current=true]:bg-page aria-[current=true]:font-medium"
                  >
                    <span dir="auto" className="line-clamp-2">
                      {c.title}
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
        </Card>

        <div className="min-w-0 space-y-4">
          <Card as="section" className="space-y-1 p-5" aria-labelledby="agent-heading">
            <h2 id="agent-heading" className="font-display text-lg font-semibold">
              {t("heading")}
            </h2>
            <p className="max-w-prose text-sm text-muted">{t("intro")}</p>
          </Card>
          <AgentChat
            tenderId={tenderId}
            conversationId={selected}
            canEdit={canEdit}
            decided={decided}
            onCreated={(c) => {
              picked.current = true;
              setConversations((list) => [c, ...(list ?? []).filter((x) => x.id !== c.id)]);
              setSelected(c.id);
            }}
            onChanged={load}
          />
        </div>
      </div>
      <EarlierQuestions tenderId={tenderId} />
    </div>
  );
}
