"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { OwnerGate } from "@/components/platform/OwnerGate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api";
import {
  AI_CODES,
  platformApi,
  REMOVE_KEY,
  type AiSettings,
  type AiSettingsChange,
  type AiTestResult,
} from "@/lib/platform-api";

const KNOWN: readonly string[] = AI_CODES;

/** AI settings of the platform: model, key (write-only), on/off, the monthly cap and a test. */
export default function PlatformAiPage() {
  return (
    <OwnerGate>
      <AiSettingsScreen />
    </OwnerGate>
  );
}

function AiSettingsScreen() {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const [settings, setSettings] = useState<AiSettings | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);

  const codeText = useCallback(
    (code: string) => (KNOWN.includes(code) ? t(`codes.${code}`) : t("unknownCode", { code })),
    [t],
  );
  /** A refused save: the AI codes in words, anything else as any other API error. */
  const failure = useCallback(
    (err: unknown): ErrorNotice =>
      err instanceof ApiError && err.code && KNOWN.includes(err.code)
        ? { text: codeText(err.code), signInAgain: false }
        : toNotice(err),
    [codeText, toNotice],
  );

  useEffect(() => {
    let cancelled = false;
    platformApi
      .getAi()
      .then((s) => !cancelled && setSettings(s))
      .catch((err) => !cancelled && setLoadError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const money = (usd: number) =>
    new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency: "USD" }).format(
      usd,
    );

  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="max-w-3xl space-y-6">
      <PageHeader title={t("title")} sub={t("intro")} />
      <p className={NOTICE.info}>{t("demoNote")}</p>
      {loadError && <Notice notice={loadError} />}
      {!settings && !loadError && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {settings && (
        <>
          <Card className="p-4">
            <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
              <dt className="text-muted">{t("status")}</dt>
              <dd>
                <span data-testid="ai-status" className="font-medium">
                  {t(`statuses.${settings.status}`)}
                </span>
                <span className="block text-muted">{t(`statusHelp.${settings.status}`)}</span>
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
              </dd>
              <dt className="text-muted">{t("key")}</dt>
              <dd dir="ltr" className="text-start">
                {settings.key_masked ? t("keySaved", { masked: settings.key_masked }) : t("noKey")}
              </dd>
            </dl>
          </Card>
          <KeyPanel settings={settings} onSaved={setSettings} failure={failure} />
          <SettingsForm settings={settings} onSaved={setSettings} failure={failure} />
          <ConnectionTest codeText={codeText} failure={failure} />
        </>
      )}
    </section>
  );
}

type PanelProps = {
  settings: AiSettings;
  onSaved: (s: AiSettings) => void;
  failure: (err: unknown) => ErrorNotice;
};

/** The key is write-only: replace it (a password field, cleared after saving) or remove it. */
function KeyPanel({ settings, onSaved, failure }: PanelProps) {
  const t = useTranslations("platform.ai");
  const [mode, setMode] = useState<"idle" | "replace" | "remove">("idle");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const send = async (change: AiSettingsChange) => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await platformApi.putAi(change));
      setKey("");
      setMode("idle");
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card as="section" aria-labelledby="ai-key" className="space-y-3 p-4">
      <h2 id="ai-key" className="font-display text-lg font-semibold">
        {t("key")}
      </h2>
      {mode === "idle" && (
        <p className="flex flex-wrap gap-2">
          <Button kind="ghost" onClick={() => setMode("replace")}>
            {settings.key_set ? t("replaceKey") : t("addKey")}
          </Button>
          {settings.key_set && (
            <Button kind="ghost" onClick={() => setMode("remove")}>
              {t("removeKey")}
            </Button>
          )}
        </p>
      )}
      {mode === "replace" && (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (key.trim()) void send({ api_key: key.trim() });
          }}
        >
          <Field
            type="password"
            label={t("newKey")}
            hint={t("newKeyHint")}
            dir="ltr"
            autoComplete="off"
            spellCheck={false}
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
          <p className="flex flex-wrap gap-2">
            <Button kind="brass" type="submit" disabled={busy || !key.trim()}>
              {t("saveKey")}
            </Button>
            <Button
              kind="ghost"
              onClick={() => {
                setKey("");
                setMode("idle");
              }}
            >
              {t("cancel")}
            </Button>
          </p>
        </form>
      )}
      {mode === "remove" && (
        <div className="space-y-2">
          <p className="text-sm">{t("removeConfirm")}</p>
          <p className="flex flex-wrap gap-2">
            <Button kind="dark" disabled={busy} onClick={() => void send({ api_key: REMOVE_KEY })}>
              {t("removeKeyConfirm")}
            </Button>
            <Button kind="ghost" onClick={() => setMode("idle")}>
              {t("cancel")}
            </Button>
          </p>
        </div>
      )}
      {error && <Notice notice={error} />}
    </Card>
  );
}

/** Model, on/off and the monthly cap; only what changed is sent. */
function SettingsForm({ settings, onSaved, failure }: PanelProps) {
  const t = useTranslations("platform.ai");
  const [model, setModel] = useState(settings.model);
  const [enabled, setEnabled] = useState(settings.enabled);
  const [cap, setCap] = useState(String(settings.monthly_cap_usd));
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const change = (): AiSettingsChange => {
    const out: AiSettingsChange = {};
    if (model !== settings.model) out.model = model;
    if (enabled !== settings.enabled) out.enabled = enabled;
    if (cap.trim() !== "" && Number(cap) !== settings.monthly_cap_usd) {
      out.monthly_cap_usd = cap.trim();
    }
    return out;
  };

  const save = async () => {
    setBusy(true);
    setSaved(false);
    setError(null);
    try {
      const next = await platformApi.putAi(change());
      onSaved(next);
      setModel(next.model);
      setEnabled(next.enabled);
      setCap(String(next.monthly_cap_usd));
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
        aria-labelledby="ai-settings"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <h2 id="ai-settings" className="font-display text-lg font-semibold">
          {t("provider")}
        </h2>
        <Field
          as="select"
          label={t("model")}
          dir="ltr"
          value={model}
          onChange={(e) => {
            setModel(e.target.value);
            setSaved(false);
          }}
        >
          {settings.models.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </Field>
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
          type="number"
          label={t("cap")}
          min={0}
          step="0.01"
          dir="ltr"
          value={cap}
          onChange={(e) => {
            setCap(e.target.value);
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

/** One tiny call with the saved key and model; says the provider's answer in words. */
function ConnectionTest({
  codeText,
  failure,
}: {
  codeText: (code: string) => string;
  failure: (err: unknown) => ErrorNotice;
}) {
  const t = useTranslations("platform.ai");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AiTestResult | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const run = async () => {
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      setResult(await platformApi.testAi());
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="space-y-2 p-4">
      <Button kind="ghost" disabled={busy} onClick={() => void run()}>
        {t("test")}
      </Button>
      {busy && <p className="text-sm text-muted">{t("testing")}</p>}
      {result && (
        <p role="status" className={result.ok ? NOTICE.ok : NOTICE.warn}>
          {result.ok
            ? t("testOk")
            : t("testFailed", { reason: codeText(result.code ?? "api_error") })}
        </p>
      )}
      {error && <Notice notice={error} />}
    </Card>
  );
}
