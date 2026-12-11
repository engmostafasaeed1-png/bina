"use client";

import { useTranslations } from "next-intl";
import { Suspense } from "react";

import { Card } from "@/components/ui/Card";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import type { DutyView } from "@/lib/notices-api";
import {
  filterDuties,
  REGISTER_FILTERS,
  summariseRegister,
  type DutyStatus,
} from "@/lib/summaries/register";
import { useListFilters } from "@/lib/useListFilters";

import { RegisterTable } from "./RegisterTable";

type Props = {
  duties: DutyView[];
  canDecide: boolean;
  onDecided: (duty: DutyView) => void;
};

/**
 * The register's duties under status cards and a search, both kept in the address
 * (`?status=`, `?q=`). The cards count the duties of this table only (the confirmed duties of
 * earlier versions have their own table below and are not counted). The boundary lets the page
 * render statically without the query.
 */
export function RegisterDuties(props: Props) {
  return (
    <Suspense fallback={<SkeletonCards />}>
      <Duties {...props} />
    </Suspense>
  );
}

const CARDS: readonly { status: DutyStatus; key: "confirmed" | "toReview" | "rejected" }[] = [
  { status: "confirmed", key: "confirmed" },
  { status: "proposed", key: "toReview" },
  { status: "rejected", key: "rejected" },
];

const TONE = { confirmed: "green", proposed: "amber", rejected: "red" } as const;

function Duties({ duties, canDecide, onDecided }: Props) {
  const t = useTranslations("register");
  const tSummary = useTranslations("summary.register");
  const tc = useTranslations("charts.titles");
  const { filters, set, clear, active } = useListFilters(REGISTER_FILTERS);

  const shown = filterDuties(duties, filters);
  // Each card ignores its own filter and follows the search, so its figure is the number of rows
  // the table shows once it is chosen.
  const counts = summariseRegister(filterDuties(duties, filters, "status"));
  const cards: SummaryCard[] = CARDS.map(({ status, key }) => ({
    key,
    label: tSummary(key),
    value: counts[status],
    tone: TONE[status],
    pressed: filters.status === status,
    onToggle: () => set({ status: filters.status === status ? null : status }),
  }));

  return (
    <div className="space-y-3">
      <SummaryStrip
        cards={cards}
        label={t("summaryLabel")}
        charts={{ screen: "register", title: tc("dutiesByStatus") }}
      />
      <FilterBar
        active={active}
        onClear={clear}
        views={{ screen: "register", keys: [...Object.keys(REGISTER_FILTERS), "sort"] }}
      >
        <ListSearch
          label={t("find")}
          value={filters.q ?? ""}
          onChange={(q) => set({ q: q || null })}
        />
      </FilterBar>
      {shown.length > 0 ? (
        <RegisterTable duties={shown} canDecide={canDecide} onDecided={onDecided} />
      ) : (
        <p className="text-muted">{t("noMatches")}</p>
      )}
    </div>
  );
}

/**
 * The confirmed duties of earlier versions, in their own table. The register's search (`?q=`)
 * narrows them too when `searchable` (the search box is shown above); the status cards do not
 * count them, so `?status=` leaves them be.
 */
export function EarlierConfirmedDuties({
  duties,
  searchable,
}: {
  duties: DutyView[];
  searchable: boolean;
}) {
  return (
    <Suspense fallback={<EarlierTable duties={duties} />}>
      {searchable ? <SearchedEarlier duties={duties} /> : <EarlierTable duties={duties} />}
    </Suspense>
  );
}

function SearchedEarlier({ duties }: { duties: DutyView[] }) {
  const { filters } = useListFilters(REGISTER_FILTERS);
  return <EarlierTable duties={filterDuties(duties, { q: filters.q })} />;
}

function EarlierTable({ duties }: { duties: DutyView[] }) {
  const t = useTranslations("register");
  return (
    <Card as="section" aria-labelledby="register-previous" className="space-y-2 p-4">
      <h2 id="register-previous" className="font-display text-lg font-semibold">
        {t("previousTitle")}
      </h2>
      {duties.length > 0 ? (
        <RegisterTable duties={duties} canDecide={false} onDecided={() => {}} previous />
      ) : (
        <p className="text-muted">{t("noMatches")}</p>
      )}
    </Card>
  );
}
