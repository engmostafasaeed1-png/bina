"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use } from "react";

import { EscalationIndices } from "@/components/escalation/EscalationIndices";
import { EscalationResults } from "@/components/escalation/EscalationResults";
import { EscalationSetup } from "@/components/escalation/EscalationSetup";
import { useEscalation } from "@/components/escalation/useEscalation";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { Skeleton, SkeletonCards } from "@/components/ui/Skeleton";
import { isReadable } from "@/lib/entitlements";
import { projectHref } from "@/lib/nav";

/**
 * The project's price escalation (module `price_escalation`): Results, Setup and Indices, chosen
 * by `?tab=results|setup|indices` (Results by default). It works on a project of any contract
 * role; without the module the page says so and asks the API nothing. The boundary lets the page
 * render statically without the query.
 */
export default function EscalationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <div className="space-y-6">
      <ToolHeader tool="escalation" />
      <Suspense fallback={<SkeletonCards />}>
        <EscalationTool projectId={id} />
      </Suspense>
    </div>
  );
}

function EscalationTool({ projectId }: { projectId: string }) {
  const t = useTranslations("escalation");
  const { data: ent } = useEntitlements();
  if (!ent) return <SkeletonCards />;
  if (!isReadable(ent, "price_escalation")) {
    return <EmptyState title={t("notLicensedTitle")} body={t("notLicensed")} />;
  }
  return <EscalationTabs projectId={projectId} />;
}

function EscalationTabs({ projectId }: { projectId: string }) {
  const t = useTranslations("escalation");
  const tabs = [
    { key: "results", label: t("tabs.results") },
    { key: "setup", label: t("tabs.setup") },
    { key: "indices", label: t("tabs.indices") },
  ] as const;
  const search = useSearchParams();
  const current = pickTab(tabs, search?.get("tab"));
  const { escalation, error, setEscalation } = useEscalation(projectId, current);

  return (
    <section className="space-y-6">
      <SeatNotice module="price_escalation" />
      <LinkTabs
        label={t("tabs.label")}
        basePath={projectHref(projectId, "escalation")}
        tabs={tabs}
        current={current}
      />
      {error && <Notice notice={error} />}
      {!error && !escalation && current !== "indices" && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {escalation && current === "results" && (
        <EscalationResults
          projectId={projectId}
          escalation={escalation}
          onChanged={setEscalation}
        />
      )}
      {escalation && current === "setup" && (
        <EscalationSetup projectId={projectId} escalation={escalation} onSaved={setEscalation} />
      )}
      {current === "indices" && <EscalationIndices />}
    </section>
  );
}
