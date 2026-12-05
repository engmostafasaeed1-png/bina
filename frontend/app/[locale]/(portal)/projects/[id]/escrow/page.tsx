"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use, useContext } from "react";

import { EscrowDraws } from "@/components/escrow/EscrowDraws";
import { EscrowOverview } from "@/components/escrow/EscrowOverview";
import { EscrowSetup } from "@/components/escrow/EscrowSetup";
import { EscrowStatement } from "@/components/escrow/EscrowStatement";
import { EscrowUnits } from "@/components/escrow/EscrowUnits";
import { useEscrow } from "@/components/escrow/useEscrow";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { Skeleton, SkeletonCards } from "@/components/ui/Skeleton";
import { isReadable } from "@/lib/entitlements";
import { projectHref } from "@/lib/nav";

/**
 * The project's off-plan escrow (module `offplan_escrow`, Saudi Wafi): Overview, Draws, Units and
 * payments, Bank statement and Setup, chosen by `?tab=overview|draws|units|statement|setup`
 * (Overview by default). It works only on a project that is
 * the company's own as employer (the developer); elsewhere, and without the module, the page says
 * so and asks the API nothing. The boundary lets the page render statically without the query.
 */
export default function EscrowPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <div className="space-y-6">
      <ToolHeader tool="escrow" />
      <Suspense fallback={<SkeletonCards />}>
        <EscrowTool projectId={id} />
      </Suspense>
    </div>
  );
}

function EscrowTool({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow");
  const { data: ent } = useEntitlements();
  const project = useContext(PmoProjectContext)?.project;
  if (!ent || !project) return <SkeletonCards />;
  const readable = isReadable(ent, "offplan_escrow");
  if (!readable || project.contract_role !== "employer") {
    return (
      <EmptyState
        title={t("notForProject")}
        body={readable ? t("notForProjectBody") : t("notLicensed")}
      />
    );
  }
  return <EscrowTabs projectId={projectId} />;
}

function EscrowTabs({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow");
  const tabs = [
    { key: "overview", label: t("tabs.overview") },
    { key: "draws", label: t("tabs.draws") },
    { key: "units", label: t("tabs.units") },
    { key: "statement", label: t("tabs.statement") },
    { key: "setup", label: t("tabs.setup") },
  ] as const;
  const search = useSearchParams();
  const current = pickTab(tabs, search?.get("tab"));
  const { escrow, error, notAvailable, setEscrow } = useEscrow(projectId, current);

  if (notAvailable) {
    return <EmptyState title={t("notForProject")} body={t("notForProjectBody")} />;
  }
  return (
    <section className="space-y-6">
      <SeatNotice module="offplan_escrow" />
      <LinkTabs
        label={t("tabs.label")}
        basePath={projectHref(projectId, "escrow")}
        tabs={tabs}
        current={current}
      />
      {error && <Notice notice={error} />}
      {!error && !escrow && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {escrow && current === "overview" && <EscrowOverview projectId={projectId} escrow={escrow} />}
      {escrow && current === "draws" && <EscrowDraws projectId={projectId} escrow={escrow} />}
      {escrow && current === "units" && <EscrowUnits projectId={projectId} escrow={escrow} />}
      {escrow && current === "statement" && (
        <EscrowStatement projectId={projectId} escrow={escrow} />
      )}
      {escrow && current === "setup" && (
        <EscrowSetup projectId={projectId} escrow={escrow} onSaved={setEscrow} />
      )}
    </section>
  );
}
