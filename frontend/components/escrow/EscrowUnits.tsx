"use client";

import { useTranslations } from "next-intl";

import { useEscrowAccess } from "@/components/licence/useAccess";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { buttonClass } from "@/components/ui/Button";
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
  PAYMENT_KINDS,
  UNIT_STATUSES,
  type EscrowView,
  type PaymentView,
  type UnitView,
} from "@/lib/escrow-api";
import type { Tone } from "@/lib/status";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

import { ConfirmAction } from "./ConfirmAction";
import { escrowHref, importHref } from "./shared";
import { useLedger } from "./useLedger";

/** The units list's filters in the address, beside `tab=units`. */
export const UNIT_FILTERS = {
  q: { kind: "text" },
  status: { kind: "enum", values: UNIT_STATUSES },
} as const satisfies FilterSpec;

/** The payments list's filters; `kind` is the payment kind the API calls its `status`. */
export const PAYMENT_FILTERS = {
  pq: { kind: "text" },
  kind: { kind: "enum", values: PAYMENT_KINDS },
} as const satisfies FilterSpec;

const UNIT_TONE: Record<string, Tone> = {
  available: "grey",
  reserved: "amber",
  sold: "green",
  cancelled: "red",
};

const KIND_TONE: Record<string, Tone> = {
  reservation: "amber",
  instalment: "green",
  refund: "red",
};

/**
 * The Units and payments tab: the sales list and the buyers' payments loaded from the
 * developer's files, each with its search and status filters in the address, and a link to the
 * import for those who may upload. A decider deletes a wrong payment (asked first). No buyer data
 * is shown: a buyer is only an opaque code (`buyer_ref`) the developer chose.
 */
export function EscrowUnits({ projectId, escrow }: { projectId: string; escrow: EscrowView }) {
  if (!escrow.account) return <NoAccount projectId={projectId} />;
  return (
    <div className="space-y-6">
      <UnitsSection projectId={projectId} />
      <PaymentsSection projectId={projectId} />
    </div>
  );
}

function NoAccount({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow.overview");
  return (
    <EmptyState
      title={t("noAccount")}
      body={t("noAccountBody")}
      action={
        <Link href={escrowHref(projectId, "setup")} className={buttonClass("brass")}>
          {t("openSetup")}
        </Link>
      }
    />
  );
}

function ImportLink({
  projectId,
  profile,
  label,
}: {
  projectId: string;
  profile: string;
  label: string;
}) {
  const { upload } = useEscrowAccess();
  if (!upload) return null;
  return (
    <Link href={importHref(projectId, profile)} className={buttonClass("ghost")}>
      {label}
    </Link>
  );
}

function UnitsSection({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow.units");
  const tFilters = useTranslations("filters");
  const { filters, set, clear, active } = useListFilters(UNIT_FILTERS);
  const { rows, error, capped } = useLedger((f) => escrowApi.listUnits(projectId, f), {
    q: filters.q,
    status: filters.status,
  });

  const columns: Column<UnitView>[] = [
    {
      key: "unit",
      header: t("columns.unit"),
      cell: (u) => (
        <span dir="ltr" className="font-medium">
          {u.unit_ref}
        </span>
      ),
    },
    {
      key: "wbs",
      header: t("columns.wbs"),
      cell: (u) => (u.wbs_code ? <span dir="ltr">{u.wbs_code}</span> : "—"),
    },
    {
      key: "type",
      header: t("columns.type"),
      cell: (u) => (u.unit_type ? <bdi>{u.unit_type}</bdi> : "—"),
    },
    {
      key: "area",
      header: t("columns.area"),
      cell: (u) =>
        u.area_sqm === null
          ? "—"
          : Number(u.area_sqm).toLocaleString("en-US", { maximumFractionDigits: 2 }),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "price",
      header: t("columns.price"),
      cell: (u) => <Money amount={u.price} currency="SAR" />,
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (u) => (
        <Pill tone={UNIT_TONE[u.status] ?? "grey"}>
          {(UNIT_STATUSES as readonly string[]).includes(u.status)
            ? t(`statuses.${u.status as (typeof UNIT_STATUSES)[number]}`)
            : u.status}
        </Pill>
      ),
    },
    {
      key: "sold",
      header: t("columns.saleDate"),
      cell: (u) => (u.sale_date ? <DualDate value={u.sale_date} /> : "—"),
      cellClass: "tabular-nums",
    },
    {
      key: "buyer",
      header: t("columns.buyerRef"),
      cell: (u) => (u.buyer_ref ? <span dir="ltr">{u.buyer_ref}</span> : "—"),
    },
  ];

  return (
    <Card as="section" aria-labelledby="escrow-units" className="overflow-hidden">
      <div className="space-y-4 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="escrow-units" className="font-display text-lg font-semibold">
              {t("unitsTitle")}
            </h2>
            <p className="mt-1 text-sm text-muted">{t("intro")}</p>
          </div>
          <ImportLink projectId={projectId} profile="escrow_units" label={t("importUnits")} />
        </div>
        <FilterBar active={active} onClear={clear}>
          <ListSearch
            label={t("search")}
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
            {UNIT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`statuses.${s}`)}
              </option>
            ))}
          </Field>
        </FilterBar>
        {error && <Notice notice={error} />}
        {!error && rows === null && <Loading text={t("loading")} />}
        {rows && rows.length === 0 && (
          <EmptyState compact title={active ? t("noMatch") : t("emptyUnits")} />
        )}
        {capped && <p className="text-sm text-muted">{t("capped", { n: rows?.length ?? 0 })}</p>}
      </div>
      {rows && rows.length > 0 && (
        <DataTable caption={t("unitsCaption")} columns={columns} rows={rows} rowKey={(u) => u.id} />
      )}
    </Card>
  );
}

function PaymentsSection({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow.units");
  const tFilters = useTranslations("filters");
  const { filters, set, clear, active } = useListFilters(PAYMENT_FILTERS);
  const { decide } = useEscrowAccess();
  const { rows, setRows, error, capped } = useLedger((f) => escrowApi.listPayments(projectId, f), {
    q: filters.pq,
    status: filters.kind,
  });

  const columns: Column<PaymentView>[] = [
    {
      key: "unit",
      header: t("columns.unit"),
      cell: (p) => (
        <span dir="ltr" className="font-medium">
          {p.unit_ref}
        </span>
      ),
    },
    {
      key: "paidOn",
      header: t("columns.paidOn"),
      cell: (p) => <DualDate value={p.paid_on} />,
      cellClass: "tabular-nums",
    },
    {
      key: "kind",
      header: t("columns.kind"),
      cell: (p) => (
        <Pill tone={KIND_TONE[p.kind] ?? "grey"}>
          {(PAYMENT_KINDS as readonly string[]).includes(p.kind)
            ? t(`kinds.${p.kind as (typeof PAYMENT_KINDS)[number]}`)
            : p.kind}
        </Pill>
      ),
    },
    {
      key: "amount",
      header: t("columns.amount"),
      cell: (p) => <Money amount={p.amount} currency="SAR" />,
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "reference",
      header: t("columns.reference"),
      cell: (p) => (p.reference ? <span dir="ltr">{p.reference}</span> : "—"),
    },
    ...(decide
      ? [
          {
            key: "remove",
            header: t("columns.remove"),
            cell: (p: PaymentView) => (
              <ConfirmAction
                small
                id={`payment-${p.id}`}
                label={t("remove")}
                question={t("removeConfirm")}
                confirmLabel={t("removeYes")}
                cancelLabel={t("cancel")}
                act={async () => {
                  await escrowApi.deletePayment(p.id);
                  setRows((list) => (list ?? []).filter((x) => x.id !== p.id));
                }}
              />
            ),
          },
        ]
      : []),
  ];

  return (
    <Card as="section" aria-labelledby="escrow-payments" className="overflow-hidden">
      <div className="space-y-4 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="escrow-payments" className="font-display text-lg font-semibold">
              {t("paymentsTitle")}
            </h2>
            <p className="mt-1 text-sm text-muted">{t("paymentsIntro")}</p>
          </div>
          <ImportLink projectId={projectId} profile="escrow_payments" label={t("importPayments")} />
        </div>
        <FilterBar active={active} onClear={clear}>
          <ListSearch
            label={t("paymentSearch")}
            value={filters.pq ?? ""}
            onChange={(q) => set({ pq: q || null })}
          />
          <Field
            as="select"
            label={t("columns.kind")}
            value={filters.kind ?? ""}
            onChange={(e) => set({ kind: e.target.value || null })}
          >
            <option value="">{tFilters("any")}</option>
            {PAYMENT_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`kinds.${k}`)}
              </option>
            ))}
          </Field>
        </FilterBar>
        {error && <Notice notice={error} />}
        {!error && rows === null && <Loading text={t("loading")} />}
        {rows && rows.length === 0 && (
          <EmptyState compact title={active ? t("noMatch") : t("emptyPayments")} />
        )}
        {capped && <p className="text-sm text-muted">{t("capped", { n: rows?.length ?? 0 })}</p>}
      </div>
      {rows && rows.length > 0 && (
        <DataTable
          caption={t("paymentsCaption")}
          columns={columns}
          rows={rows}
          rowKey={(p) => p.id}
        />
      )}
    </Card>
  );
}

function Loading({ text }: { text: string }) {
  return (
    <>
      <p role="status" className="sr-only">
        {text}
      </p>
      <Skeleton lines={3} />
    </>
  );
}
