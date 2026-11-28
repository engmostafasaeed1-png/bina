"use client";

import { useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import type { SeatsView } from "@/lib/licence-api";

/** Used over allowed, one row per module (or one pooled row); says so in words when over. */
export function SeatUsageTable({ seats }: { seats: SeatsView }) {
  const t = useTranslations("licence.admin");
  const name = (key: string) => (key === "pooled" ? t("pooledRow") : t(`modules.${key}`));
  const columns: Column<SeatsView["usage"][number]>[] = [
    { key: "module", header: t("usage.module"), cell: (u) => name(u.seat_key) },
    {
      key: "used",
      header: t("usage.used"),
      cell: (u) => (
        <>
          <span dir="ltr">
            {u.used} / {u.allowed}
          </span>
          {u.over_by > 0 && (
            <span className="ms-3 font-medium text-on-red">
              ⚠ {t("usage.overLimit", { n: u.over_by })}
            </span>
          )}
        </>
      ),
    },
  ];
  return (
    <Card
      as="section"
      data-testid="seat-usage"
      aria-labelledby="seat-usage-title"
      className="overflow-hidden"
    >
      <div className="space-y-3 p-6 pb-3">
        <h2 id="seat-usage-title" className="font-display text-lg font-semibold">
          {t("usage.title")}
        </h2>
        {seats.usage.length === 0 && <EmptyState compact title={t("usage.empty")} />}
      </div>
      {seats.usage.length > 0 && (
        <DataTable
          caption={t("usage.title")}
          columns={columns}
          rows={seats.usage}
          rowKey={(u) => u.seat_key}
        />
      )}
      {seats.usage.some((u) => u.over_by > 0) && (
        <p className="p-6 pt-3 text-sm text-muted">{t("usage.overHint")}</p>
      )}
    </Card>
  );
}
