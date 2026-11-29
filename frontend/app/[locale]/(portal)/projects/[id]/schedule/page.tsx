"use client";

import { useTranslations } from "next-intl";
import { use, useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { CriticalPath } from "@/components/pmo/CriticalPath";
import { FinishTrend } from "@/components/pmo/FinishTrend";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { ScheduleSummary } from "@/components/pmo/ScheduleSummary";
import { ScheduleUpdates } from "@/components/pmo/ScheduleUpdates";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api";
import {
  pmoApi,
  type CriticalPath as CriticalPathData,
  type ScheduleUpdate,
  type TrendPoint,
} from "@/lib/pmo-api";

/** The project's P6 updates, the finish-date trend and the latest critical path. */
export default function PmoSchedulePage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo.schedule");
  const toNotice = usePmoErrorNotice();
  const { upload } = usePmoAccess();
  const [updates, setUpdates] = useState<ScheduleUpdate[] | null>(null);
  const [trend, setTrend] = useState<TrendPoint[]>([]);
  const [critical, setCritical] = useState<CriticalPathData | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  const load = useCallback(
    (isCancelled: () => boolean = () => false) =>
      Promise.all([
        pmoApi.listScheduleUpdates(projectId),
        pmoApi.getScheduleTrend(projectId),
        pmoApi.getCriticalPath(projectId).catch((err: unknown) => {
          // No update yet: there is no critical path to show, which is not an error.
          if (err instanceof ApiError && err.code === "no_schedule_update") return null;
          throw err;
        }),
      ])
        .then(([u, tr, cp]) => {
          if (isCancelled()) return;
          setUpdates(u);
          setTrend(tr);
          setCritical(cp);
        })
        .catch((err) => !isCancelled() && setError(toNotice(err))),
    [projectId, toNotice],
  );

  useEffect(() => {
    let cancelled = false;
    void load(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [load]);

  const onBaseline = async (update: ScheduleUpdate, isBaseline: boolean) => {
    setSaving(update.id);
    setError(null);
    try {
      await pmoApi.setBaseline(update.id, isBaseline);
      await load();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setSaving(null);
    }
  };

  return (
    <div className="space-y-6">
      <ToolHeader tool="schedule" />
      {updates && updates.length > 0 && <ScheduleSummary updates={updates} critical={critical} />}
      <Card className="overflow-hidden">
        <div className="space-y-3 p-4">
          <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
          {error && <Notice notice={error} />}
          {updates === null && !error && (
            <>
              <p role="status" className="sr-only">
                {t("loading")}
              </p>
              <Skeleton lines={4} />
            </>
          )}
          {updates?.length === 0 && <p className="text-muted">{t("empty")}</p>}
        </div>
        {updates && updates.length > 0 && (
          <ScheduleUpdates
            updates={updates}
            onBaseline={upload ? (u, v) => void onBaseline(u, v) : undefined}
            saving={saving}
          />
        )}
      </Card>
      {updates && updates.length > 0 && (
        <Card className="space-y-3 p-4">
          <h2 className="font-display text-lg font-semibold">{t("trend.title")}</h2>
          <FinishTrend points={trend} hideTitle />
        </Card>
      )}
      {critical && <CriticalPath data={critical} />}
    </div>
  );
}
