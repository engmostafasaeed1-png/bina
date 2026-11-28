"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use, useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { ImportHistory } from "@/components/pmo/ImportHistory";
import { ImportUpload } from "@/components/pmo/ImportUpload";
import { LinksPanel } from "@/components/pmo/LinksPanel";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { Skeleton } from "@/components/ui/Skeleton";
import { projectHref } from "@/lib/nav";
import { useOwnerNames } from "@/lib/notices-api";
import { pmoApi, type ImportSummary, type PmoSettings, type ProfileView } from "@/lib/pmo-api";

/**
 * Imports | Links, chosen by `?tab=imports|links` (imports by default). Imports: upload a file
 * (users who may upload) and the project's import history (everyone). Links: the links between
 * what the imports hold.
 */
export default function PmoImportsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  return (
    <Suspense fallback={null}>
      <ImportsAndLinks projectId={projectId} />
    </Suspense>
  );
}

function ImportsAndLinks({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo");
  const tabs = [
    { key: "imports", label: t("tabs.imports") },
    { key: "links", label: t("tabs.links") },
  ] as const;
  const current = pickTab(tabs, useSearchParams()?.get("tab"));
  return (
    <div className="space-y-6">
      <ToolHeader tool="imports" />
      <LinkTabs
        label={t("importsTabs.label")}
        basePath={projectHref(projectId, "imports")}
        tabs={tabs}
        current={current}
      />
      {current === "links" ? (
        <LinksPanel projectId={projectId} />
      ) : (
        <Imports projectId={projectId} />
      )}
    </div>
  );
}

/** Upload a file (users who may upload) and the project's import history (everyone). */
function Imports({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo.history");
  const toNotice = usePmoErrorNotice();
  const { upload } = usePmoAccess();
  const names = useOwnerNames();
  const [imports, setImports] = useState<ImportSummary[] | null>(null);
  const [settings, setSettings] = useState<PmoSettings | null>(null);
  const [profiles, setProfiles] = useState<ProfileView[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const loadImports = useCallback(
    (isCancelled: () => boolean = () => false) =>
      pmoApi
        .listImports(projectId)
        .then((list) => !isCancelled() && setImports(list))
        .catch((err) => !isCancelled() && setError(toNotice(err))),
    [projectId, toNotice],
  );

  useEffect(() => {
    let cancelled = false;
    const isCancelled = () => cancelled;
    void loadImports(isCancelled);
    pmoApi
      .getPmoSettings(projectId)
      .then((s) => !cancelled && setSettings(s))
      .catch(() => {}); // the upload panel then asks for the settings first
    pmoApi
      .listProfiles()
      .then((list) => !cancelled && setProfiles(list))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [projectId, loadImports]);

  return (
    <div className="space-y-6">
      {upload && (
        <ImportUpload
          projectId={projectId}
          settings={settings}
          profiles={profiles}
          onUploaded={() => void loadImports()}
        />
      )}
      <Card className="overflow-hidden">
        <div className="space-y-3 p-4">
          <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
          {error && <Notice notice={error} />}
          {imports === null && !error && (
            <>
              <p role="status" className="sr-only">
                {t("loading")}
              </p>
              <Skeleton lines={4} />
            </>
          )}
        </div>
        {imports && <ImportHistory projectId={projectId} imports={imports} names={names} />}
      </Card>
    </div>
  );
}
