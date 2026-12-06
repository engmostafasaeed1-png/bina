"use client";

import { useTranslations } from "next-intl";
import { useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscrowAccess } from "@/components/licence/useAccess";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import {
  escrowApi,
  STATEMENT_STATUSES,
  useEscrowError,
  type DrawSummary,
  type EscrowView,
  type StatementLineView,
} from "@/lib/escrow-api";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

import { ConfirmAction } from "./ConfirmAction";
import { drawHref, escrowHref, importHref } from "./shared";
import { useLedger } from "./useLedger";

/** The statement's filters in the address, beside `tab=statement`. */
export const STATEMENT_FILTERS = {
  q: { kind: "text" },
  status: { kind: "enum", values: STATEMENT_STATUSES },
} as const satisfies FilterSpec;

/** Draws a bank line may be confirmed against (the API refuses any other). */
const PAYABLE: readonly string[] = ["approved", "paid"];

/**
 * The Bank statement tab: the account's statement lines with the draw each one paid. An outgoing
 * line the API matched by amount and date carries a suggestion that a decider confirms; a
 * confirmed match can be cleared, and a decider deletes a wrong line (asked first). The description
 * is the bank's own text, shown to the reader only; a line of money in has none (it would name
 * the payer).
 */
export function EscrowStatement({ projectId, escrow }: { projectId: string; escrow: EscrowView }) {
  const t = useTranslations("escrow.statement");
  const tFilters = useTranslations("filters");
  const tOverview = useTranslations("escrow.overview");
  const toNotice = useEscrowError();
  const { decide, upload } = useEscrowAccess();
  const { filters, set, clear, active } = useListFilters(STATEMENT_FILTERS);
  const { rows, setRows, error, capped } = useLedger((f) => escrowApi.listStatement(projectId, f), {
    q: filters.q,
    status: filters.status,
  });
  const [draws, setDraws] = useState<DrawSummary[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ErrorNotice | null>(null);
  // the draw a decider picked for a line the API had no suggestion for
  const [picked, setPicked] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!escrow.account) return;
    let cancelled = false;
    escrowApi
      .listDraws(projectId)
      .then((list) => !cancelled && setDraws(list))
      .catch(() => {}); // lines then name their draw in general words
    return () => {
      cancelled = true;
    };
  }, [projectId, escrow.account]);

  const stageOf = useMemo(() => new Map(draws.map((d) => [d.id, d.stage_name])), [draws]);

  if (!escrow.account) {
    return (
      <EmptyState
        title={tOverview("noAccount")}
        body={tOverview("noAccountBody")}
        action={
          <Link href={escrowHref(projectId, "setup")} className={buttonClass("brass")}>
            {tOverview("openSetup")}
          </Link>
        }
      />
    );
  }

  async function match(line: StatementLineView, drawId: string | null) {
    setBusy(line.id);
    setActionError(null);
    try {
      const updated = await escrowApi.matchLine(line.id, drawId);
      setRows((list) => (list ?? []).map((l) => (l.id === line.id ? { ...l, ...updated } : l)));
    } catch (err) {
      setActionError(toNotice(err));
    } finally {
      setBusy(null);
    }
  }

  const drawName = (id: string) => stageOf.get(id) ?? t("aDraw");
  const taken = new Set((rows ?? []).map((l) => l.draw_id).filter((d): d is string => !!d));

  const columns: Column<StatementLineView>[] = [
    {
      key: "date",
      header: t("columns.date"),
      cell: (l) => <DualDate value={l.posted_on} />,
      cellClass: "tabular-nums",
    },
    {
      key: "description",
      header: t("columns.description"),
      cell: (l) => <span dir="auto">{l.description || "—"}</span>,
    },
    {
      key: "amount",
      header: t("columns.amount"),
      cell: (l) => <Money amount={l.amount} currency="SAR" />,
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "balance",
      header: t("columns.balance"),
      cell: (l) => (l.balance === null ? "—" : <Money amount={l.balance} currency="SAR" />),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "match",
      header: t("columns.match"),
      cell: (l) => {
        const outgoing = Number(l.amount) < 0;
        if (l.draw_id) {
          return (
            <span className="flex flex-wrap items-center gap-2">
              <Pill tone="green">{t("matched")}</Pill>
              <Link href={drawHref(projectId, l.draw_id)} dir="auto" className="underline">
                {drawName(l.draw_id)}
              </Link>
              {decide && (
                <Button kind="ghost" disabled={busy === l.id} onClick={() => void match(l, null)}>
                  {t("clear")}
                </Button>
              )}
            </span>
          );
        }
        if (!outgoing) return <span className="text-muted">—</span>;
        const target = l.suggested_draw_id ?? picked[l.id] ?? null;
        const options = draws.filter((d) => PAYABLE.includes(d.status) && !taken.has(d.id));
        return (
          <span className="flex flex-wrap items-center gap-2">
            {l.suggested_draw_id ? (
              <span dir="auto">{t("suggested", { draw: drawName(l.suggested_draw_id) })}</span>
            ) : (
              <span className="text-muted">{t("unmatched")}</span>
            )}
            {decide && !l.suggested_draw_id && options.length > 0 && (
              <Field
                as="select"
                label={t("pick")}
                value={picked[l.id] ?? ""}
                onChange={(e) => setPicked((p) => ({ ...p, [l.id]: e.target.value }))}
              >
                <option value="">{t("pickNone")}</option>
                {options.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.stage_name}
                  </option>
                ))}
              </Field>
            )}
            {decide && target && (
              <Button kind="brass" disabled={busy === l.id} onClick={() => void match(l, target)}>
                {t("confirm")}
              </Button>
            )}
          </span>
        );
      },
    },
    ...(decide
      ? [
          {
            key: "remove",
            header: t("columns.remove"),
            cell: (l: StatementLineView) => (
              <ConfirmAction
                small
                id={`line-${l.id}`}
                label={t("remove")}
                question={t("removeConfirm")}
                confirmLabel={t("removeYes")}
                cancelLabel={t("cancel")}
                act={async () => {
                  await escrowApi.deleteStatementLine(l.id);
                  setRows((list) => (list ?? []).filter((x) => x.id !== l.id));
                }}
              />
            ),
          },
        ]
      : []),
  ];

  return (
    <Card as="section" aria-labelledby="escrow-statement" className="overflow-hidden">
      <div className="space-y-4 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="escrow-statement" className="font-display text-lg font-semibold">
              {t("title")}
            </h2>
            <p className="mt-1 text-sm text-muted">{t("intro")}</p>
          </div>
          {upload && (
            <Link href={importHref(projectId, "escrow_statement")} className={buttonClass("ghost")}>
              {t("import")}
            </Link>
          )}
        </div>
        <FilterBar active={active} onClear={clear}>
          <ListSearch
            label={t("search")}
            value={filters.q ?? ""}
            onChange={(q) => set({ q: q || null })}
          />
          <Field
            as="select"
            label={t("columns.match")}
            value={filters.status ?? ""}
            onChange={(e) => set({ status: e.target.value || null })}
          >
            <option value="">{tFilters("any")}</option>
            {STATEMENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`statuses.${s}`)}
              </option>
            ))}
          </Field>
        </FilterBar>
        {(error ?? actionError) && <Notice notice={(error ?? actionError) as ErrorNotice} />}
        {!error && rows === null && (
          <>
            <p role="status" className="sr-only">
              {t("loading")}
            </p>
            <Skeleton lines={3} />
          </>
        )}
        {rows && rows.length === 0 && (
          <EmptyState compact title={active ? t("noMatch") : t("empty")} />
        )}
        {capped && <p className="text-sm text-muted">{t("capped", { n: rows?.length ?? 0 })}</p>}
      </div>
      {rows && rows.length > 0 && (
        <DataTable
          caption={t("caption")}
          columns={columns}
          rows={rows}
          rowKey={(l) => l.id}
          rowTestId="statement-line"
        />
      )}
    </Card>
  );
}
