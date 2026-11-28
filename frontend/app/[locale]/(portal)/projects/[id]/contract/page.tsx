"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use } from "react";

import { ProjectDocuments } from "@/components/notices/ProjectDocuments";
import { ProjectLetters } from "@/components/notices/ProjectLetters";
import { ProjectRegisterTab } from "@/components/notices/ProjectRegisterTab";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { isReadable } from "@/lib/entitlements";
import { projectHref } from "@/lib/nav";

/**
 * Contract & letters: Documents (the project's contracts and their documents), Register (the
 * contract's duties) and Letters, chosen by `?tab=documents|register|letters` (Documents by
 * default); `?contract=<id>` chooses the Register tab's contract. The register and the letters
 * keep their own addresses too (`contracts/[id]/register`, `letters/[id]`).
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
  const { data: ent } = useEntitlements();
  // Register and Letters belong to Notices & claims; without it only Documents (Core) shows
  const notices = isReadable(ent, "notices_claims");
  const tabs = [
    { key: "documents", label: t("documents") },
    ...(notices
      ? ([
          { key: "register", label: t("register") },
          { key: "letters", label: t("letters") },
        ] as const)
      : []),
  ] as const;
  const search = useSearchParams();
  const current = pickTab(tabs, search?.get("tab"));
  return (
    <div className="space-y-6">
      <ToolHeader tool="contract" />
      <LinkTabs
        label={t("label")}
        basePath={projectHref(projectId, "contract")}
        tabs={tabs}
        current={current}
      />
      {current === "documents" && <ProjectDocuments id={projectId} />}
      {current === "register" && (
        <ProjectRegisterTab projectId={projectId} initialContract={search?.get("contract")} />
      )}
      {current === "letters" && <ProjectLetters id={projectId} />}
    </div>
  );
}
