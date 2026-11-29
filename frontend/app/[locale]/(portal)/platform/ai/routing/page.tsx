"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { CompanyPins } from "@/components/platform/ai/CompanyPins";
import { JobRouting } from "@/components/platform/ai/JobRouting";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { NOTICE } from "@/components/ui/notice";
import { Skeleton } from "@/components/ui/Skeleton";
import { SummaryStrip } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { platformApi, type Provider, type Routing } from "@/lib/platform-api";
import { summariseRouting } from "@/lib/summaries/routing";

/**
 * The Routing tab of the AI console: which provider does each job (primary and fallback), and
 * the companies pinned to one provider. The routing and the providers are read together; after
 * a refused or failed save both are read again, so the screen shows what is stored. While one
 * save is in flight, both forms wait. With no provider at all, it points to the Providers tab.
 */
export default function PlatformAiRoutingPage() {
  const t = useTranslations("platform.ai.routing");
  const tSummary = useTranslations("summary.routing");
  const tc = useTranslations("charts.titles");
  const toNotice = useErrorNotice();
  const [routing, setRouting] = useState<Routing | null>(null);
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);
  const [saving, setSaving] = useState(false);

  /** Reads the routing and the providers; true when both were read and are now shown. */
  const load = useCallback(async (): Promise<boolean> => {
    try {
      const [r, p] = await Promise.all([platformApi.getRouting(), platformApi.listProviders()]);
      setRouting(r);
      setProviders(p);
      setLoadError(null);
      return true;
    } catch (err) {
      setLoadError(toNotice(err));
      return false;
    }
  }, [toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!routing || !providers) {
    if (loadError) return <Notice notice={loadError} />;
    return (
      <Card className="p-4">
        <p role="status" className="sr-only">
          {t("loading")}
        </p>
        <Skeleton lines={6} />
      </Card>
    );
  }

  if (providers.length === 0) {
    return (
      <p className={NOTICE.info}>
        {t("noProviders")}{" "}
        <Link
          href="/platform/ai"
          className="inline-flex min-h-11 items-center underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {t("noProvidersLink")}
        </Link>
      </p>
    );
  }

  const figures = summariseRouting(routing.jobs, routing.pins);
  const shared = {
    routing,
    providers,
    onSaved: setRouting,
    reload: load,
    locked: saving,
    onBusy: setSaving,
  };
  return (
    <div className="space-y-6">
      {loadError && <Notice notice={loadError} />}
      <SummaryStrip
        label={t("summaryLabel")}
        charts={{ screen: "ai-routing", title: tc("routing"), kind: "bars", additive: false }}
        cards={[
          { key: "jobs", label: tSummary("jobs"), value: figures.routedJobs, tone: "lapis" },
          { key: "pins", label: tSummary("pins"), value: figures.pinnedCompanies, tone: "grey" },
        ]}
      />
      <JobRouting {...shared} />
      <CompanyPins {...shared} />
    </div>
  );
}
