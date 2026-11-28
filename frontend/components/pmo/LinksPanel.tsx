"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import { LinkBulkBar } from "@/components/pmo/LinkBulkBar";
import { LinkList } from "@/components/pmo/LinkList";
import { ManualLinkForm } from "@/components/pmo/ManualLinkForm";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice, Pager } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  LINK_KINDS,
  LINK_STATUSES,
  PAGE_SIZE,
  POLL_LIMIT_MS,
  POLL_MS,
  pmoApi,
  type LinkKind,
  type LinkPage,
  type LinkStatus,
} from "@/lib/pmo-api";

/**
 * The project's links by status (Proposed, Confirmed, Rejected) and kind. People who may write
 * confirm or reject selected links, make a link by hand, and ask for proposals again; while a
 * proposal job runs the screen asks for news every few seconds.
 */
export function LinksPanel({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo.links");
  const codes = useTranslations("pmo.codes");
  const tf = useTranslations("pmo.filters");
  const toNotice = usePmoErrorNotice();
  const { upload: canWrite } = usePmoAccess();
  const [status, setStatus] = useState<LinkStatus>("proposed");
  const [kind, setKind] = useState<LinkKind | "">("");
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [page, setPage] = useState<LinkPage | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  // from the click until the next page shows the job (or the request fails)
  const [sending, setSending] = useState(false);
  const [pollStopped, setPollStopped] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const pollSince = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listLinks(projectId, { status, kind }, offset)
      .then((p) => {
        if (cancelled) return;
        setPage(p);
        setSending(false);
        setError(null);
        setSelected((now) => new Set(p.items.filter((l) => now.has(l.id)).map((l) => l.id)));
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, status, kind, offset, reload, toNotice]);

  // While a proposal job is queued or running, ask again every POLL_MS, for POLL_LIMIT_MS.
  const proposing = page?.proposing ?? false;
  useEffect(() => {
    if (!proposing) {
      pollSince.current = null;
      setPollStopped(false);
      return;
    }
    const now = Date.now();
    pollSince.current ??= now;
    if (now - pollSince.current >= POLL_LIMIT_MS) {
      setPollStopped(true);
      return;
    }
    const timer = setTimeout(() => setReload((r) => r + 1), POLL_MS);
    return () => clearTimeout(timer);
  }, [proposing, reload]);

  const show = (s: LinkStatus, k: LinkKind | "") => {
    setStatus(s);
    setKind(k);
    setOffset(0);
    setSelected(new Set());
    setResult(null);
  };

  const decide = (call: Promise<string>) => {
    setBusy(true);
    setResult(null);
    setError(null);
    call
      .then((said) => {
        setResult(said);
        setSelected(new Set());
        setReload((r) => r + 1);
      })
      .catch((err) => setError(toNotice(err)))
      .finally(() => setBusy(false));
  };
  const ids = () => (page?.items ?? []).filter((l) => selected.has(l.id)).map((l) => l.id);
  const ignored = (n: number) => (n > 0 ? ` ${t("bulk.ignored", { count: n })}` : "");

  const propose = () => {
    setSending(true);
    setError(null);
    pmoApi
      .proposeLinks(projectId)
      .then(() => setReload((r) => r + 1))
      .catch((err) => {
        setSending(false);
        setError(toNotice(err));
      });
  };

  const selectable = canWrite;
  const items = page?.items ?? [];
  return (
    <div className="space-y-6">
      <Card className="overflow-hidden">
        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
            {canWrite && page && (
              <Button kind="brass" disabled={sending || proposing} onClick={propose}>
                {sending || proposing ? t("proposing") : t("propose")}
              </Button>
            )}
          </div>
          <p className="text-sm text-muted">{t("intro")}</p>
          {pollStopped && (
            <p data-testid="poll-stopped" className="text-sm text-muted">
              {t("pollStopped")}
            </p>
          )}
          {page?.ai_unavailable && (
            <p data-testid="ai-unavailable" className={NOTICE.info}>
              {page.ai_error ? codes(page.ai_error) : t("aiUnavailable")}
            </p>
          )}
          {page?.ai_warning && (
            <p data-testid="ai-warning" className={NOTICE.info}>
              {codes(page.ai_warning)}
              {page.ai_pairs_not_sent !== null &&
                ` ${t("pairsNotSent", { count: page.ai_pairs_not_sent })}`}
            </p>
          )}
          <div className="flex flex-wrap items-end justify-between gap-3">
            <Segmented
              label={t("tabs.label")}
              value={status}
              options={LINK_STATUSES.map((s) => ({ value: s, label: t(`tabs.${s}`) }))}
              onChange={(s) => show(s, kind)}
            />
            <Field
              as="select"
              label={t("kindFilter")}
              value={kind}
              onChange={(e) => show(status, e.target.value as LinkKind | "")}
            >
              <option value="">{tf("any")}</option>
              {LINK_KINDS.map((k) => (
                <option key={k} value={k}>
                  {t(`kinds.${k}`)}
                </option>
              ))}
            </Field>
          </div>
          {error && <Notice notice={error} />}
          {result && (
            <p data-testid="bulk-result" role="status" className="text-sm">
              {result}
            </p>
          )}
          {selectable && selected.size > 0 && (
            <LinkBulkBar
              count={selected.size}
              canConfirm={status === "proposed"}
              relink={status === "rejected"}
              busy={busy}
              onConfirm={() =>
                decide(
                  pmoApi.confirmLinks(projectId, ids()).then(
                    (r) =>
                      t(status === "rejected" ? "bulk.relinked" : "bulk.confirmed", {
                        count: r.confirmed,
                      }) + ignored(r.ignored),
                  ),
                )
              }
              onReject={(reason) =>
                decide(
                  pmoApi
                    .rejectLinks(projectId, ids(), reason)
                    .then((r) => t("bulk.rejected", { count: r.rejected }) + ignored(r.ignored)),
                )
              }
            />
          )}
          {page === null && !error && (
            <>
              <p role="status" className="sr-only">
                {t("loading")}
              </p>
              <Skeleton lines={4} />
            </>
          )}
        </div>
        {page && (
          <>
            <LinkList
              links={items}
              selectable={selectable}
              selected={selected}
              onToggle={(id) =>
                setSelected((now) => {
                  const next = new Set(now);
                  if (!next.delete(id)) next.add(id);
                  return next;
                })
              }
              onToggleAll={() =>
                setSelected((now) =>
                  items.every((l) => now.has(l.id)) ? new Set() : new Set(items.map((l) => l.id)),
                )
              }
            />
            <div className="p-4 pt-0">
              <Pager
                total={page.total}
                offset={offset}
                pageSize={PAGE_SIZE}
                onChange={(o) => {
                  setOffset(o);
                  setSelected(new Set());
                }}
              />
            </div>
          </>
        )}
      </Card>
      {canWrite && (
        <ManualLinkForm projectId={projectId} onCreated={() => setReload((r) => r + 1)} />
      )}
    </div>
  );
}
