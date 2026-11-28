"use client";

import { useTranslations } from "next-intl";
import { use, useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import { ImportHistory } from "@/components/pmo/ImportHistory";
import { ImportUpload } from "@/components/pmo/ImportUpload";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { useOwnerNames } from "@/lib/notices-api";
import { pmoApi, type ImportSummary, type PmoSettings, type ProfileView } from "@/lib/pmo-api";

/** Upload a file (users who may upload) and the project's import history (everyone). */
export default function PmoImportsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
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
      <section className="space-y-3">
        <h2 className="font-display text-lg font-medium">{t("title")}</h2>
        {error && <Notice notice={error} />}
        {imports === null && !error && <p className="text-muted">{t("loading")}</p>}
        {imports && <ImportHistory projectId={projectId} imports={imports} names={names} />}
      </section>
    </div>
  );
}
