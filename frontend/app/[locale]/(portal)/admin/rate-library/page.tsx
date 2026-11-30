"use client";

import { useTranslations } from "next-intl";
import { Suspense } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { RateLibrary } from "@/components/tenders/RateLibrary";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { isReadable } from "@/lib/entitlements";

/**
 * The company's rate library (module `tender_analysis`): every user of the module reads it; an
 * editor (contracts manager or admin) also uploads market price lists and deletes entries.
 * Without the module the page says so. The boundary lets it render without the query.
 */
export default function RateLibraryPage() {
  const t = useTranslations("tenders.library");
  const { data: ent, error } = useEntitlements();
  if (!ent && !error) return null; // nothing to decide on before the first answer
  return (
    <section className="space-y-4">
      <PageHeader title={t("title")} sub={t("intro")} />
      {isReadable(ent, "tender_analysis") ? (
        <Suspense fallback={<SkeletonCards />}>
          <RateLibrary />
        </Suspense>
      ) : (
        <EmptyState title={t("lockedTitle")} body={t("lockedBody")} />
      )}
    </section>
  );
}
