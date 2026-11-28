"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { PmoSettingsForm } from "@/components/pmo/PmoSettingsForm";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { useCurrentPmoProject } from "@/components/pmo/usePmoProject";
import { pmoApi, type PmoSettings } from "@/lib/pmo-api";

export default function PmoSettingsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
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
  if (shown) return <Notice notice={shown} />;
  if (!project || !settings) return <p className="text-muted">{t("loading")}</p>;
  return (
    <PmoSettingsForm
      project={project}
      settings={settings}
      onProjectSaved={setProject}
      onSettingsSaved={setSettings}
    />
  );
}
