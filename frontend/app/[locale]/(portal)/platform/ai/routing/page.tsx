"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { CompanyPins } from "@/components/platform/ai/CompanyPins";
import { JobRouting } from "@/components/platform/ai/JobRouting";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { platformApi, type Provider, type Routing } from "@/lib/platform-api";

/**
 * The Routing tab of the AI console: which provider does each job (primary and fallback), and
 * the companies pinned to one provider. The routing and the providers are read together; after
 * a refused or failed save both are read again, so the screen shows what is stored.
 */
export default function PlatformAiRoutingPage() {
  const t = useTranslations("platform.ai.routing");
  const toNotice = useErrorNotice();
  const [routing, setRouting] = useState<Routing | null>(null);
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);

  const load = useCallback(async () => {
    try {
      const [r, p] = await Promise.all([platformApi.getRouting(), platformApi.listProviders()]);
      setRouting(r);
      setProviders(p);
      setLoadError(null);
    } catch (err) {
      setLoadError(toNotice(err));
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

  return (
    <div className="space-y-6">
      {loadError && <Notice notice={loadError} />}
      <JobRouting routing={routing} providers={providers} onSaved={setRouting} reload={load} />
      <CompanyPins routing={routing} providers={providers} onSaved={setRouting} reload={load} />
    </div>
  );
}
