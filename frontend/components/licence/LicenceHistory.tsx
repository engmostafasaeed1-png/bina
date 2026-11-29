"use client";

import { useLocale, useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { licenceDate, formatUploadDay, type LicenceView } from "@/lib/licence-api";

/** Earlier licences, newest first (the backend sends them in that order). */
export function LicenceHistory({ history }: { history: LicenceView[] }) {
  const t = useTranslations("licence.admin.history");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const columns: Column<LicenceView>[] = [
    { key: "licence", header: t("licence"), cell: (h) => <span dir="ltr">{h.licence_id}</span> },
    {
      key: "period",
      header: t("period"),
      cell: (h) => `${licenceDate(h.starts_on, locale)} – ${licenceDate(h.ends_on, locale)}`,
      sortValue: (h) => h.starts_on,
    },
    {
      key: "accepted",
      header: t("accepted"),
      cell: (h) => formatUploadDay(h.accepted_at, locale),
      sortValue: (h) => h.accepted_at,
    },
  ];
  return (
    <Card
      as="section"
      data-testid="licence-history"
      aria-labelledby="licence-history-title"
      className="overflow-hidden"
    >
      <div className="p-6 pb-3">
        <h2 id="licence-history-title" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        {history.length === 0 && <EmptyState compact title={t("empty")} />}
      </div>
      {history.length > 0 && (
        <DataTable
          caption={t("title")}
          columns={columns}
          rows={history}
          rowKey={(h) => h.licence_id}
          sortParam="historySort"
        />
      )}
    </Card>
  );
}
