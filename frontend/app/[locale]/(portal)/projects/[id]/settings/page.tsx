"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { PmoSettingsForm } from "@/components/pmo/PmoSettingsForm";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { useCurrentPmoProject } from "@/components/pmo/usePmoProject";
import { pmoApi, type PmoSettings } from "@/lib/pmo-api";

export default function PmoSettingsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo");
  const toNotice = usePmoErrorNotice();
  const { project, setProject, error: projectError } = useCurrentPmoProject(projectId);
  const [settings, setSettings] = useState<PmoSettings | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .getPmoSettings(projectId)
      .then((s) => !cancelled && setSettings(s))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  const shown = error ?? projectError;
  return (
    <div className="space-y-6">
      <ToolHeader tool="settings" />
      {shown ? (
        <Notice notice={shown} />
      ) : !project || !settings ? (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={5} />
        </Card>
      ) : (
        <PmoSettingsForm
          project={project}
          settings={settings}
          onProjectSaved={setProject}
          onSettingsSaved={setSettings}
        />
      )}
    </div>
  );
}
