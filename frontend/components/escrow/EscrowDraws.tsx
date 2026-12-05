"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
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
import { Link, useRouter } from "@/i18n/navigation";
import {
  DRAW_STATUSES,
  escrowApi,
  pctText,
  useEscrowError,
  type DrawSummary,
  type EscrowView,
} from "@/lib/escrow-api";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

import { DrawDetail } from "./DrawDetail";
import { DRAW_STATUS_TONE, drawHref, escrowHref, isDecimal } from "./shared";

/** The draws list's filters, kept in the address beside `tab=draws`. */
export const DRAW_FILTERS = {
  q: { kind: "text" },
  status: { kind: "enum", values: DRAW_STATUSES },
} as const satisfies FilterSpec;

/** The draws the filters keep: stage name search and status. */
export function filterDraws(
  draws: readonly DrawSummary[],
  f: Partial<Record<keyof typeof DRAW_FILTERS, string>>,
): DrawSummary[] {
  const q = f.q?.trim().toLocaleLowerCase();
  return draws.filter(
    (d) =>
      (!q || d.stage_name.toLocaleLowerCase().includes(q)) && (!f.status || d.status === f.status),
  );
}

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

/**
 * The Draws tab: the list with its filters in the address, "Prepare draw" for a decider, and one
 * draw (`&draw=<id>`) in place of the list. `&new=<stage id>` (from the overview's "draw ready"
 * warning) opens the new-draw form on that stage.
 */
export function EscrowDraws({ projectId, escrow }: { projectId: string; escrow: EscrowView }) {
  const search = useSearchParams();
  const router = useRouter();
  const drawId = search?.get("draw") ?? null;
  if (drawId) {
    return (
      <DrawDetail
        key={drawId}
        projectId={projectId}
        drawId={drawId}
        escrow={escrow}
        onOpenDraw={(id) => router.push(drawHref(projectId, id))}
        onDeleted={() => router.push(escrowHref(projectId, "draws"))}
      />
    );
  }
  return <DrawList projectId={projectId} escrow={escrow} newStage={search?.get("new") ?? null} />;
}

function DrawList({
  projectId,
  escrow,
  newStage,
}: {
  projectId: string;
  escrow: EscrowView;
  newStage: string | null;
}) {
  const t = useTranslations("escrow.draws");
  const ts = useTranslations("escrow.draws.statuses");
  const tFilters = useTranslations("filters");
  const toNotice = useEscrowError();
  const { decide } = useEscrowAccess();
  const { filters, set, clear, active } = useListFilters(DRAW_FILTERS);
  const [draws, setDraws] = useState<DrawSummary[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [adding, setAdding] = useState(newStage !== null);

  useEffect(() => {
    let cancelled = false;
    escrowApi
      .listDraws(projectId)
      .then((list) => !cancelled && setDraws(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  const shown = useMemo(() => filterDraws(draws ?? [], filters), [draws, filters]);

  const columns: Column<DrawSummary>[] = [
    {
      key: "stage",
      header: t("columns.stage"),
      cell: (d) => (
        <Link href={drawHref(projectId, d.id)} dir="auto" className={link}>
          {d.stage_name}
        </Link>
      ),
      sortValue: (d) => d.stage_name,
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (d) => <Pill tone={DRAW_STATUS_TONE[d.status]}>{ts(d.status)}</Pill>,
      sortValue: (d) => DRAW_STATUSES.indexOf(d.status),
    },
    {
      key: "requested",
      header: t("columns.requested"),
      cell: (d) => <Money amount={d.requested_amount} currency="SAR" />,
      align: "end",
      cellClass: "tabular-nums",
      sortValue: (d) => Number(d.requested_amount),
    },
    {
      key: "suggested",
      header: t("columns.suggested"),
      cell: (d) =>
        d.suggested_amount === null ? "—" : <Money amount={d.suggested_amount} currency="SAR" />,
      align: "end",
      cellClass: "tabular-nums",
      sortValue: (d) => (d.suggested_amount === null ? null : Number(d.suggested_amount)),
    },
    {
      key: "paid",
      header: t("columns.paid"),
      cell: (d) => (d.amount_paid === null ? "—" : <Money amount={d.amount_paid} currency="SAR" />),
      align: "end",
      cellClass: "tabular-nums",
      sortValue: (d) => (d.amount_paid === null ? null : Number(d.amount_paid)),
    },
    {
      key: "created",
      header: t("columns.created"),
      cell: (d) => <DualDate value={d.created_at} timestamp />,
      cellClass: "tabular-nums",
      sortValue: (d) => d.created_at,
    },
    {
      key: "submitted",
      header: t("columns.submitted"),
      cell: (d) => (d.submitted_at ? <DualDate value={d.submitted_at} timestamp /> : "—"),
      cellClass: "tabular-nums",
      sortValue: (d) => d.submitted_at,
    },
  ];

  return (
    <section className="space-y-6">
      {error && <Notice notice={error} />}
      {decide && escrow.account && adding && draws && (
        <NewDraw
          projectId={projectId}
          escrow={escrow}
          draws={draws}
          initialStage={newStage}
          onCancel={() => setAdding(false)}
        />
      )}
      {!error && draws === null && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {draws && (
        <Card className="overflow-hidden">
          <div className="space-y-4 p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
                <p className="mt-1 text-sm text-muted">{t("intro")}</p>
              </div>
              {decide && escrow.account && !adding && (
                <Button kind="brass" onClick={() => setAdding(true)}>
                  {t("new.open")}
                </Button>
              )}
            </div>
            {draws.length === 0 && <EmptyState compact title={t("empty")} />}
            {draws.length > 0 && (
              <>
                <FilterBar
                  active={active}
                  onClear={clear}
                  views={{ screen: "escrowDraws", keys: [...Object.keys(DRAW_FILTERS), "sort"] }}
                >
                  <ListSearch
                    label={t("filters.search")}
                    value={filters.q ?? ""}
                    onChange={(q) => set({ q: q || null })}
                  />
                  <Field
                    as="select"
                    label={t("columns.status")}
                    value={filters.status ?? ""}
                    onChange={(e) => set({ status: e.target.value || null })}
                  >
                    <option value="">{tFilters("any")}</option>
                    {DRAW_STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {ts(s)}
                      </option>
                    ))}
                  </Field>
                </FilterBar>
                {active && (
                  <p role="status" className="text-sm text-muted tabular-nums">
                    {shown.length === 0
                      ? t("filters.noMatch")
                      : t("filters.shown", { shown: shown.length, total: draws.length })}
                  </p>
                )}
              </>
            )}
          </div>
          {shown.length > 0 && (
            <DataTable
              caption={t("tableCaption")}
              columns={columns}
              rows={shown}
              rowKey={(d) => d.id}
            />
          )}
        </Card>
      )}
    </section>
  );
}

/**
 * A new draft draw: a stage with no live draw (the warning's stage first), the collected funds
 * for the suggestion, the amount (empty: the suggestion) and the certificates to attach.
 */
function NewDraw({
  projectId,
  escrow,
  draws,
  initialStage,
  onCancel,
}: {
  projectId: string;
  escrow: EscrowView;
  draws: readonly DrawSummary[];
  initialStage: string | null;
  onCancel: () => void;
}) {
  const t = useTranslations("escrow.draws.new");
  const tCert = useTranslations("escrow.draw.certificates");
  const locale = useLocale();
  const toNotice = useEscrowError();
  const router = useRouter();
  const live = new Set(draws.filter((d) => d.status !== "rejected").map((d) => d.stage_id));
  const free = escrow.stages.filter((s) => !live.has(s.id));
  const [stageId, setStageId] = useState(
    free.find((s) => s.id === initialStage)?.id ?? free[0]?.id ?? "",
  );
  const [requested, setRequested] = useState("");
  const [collected, setCollected] = useState("");
  const [collectedAsOf, setCollectedAsOf] = useState("");
  const [certIds, setCertIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const amountOk = (v: string) => v === "" || isDecimal(v, 4);
  const valid = stageId !== "" && amountOk(requested) && amountOk(collected);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      const draw = await escrowApi.createDraw(projectId, {
        stage_id: stageId,
        requested_amount: requested || null,
        collected_to_date: collected || null,
        collected_as_of: collectedAsOf || null,
        certificate_ids: certIds,
      });
      router.push(drawHref(projectId, draw.id));
    } catch (err) {
      setError(toNotice(err));
      setBusy(false);
    }
  }

  return (
    <Card as="form" onSubmit={(e) => void create(e)} className="space-y-3 p-4">
      <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
      {free.length === 0 ? (
        <p className="text-muted">{t("noFreeStage")}</p>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            as="select"
            label={t("stage")}
            value={stageId}
            onChange={(e) => setStageId(e.target.value)}
          >
            {free.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Field>
          <Field
            label={t("requested")}
            hint={t("requestedHint")}
            inputMode="decimal"
            dir="ltr"
            value={requested}
            onChange={(e) => setRequested(e.target.value.trim())}
            error={amountOk(requested) ? undefined : t("amountInvalid")}
          />
          <Field
            label={t("collected")}
            inputMode="decimal"
            dir="ltr"
            value={collected}
            onChange={(e) => setCollected(e.target.value.trim())}
            error={amountOk(collected) ? undefined : t("amountInvalid")}
          />
          <Field
            label={t("collectedAsOf")}
            type="date"
            value={collectedAsOf}
            onChange={(e) => setCollectedAsOf(e.target.value)}
          />
          {escrow.certificates.length > 0 && (
            <fieldset className="space-y-1 sm:col-span-2">
              <legend className="text-sm text-muted">{t("certificates")}</legend>
              {escrow.certificates.map((c) => (
                <CertificateCheckbox
                  key={c.id}
                  label={tCert("item", {
                    pct: pctText(c.certified_pct, locale) ?? c.certified_pct,
                    scope: c.wbs_code ?? tCert("wholeProject"),
                    by: c.issued_by,
                  })}
                  date={c.issued_on}
                  checked={certIds.includes(c.id)}
                  onChange={(on) =>
                    setCertIds((ids) => (on ? [...ids, c.id] : ids.filter((x) => x !== c.id)))
                  }
                />
              ))}
            </fieldset>
          )}
        </div>
      )}
      {error && <Notice notice={error} />}
      <div className="flex flex-wrap gap-2">
        {free.length > 0 && (
          <Button kind="brass" type="submit" disabled={busy || !valid}>
            {busy ? t("creating") : t("create")}
          </Button>
        )}
        <Link
          href={escrowHref(projectId, "draws")}
          onClick={onCancel}
          className={buttonClass("ghost")}
        >
          {t("cancel")}
        </Link>
      </div>
    </Card>
  );
}

/** A certificate to tick: its figures and its date. */
export function CertificateCheckbox({
  label,
  date,
  checked,
  onChange,
}: {
  label: string;
  date: string;
  checked: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <label className="flex min-h-11 items-center gap-2 text-sm">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="size-4 accent-lapis"
      />
      <span dir="auto">{label}</span>
      <span className="text-muted tabular-nums">
        · <DualDate value={date} />
      </span>
    </label>
  );
}
