"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { AccuracyResults } from "@/components/platform/ai/AccuracyResults";
import { useAiCodes } from "@/components/platform/ai/aiCodes";
import { useProvidersReport } from "@/components/platform/ai/consoleState";
import { currentMonth, useUsageFormat } from "@/components/platform/ai/usageFormat";
import { ProviderForm } from "@/components/platform/ai/ProviderForm";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import {
  decimalInput,
  platformApi,
  type AiTestResult,
  type Provider,
  type ToolsCheckEstimate,
  type ToolsCheckRun,
} from "@/lib/platform-api";
import {
  filterProviders,
  PROVIDER_FILTERS,
  summariseProviders,
  type ProviderStatus,
} from "@/lib/summaries/providers";
import { useListFilters } from "@/lib/useListFilters";

/** What is said under one row's buttons: a test result, a refusal, or the delete question. */
type RowNote =
  | { kind: "test"; result: AiTestResult }
  | { kind: "error"; notice: ErrorNotice }
  | { kind: "confirmDelete" }
  | { kind: "confirmTools"; estimate: ToolsCheckEstimate }
  | { kind: "tools"; run: ToolsCheckRun };

/** The form being shown: a new provider, or an existing one (`id`). `n` remounts it. */
type Editing = { id: string | null; n: number };

/** Where the focus goes after the next render: Add provider, a row's Edit, or the notice. */
type FocusTarget = { to: "add" } | { to: "edit"; id: string } | { to: "done" };

/**
 * The providers of the installation: a table with Edit, Test and Delete per row, and the form
 * to add or edit one. Keys appear only as the mask the API returns.
 */
export function ProviderList() {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const { codeText, failure } = useAiCodes();
  const [rows, setRows] = useState<Provider[] | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [notes, setNotes] = useState<Record<string, RowNote>>({});
  const [busy, setBusy] = useState<string | null>(null);
  // The last save or delete, said in words (and focused after a delete).
  const [done, setDone] = useState<string | null>(null);
  const [focus, setFocus] = useState<FocusTarget | null>(null);
  // The form asked to open while the open one has unsaved changes (`id` null: a new one).
  const [pending, setPending] = useState<{ id: string | null } | null>(null);
  const dirty = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const onDirty = useCallback((d: boolean) => {
    dirty.current = d;
  }, []);
  const report = useProvidersReport();
  const { filters, set, clear, active } = useListFilters(PROVIDER_FILTERS);
  const tSummary = useTranslations("summary.providers");
  const tc = useTranslations("charts.titles");
  const usageFormat = useUsageFormat();
  // This month's cost, read beside the list; a failed read leaves only that card out.
  const [cost, setCost] = useState<string | null>(null);

  // The console's frame says when no provider is on: keep it in step with this list.
  useEffect(() => {
    if (rows) report(rows);
  }, [rows, report]);

  useEffect(() => {
    if (!focus || !box.current) return;
    const selector =
      focus.to === "edit" ? `[data-focus="edit-${focus.id}"]` : `[data-focus="${focus.to}"]`;
    box.current.querySelector<HTMLElement>(selector)?.focus();
    setFocus(null);
  }, [focus]);

  useEffect(() => {
    let cancelled = false;
    platformApi
      .listProviders()
      .then((list) => !cancelled && setRows(list))
      .catch((err) => !cancelled && setLoadError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  useEffect(() => {
    let cancelled = false;
    platformApi
      .getUsage({ month: currentMonth() }, "day")
      .then((usage) => !cancelled && setCost(usage.totals.usd_estimate))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const note = (id: string, value: RowNote | null) =>
    setNotes((prev) => {
      const next = { ...prev };
      if (value) next[id] = value;
      else delete next[id];
      return next;
    });

  const openForm = (id: string | null) => {
    setPending(null);
    setDone(null);
    dirty.current = false;
    setEditing((prev) => ({ id, n: (prev?.n ?? 0) + 1 }));
  };

  /** Opens the form, but asks first when the open one has unsaved changes. */
  const startEdit = (id: string | null) => {
    if (editing && dirty.current) setPending({ id });
    else openForm(id);
  };

  const closeForm = () => {
    const id = editing?.id ?? null;
    setEditing(null);
    setPending(null);
    dirty.current = false;
    setFocus(id ? { to: "edit", id } : { to: "add" });
  };

  const saved = (p: Provider) => {
    setRows((prev) => {
      const list = prev ?? [];
      return list.some((r) => r.id === p.id)
        ? list.map((r) => (r.id === p.id ? p : r))
        : [...list, p];
    });
    setEditing(null);
    setPending(null);
    dirty.current = false;
    setDone(t("providers.saved", { name: p.name }));
    setFocus({ to: "edit", id: p.id });
  };

  const test = async (p: Provider) => {
    setBusy(p.id);
    note(p.id, null);
    try {
      note(p.id, { kind: "test", result: await platformApi.testProvider({ id: p.id }) });
    } catch (err) {
      note(p.id, { kind: "error", notice: failure(err) });
    } finally {
      setBusy(null);
    }
  };

  /** Reads what a tools check would use and cost, and asks before anything is sent. */
  const askTools = async (p: Provider) => {
    setBusy(p.id);
    note(p.id, null);
    try {
      note(p.id, { kind: "confirmTools", estimate: await platformApi.getToolsCheck(p.id) });
    } catch (err) {
      note(p.id, { kind: "error", notice: failure(err) });
    } finally {
      setBusy(null);
    }
  };

  /** The paid run, after the owner confirmed the estimate. */
  const runTools = async (p: Provider) => {
    setBusy(p.id);
    note(p.id, null);
    try {
      const run = await platformApi.runToolsCheck(p.id);
      setRows((prev) =>
        (prev ?? []).map((r) =>
          r.id === p.id
            ? {
                ...r,
                results: [...r.results.filter((x) => x.job !== run.result.job), run.result].sort(
                  (a, b) => a.job.localeCompare(b.job),
                ),
              }
            : r,
        ),
      );
      note(p.id, { kind: "tools", run });
    } catch (err) {
      note(p.id, { kind: "error", notice: failure(err) });
    } finally {
      setBusy(null);
    }
  };

  const askDelete = (p: Provider) => {
    setDone(null);
    // Routing or a pin refers to it: the API would refuse, so say why straight away.
    note(
      p.id,
      p.in_use
        ? { kind: "error", notice: { text: codeText("provider_in_use"), signInAgain: false } }
        : { kind: "confirmDelete" },
    );
  };

  const remove = async (p: Provider) => {
    setBusy(p.id);
    try {
      await platformApi.deleteProvider(p.id);
      note(p.id, null);
      setRows((prev) => (prev ?? []).filter((r) => r.id !== p.id));
      if (editing?.id === p.id) {
        setEditing(null);
        setPending(null);
        dirty.current = false;
      }
      setDone(t("providers.deleted", { name: p.name }));
      setFocus({ to: "done" });
    } catch (err) {
      note(p.id, { kind: "error", notice: failure(err) });
    } finally {
      setBusy(null);
    }
  };

  const money = new Intl.NumberFormat(`${locale}-u-nu-latn`, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  });

  const columns: Column<Provider>[] = [
    {
      key: "name",
      header: t("providers.cols.name"),
      cell: (p) => (
        <span dir="auto" className="font-medium">
          {p.name}
        </span>
      ),
      sortValue: (p) => p.name,
    },
    {
      key: "kind",
      header: t("providers.cols.kind"),
      cell: (p) => t(`providers.kinds.${p.kind}`),
      sortValue: (p) => t(`providers.kinds.${p.kind}`),
    },
    {
      key: "model",
      header: t("providers.cols.model"),
      cell: (p) => (
        <span dir="ltr" className="font-mono text-xs break-all">
          {p.model}
        </span>
      ),
      sortValue: (p) => p.model,
    },
    {
      key: "key",
      header: t("providers.cols.key"),
      cell: (p) =>
        p.key_masked ? (
          <span dir="ltr" className="font-mono text-xs">
            {p.key_masked}
          </span>
        ) : (
          <span className="text-muted">{t("providers.noKey")}</span>
        ),
    },
    {
      key: "prices",
      header: t("providers.cols.prices"),
      cellClass: "tabular-nums whitespace-nowrap",
      cell: (p) => (
        <>
          <span dir="ltr">
            {t("providers.pricePair", {
              in: money.format(decimalInput(p.price_in_usd)),
              out: money.format(decimalInput(p.price_out_usd)),
            })}
          </span>
          <span className="block text-xs text-muted">{t("providers.perMillion")}</span>
        </>
      ),
      sortValue: (p) => Number(p.price_in_usd) + Number(p.price_out_usd),
    },
    {
      key: "accuracy",
      header: t("providers.cols.accuracy"),
      cell: (p) => <AccuracyResults provider={p} />,
    },
    {
      key: "on",
      header: t("providers.cols.on"),
      cell: (p) =>
        p.enabled ? (
          <Pill tone="green">{t("providers.on")}</Pill>
        ) : (
          <Pill tone="grey">{t("providers.off")}</Pill>
        ),
      sortValue: (p) => (p.enabled ? 0 : 1),
    },
    {
      key: "actions",
      header: <span className="sr-only">{t("providers.cols.actions")}</span>,
      cell: (p) => (
        <RowActions
          provider={p}
          note={notes[p.id]}
          busy={busy === p.id}
          codeText={codeText}
          onEdit={() => startEdit(p.id)}
          onTest={() => void test(p)}
          onAskTools={() => void askTools(p)}
          onRunTools={() => void runTools(p)}
          onDelete={() => askDelete(p)}
          onConfirmDelete={() => void remove(p)}
          onCancel={() => note(p.id, null)}
        />
      ),
    },
  ];

  const shown = filterProviders(rows ?? [], filters);
  // Each card ignores its own filter and follows the search.
  const counts = summariseProviders(filterProviders(rows ?? [], filters, "status"));
  const statusCard = (status: ProviderStatus, key: "enabled" | "failing", tone: "green" | "red") =>
    ({
      key,
      label: tSummary(key),
      value: counts[key],
      tone,
      pressed: filters.status === status,
      onToggle: () => set({ status: filters.status === status ? null : status }),
    }) satisfies SummaryCard;
  const cards: SummaryCard[] = [
    statusCard("enabled", "enabled", "green"),
    statusCard("failing", "failing", "red"),
    ...(cost === null
      ? []
      : [
          {
            key: "cost",
            label: tSummary("cost"),
            value: usageFormat.usd(cost),
            tone: "amber" as const,
            hint: usageFormat.month(currentMonth()),
          },
        ]),
  ];

  const editRow = editing?.id ? ((rows ?? []).find((r) => r.id === editing.id) ?? null) : null;

  return (
    <div ref={box}>
      <Card as="section" aria-labelledby="ai-providers" className="space-y-4 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id="ai-providers" className="font-display text-lg font-semibold">
              {t("providers.title")}
            </h2>
            <p className="text-sm text-muted">{t("providers.intro")}</p>
          </div>
          {rows && !editing && (
            <Button kind="brass" data-focus="add" onClick={() => startEdit(null)}>
              {t("providers.add")}
            </Button>
          )}
        </div>

        {pending && (
          <div className={`${NOTICE.warn} space-y-2`}>
            <p>{t("providers.discardAsk")}</p>
            <p className="flex flex-wrap gap-2">
              <Button kind="dark" onClick={() => openForm(pending.id)}>
                {t("providers.discardYes")}
              </Button>
              <Button kind="ghost" onClick={() => setPending(null)}>
                {t("providers.discardNo")}
              </Button>
            </p>
          </div>
        )}
        {editing && (
          <ProviderForm
            key={editing.n}
            initial={editRow}
            onSaved={saved}
            onClose={closeForm}
            onDirty={onDirty}
          />
        )}
        {done && (
          <p role="status" tabIndex={-1} data-focus="done" className={NOTICE.ok}>
            {done}
          </p>
        )}
        {loadError && <Notice notice={loadError} />}
        {!rows && !loadError && (
          <>
            <p role="status" className="sr-only">
              {t("providers.loading")}
            </p>
            <Skeleton lines={4} />
          </>
        )}
        {rows && rows.length === 0 && (
          <EmptyState compact title={t("providers.empty")} body={t("providers.emptyBody")} />
        )}
        {rows && (
          <>
            <SummaryStrip
              cards={cards}
              label={t("providers.summaryLabel")}
              charts={{
                screen: "ai-providers",
                title: tc("providersByStatus"),
                kind: "bars",
                additive: false,
              }}
            />
            {rows.length > 0 && (
              <FilterBar
                active={active}
                onClear={clear}
                views={{ screen: "aiProviders", keys: [...Object.keys(PROVIDER_FILTERS), "sort"] }}
              >
                <ListSearch
                  label={t("providers.find")}
                  value={filters.q ?? ""}
                  onChange={(q) => set({ q: q || null })}
                />
              </FilterBar>
            )}
          </>
        )}
        {rows && rows.length > 0 && shown.length === 0 && (
          <p className="text-muted">{t("providers.noMatches")}</p>
        )}
        {rows && shown.length > 0 && (
          <DataTable
            caption={t("providers.tableCaption")}
            columns={columns}
            rows={shown}
            rowKey={(p) => p.id}
          />
        )}
      </Card>
    </div>
  );
}

function RowActions({
  provider: p,
  note,
  busy,
  codeText,
  onEdit,
  onTest,
  onAskTools,
  onRunTools,
  onDelete,
  onConfirmDelete,
  onCancel,
}: {
  provider: Provider;
  note: RowNote | undefined;
  busy: boolean;
  codeText: (code: string) => string;
  onEdit: () => void;
  onTest: () => void;
  onAskTools: () => void;
  onRunTools: () => void;
  onDelete: () => void;
  onConfirmDelete: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("platform.ai.providers");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const number = new Intl.NumberFormat(`${locale}-u-nu-latn`);
  const usd = new Intl.NumberFormat(`${locale}-u-nu-latn`, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  });
  return (
    <div className="min-w-56 space-y-2">
      <p className="flex flex-wrap gap-2">
        <Button kind="ghost" className="text-sm" data-focus={`edit-${p.id}`} onClick={onEdit}>
          {t("editNamed", { name: p.name })}
        </Button>
        <Button kind="ghost" className="text-sm" disabled={busy} onClick={onTest}>
          {busy ? t("testing") : t("testNamed", { name: p.name })}
        </Button>
        {p.kind !== "claude" && (
          <Button kind="ghost" className="text-sm" disabled={busy} onClick={onAskTools}>
            {busy ? t("toolsChecking") : t("toolsCheckNamed", { name: p.name })}
          </Button>
        )}
        <Button kind="ghost" className="text-sm" disabled={busy} onClick={onDelete}>
          {t("deleteNamed", { name: p.name })}
        </Button>
      </p>
      {note?.kind === "confirmDelete" && (
        <div className="space-y-2">
          <p className="text-sm">{t("deleteConfirm", { name: p.name })}</p>
          <p className="flex flex-wrap gap-2">
            <Button kind="dark" disabled={busy} onClick={onConfirmDelete}>
              {t("deleteYes")}
            </Button>
            <Button kind="ghost" onClick={onCancel}>
              {t("cancel")}
            </Button>
          </p>
        </div>
      )}
      {note?.kind === "confirmTools" && (
        <div role="group" aria-label={t("toolsCheckNamed", { name: p.name })} className="space-y-2">
          <p className={NOTICE.warn}>
            {t("toolsConfirm", {
              name: p.name,
              cases: note.estimate.cases,
              tokens: number.format(note.estimate.input_tokens + note.estimate.output_tokens),
              cost: usd.format(decimalInput(note.estimate.usd_estimate)),
            })}
          </p>
          <p className="flex flex-wrap gap-2">
            <Button kind="dark" disabled={busy} onClick={onRunTools}>
              {t("toolsYes")}
            </Button>
            <Button kind="ghost" onClick={onCancel}>
              {t("cancel")}
            </Button>
          </p>
        </div>
      )}
      {note?.kind === "tools" && (
        <p role="status" className={note.run.result.passed ? NOTICE.ok : NOTICE.warn}>
          {t(note.run.result.passed ? "toolsPassed" : "toolsFailed", {
            name: p.name,
            passed: note.run.passed_cases,
            cases: note.run.cases,
            cost: usd.format(decimalInput(note.run.usd_estimate)),
          })}
        </p>
      )}
      {note?.kind === "test" && (
        <p role="status" className={note.result.ok ? NOTICE.ok : NOTICE.warn}>
          {note.result.ok
            ? t("testOk")
            : t("testFailed", { reason: codeText(note.result.code ?? "api_error") })}
        </p>
      )}
      {note?.kind === "error" && <Notice notice={note.notice} />}
    </div>
  );
}
