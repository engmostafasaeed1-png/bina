"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use } from "react";

import { ProjectDocuments } from "@/components/notices/ProjectDocuments";
import { ProjectLetters } from "@/components/notices/ProjectLetters";
import { ProjectRegisterTab } from "@/components/notices/ProjectRegisterTab";
import { pickTab, QueryTabs } from "@/components/pmo/QueryTabs";
import { projectHref } from "@/lib/nav";

/**
 * Contract & letters: Documents (the project's contracts and their documents), Register (the
 * contract's duties) and Letters, chosen by `?tab=documents|register|letters` (Documents by
 * default). The register and the letters keep their own addresses too (`contracts/[id]/register`,
 * `letters/[id]`).
 */
export default function ContractPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <Suspense fallback={null}>
      <ContractTabs projectId={id} />
    </Suspense>
  );
}

function ContractTabs({ projectId }: { projectId: string }) {
  const t = useTranslations("contract.tabs");
  const tabs = [
    { key: "documents", label: t("documents") },
    { key: "register", label: t("register") },
    { key: "letters", label: t("letters") },
  ] as const;
  const current = pickTab(tabs, useSearchParams()?.get("tab"));
  return (
    <div className="space-y-4">
      <QueryTabs
        label={t("label")}
        basePath={projectHref(projectId, "contract")}
        tabs={tabs}
        current={current}
      />
      {current === "documents" && <ProjectDocuments id={projectId} />}
      {current === "register" && <ProjectRegisterTab projectId={projectId} />}
      {current === "letters" && <ProjectLetters id={projectId} embedded />}
    </div>
  );
}
