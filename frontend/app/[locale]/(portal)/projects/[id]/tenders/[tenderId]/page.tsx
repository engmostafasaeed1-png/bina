"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use, useCallback, useContext, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { AgentTab } from "@/components/tenders/Agent";
import { isDecided } from "@/components/tenders/ai-parts";
import { FindingsTab } from "@/components/tenders/Findings";
import { LevellingTab } from "@/components/tenders/Levelling";
import { StatusPill, useCanEditTenders, useNumber } from "@/components/tenders/parts";
import { RecommendationTab } from "@/components/tenders/Recommendation";
import { TenderBidsTab } from "@/components/tenders/TenderBidsTab";
import { TenderBoqTab } from "@/components/tenders/TenderBoqTab";
import { TenderDocumentsTab } from "@/components/tenders/TenderDocumentsTab";
import { tenderHref } from "@/components/tenders/TenderList";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { tendersApi, useTenderError, type TenderView } from "@/lib/tenders-api";

const TABS = [
  "documents",
  "boq",
  "bids",
  "levelling",
  "findings",
  "recommendation",
  "agent",
] as const;

/** Old addresses: the assistant tab became the agent tab. */
const TAB_ALIASES: Record<string, (typeof TABS)[number]> = { assistant: "agent" };

/**
 * One tender, its sections chosen by
 * `?tab=documents|boq|bids|levelling|findings|recommendation|agent` (Documents & check by
 * default; the old `?tab=assistant` opens the agent). The tender's title is the page's one `<h1>`.
 */
export default function TenderPage({
  params,
}: {
  params: Promise<{ id: string; tenderId: string }>;
}) {
  const { id, tenderId } = use(params);
  return (
    <Suspense fallback={<SkeletonCards />}>
      <Tender projectId={id} tenderId={tenderId} />
    </Suspense>
  );
}

function Tender({ projectId, tenderId }: { projectId: string; tenderId: string }) {
  const t = useTranslations("tenders");
  const project = useContext(PmoProjectContext)?.project;
  const toNotice = useTenderError();
  const canEdit = useCanEditTenders();
  const number = useNumber();
  const search = useSearchParams();
  const [tender, setTender] = useState<TenderView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [version, setVersion] = useState(0);
  // A reload keeps the tender shown until the new one arrives, so a tab's report stays.
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getTender(tenderId)
      .then((view) => {
        if (cancelled) return;
        setTender(view);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tenderId, version, toNotice]);

  const tabs = TABS.map((key) => ({ key, label: t(`tabs.${key}`) }));
  const wanted = search?.get("tab");
  const current = pickTab(tabs, (wanted && TAB_ALIASES[wanted]) ?? wanted);
  const back = (
    <Link
      href={projectHref(projectId, "tenders")}
      className="text-sm underline-offset-2 hover:underline"
    >
      {t("page.back")}
    </Link>
  );

  if (tender === null) {
    return (
      <div className="space-y-3">
        {back}
        {error ? (
          <Notice notice={error} />
        ) : (
          <>
            <p role="status" className="sr-only">
              {t("page.loading")}
            </p>
            <SkeletonCards />
          </>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {back}
      <PageHeader
        title={tender.title}
        titleDir="auto"
        sub={
          <span className="flex flex-wrap items-center gap-2">
            <StatusPill status={tender.status} />
            {project?.name ? <span dir="auto">{project.name}</span> : null}
            <span>· {t("page.currency", { currency: tender.currency })}</span>
            <span>· {t("page.weight", { weight: number(tender.commercial_weight) })}</span>
          </span>
        }
      />
      {error && <Notice notice={error} />}
      <LinkTabs
        label={t("page.tabsLabel")}
        basePath={tenderHref(projectId, tender.id)}
        tabs={tabs}
        current={current}
      />
      {current === "documents" && (
        <TenderDocumentsTab tender={tender} canEdit={canEdit} onTender={setTender} />
      )}
      {current === "boq" && <TenderBoqTab tender={tender} canEdit={canEdit} onReload={reload} />}
      {current === "bids" && <TenderBidsTab tender={tender} canEdit={canEdit} onReload={reload} />}
      {current === "levelling" && <LevellingTab tender={tender} canEdit={canEdit} />}
      {current === "findings" && <FindingsTab tender={tender} canEdit={canEdit} />}
      {current === "recommendation" && (
        <RecommendationTab tender={tender} canEdit={canEdit} onTender={setTender} />
      )}
      {current === "agent" && (
        <AgentTab tenderId={tender.id} canEdit={canEdit} decided={isDecided(tender.status)} />
      )}
    </div>
  );
}
