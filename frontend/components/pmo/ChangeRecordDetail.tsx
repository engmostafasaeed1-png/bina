"use client";

import { useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { Pill } from "@/components/ui/Pill";
import type { ChangeRecordView } from "@/lib/pmo-api";

import { changeRecordName } from "./ChangeRecordList";
import { DualDate } from "./DualDate";
import { Money } from "./Money";

/**
 * One change record beside the list: what the table's row showed. The header carries its
 * reference and title, category and status; the fields card its type, dates and amounts.
 */
export function ChangeRecordDetail({ record }: { record: ChangeRecordView }) {
  const t = useTranslations("pmo.changes.columns");
  const tc = useTranslations("pmo.bpCategories");
  const fields: [string, React.ReactNode][] = [
    ["bpType", <bdi key="bp">{record.bp_type}</bdi>],
    ["created", <DualDate key="created" value={record.created_on} />],
    ["due", <DualDate key="due" value={record.due_on} />],
    ["amount", <Money key="amount" amount={record.amount} currency={record.currency} />],
    [
      "approved",
      <Money key="approved" amount={record.approved_amount} currency={record.currency} />,
    ],
  ];
  const name = changeRecordName(record);
  return (
    <div className="flex flex-col gap-4" data-testid="change-record-detail">
      <DetailHeader
        title={<span dir="auto">{name}</span>}
        titleText={name}
        pills={
          <>
            <Pill tone="lapis">{tc(record.category)}</Pill>
            <Pill tone="grey">
              <bdi>{record.status_raw}</bdi>
            </Pill>
          </>
        }
      />
      <Card className="p-5">
        <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
          {fields.map(([field, value]) => (
            <div key={field} className="space-y-0.5">
              <dt className="text-muted">{t(field)}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </Card>
    </div>
  );
}
