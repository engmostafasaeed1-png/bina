"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { OwnerGate } from "@/components/platform/OwnerGate";
import { useAiCodes } from "@/components/platform/ai/aiCodes";
import { ProvidersReport } from "@/components/platform/ai/consoleState";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { LinkTabs } from "@/components/ui/LinkTabs";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link, usePathname } from "@/i18n/navigation";
import {
  looksGrouped,
  platformApi,
  toAsciiNumber,
  type AiMode,
  type AiSettings,
  type AiSettingsChange,
  type Provider,
} from "@/lib/platform-api";

const TABS = [
  { key: "providers", href: "/platform/ai" },
  { key: "routing", href: "/platform/ai/routing" },
  { key: "usage", href: "/platform/ai/usage" },
] as const;
type TabKey = (typeof TABS)[number]["key"];

const USAGE_HREF = "/platform/ai/usage";
// The backend stores the cap as Numeric(10, 2): up to 8 digits before the mark and 2 after.
const CAP = /^\d{1,8}(\.\d{1,2})?$/;

/** The tab of an address under /platform/ai (Providers for the console's own page). */
function tabFor(pathname: string): TabKey {
  const found = TABS.find((tab) => tab.key !== "providers" && pathname.startsWith(tab.href));
  return found?.key ?? "providers";
}

/**
 * The AI console's frame, shared by its three tabs (Providers, Routing, Token use): the one
 * page heading, the master switch with the monthly cap and this month's estimated spend, a
 * notice when the server's AI mode does not use routing and pins, and the link tabs. Only the
 * platform owner sees it; anyone else gets the gate and no API call.
 */
export default function AiLayout({ children }: { children: React.ReactNode }) {
  return (
    <OwnerGate>
      <AiFrame>{children}</AiFrame>
    </OwnerGate>
  );
}

function AiFrame({ children }: { children: React.ReactNode }) {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const pathname = usePathname();
  const [mode, setMode] = useState<AiMode | null>(null);
  // Whether any provider is on: from the switch card's own read, then from the Providers tab.
  const [anyOn, setAnyOn] = useState<boolean | null>(null);
  const report = useCallback((rows: Provider[]) => setAnyOn(rows.some((p) => p.enabled)), []);
  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="space-y-6">
      <PageHeader title={t("title")} sub={t("intro")} guide={{ screen: "platformAi" }} />
      <p className={NOTICE.info}>{t("demoNote")}</p>
      <SwitchCard onMode={setMode} anyOn={anyOn} onProviders={report} />
      {(mode === "claude" || mode === "fake") && (
        <p data-testid="ai-mode-notice" className={NOTICE.warn}>
          {t(`modeNotice.${mode}`)}
        </p>
      )}
      <LinkTabs
        label={t("tabsLabel")}
        basePath="/platform/ai"
        tabs={TABS.map((tab) => ({ ...tab, label: t(`tabs.${tab.key}`) }))}
        current={tabFor(pathname)}
      />
      <ProvidersReport.Provider value={report}>
        <div>{children}</div>
      </ProvidersReport.Provider>
    </section>
  );
}

/**
 * The master switch, the monthly cap and the estimated spend; only what changed is sent. With
 * the switch on and no provider on, it says so: after an upgrade both switches matter.
 */
function SwitchCard({
  onMode,
  anyOn,
  onProviders,
}: {
  onMode: (mode: AiMode) => void;
  anyOn: boolean | null;
  onProviders: (rows: Provider[]) => void;
}) {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const { failure } = useAiCodes();
  const [settings, setSettings] = useState<AiSettings | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [cap, setCap] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [capError, setCapError] = useState<string | null>(null);

  const show = useCallback(
    (s: AiSettings) => {
      setSettings(s);
      setEnabled(s.enabled);
      setCap(String(s.monthly_cap_usd));
      onMode(s.mode);
    },
    [onMode],
  );

  useEffect(() => {
    let cancelled = false;
    platformApi
      .getAi()
      .then((s) => !cancelled && show(s))
      .catch((err) => !cancelled && setLoadError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice, show]);

  // Whether any provider is on. A failed read says nothing rather than something wrong.
  useEffect(() => {
    let cancelled = false;
    platformApi
      .listProviders()
      .then((rows) => !cancelled && onProviders(rows))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [onProviders]);

  const money = (usd: number) =>
    new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency: "USD" }).format(
      usd,
    );

  if (loadError) return <Notice notice={loadError} />;
  if (!settings) {
    return (
      <Card className="p-4">
        <p role="status" className="sr-only">
          {t("loading")}
        </p>
        <Skeleton lines={3} />
      </Card>
    );
  }

  const capValue = toAsciiNumber(cap);

  const change = (): AiSettingsChange => {
    const out: AiSettingsChange = {};
    if (enabled !== settings.enabled) out.enabled = enabled;
    if (Number(capValue) !== settings.monthly_cap_usd) out.monthly_cap_usd = capValue;
    return out;
  };

  const save = async () => {
    setSaved(false);
    setError(null);
    const capProblem = !capValue
      ? t("capRequired")
      : looksGrouped(cap)
        ? t("groupingInvalid")
        : CAP.test(capValue)
          ? null
          : t("capInvalid");
    setCapError(capProblem);
    if (capProblem) return;
    setBusy(true);
    try {
      show(await platformApi.putAi(change()));
      setSaved(true);
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-4">
      <form
        aria-labelledby="ai-switch"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <h2 id="ai-switch" className="font-display text-lg font-semibold">
          {t("switchTitle")}
        </h2>
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
          <dt className="text-muted">{t("status")}</dt>
          <dd>
            <span data-testid="ai-status" className="font-medium">
              {t(`statuses.${settings.status}`)}
            </span>
            <span className="block text-muted">{t(`statusHelp.${settings.status}`)}</span>
            {settings.enabled && anyOn === false && (
              <span data-testid="no-provider-on" className="block font-medium">
                {t("noProviderOn")}
              </span>
            )}
          </dd>
          <dt className="text-muted">{t("spend")}</dt>
          <dd>
            <span className="tabular-nums">
              {t("spendOf", {
                spend: money(settings.month_spend_usd),
                cap: money(settings.monthly_cap_usd),
              })}
            </span>
            <span className="block text-muted">{t("spendNote")}</span>
            <Link
              href={USAGE_HREF}
              className="inline-flex min-h-11 items-center text-lapis underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
            >
              {t("spendLink")}
            </Link>
          </dd>
        </dl>
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-5"
            checked={enabled}
            onChange={(e) => {
              setEnabled(e.target.checked);
              setSaved(false);
            }}
          />
          <span className="font-medium">{t("enabled")}</span>
        </label>
        <Field
          type="text"
          inputMode="decimal"
          autoComplete="off"
          label={t("cap")}
          dir="ltr"
          wrapperClassName="max-w-xs"
          value={cap}
          error={capError ?? undefined}
          onChange={(e) => {
            setCap(e.target.value);
            setCapError(null);
            setSaved(false);
          }}
        />
        <p className="flex flex-wrap items-center gap-3">
          <Button kind="brass" type="submit" disabled={busy}>
            {busy ? t("saving") : t("save")}
          </Button>
          {saved && (
            <span role="status" className="text-sm">
              {t("saved")}
            </span>
          )}
        </p>
        {error && <Notice notice={error} />}
      </form>
    </Card>
  );
}
