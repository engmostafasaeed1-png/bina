"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useAiCodes } from "@/components/platform/ai/aiCodes";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import {
  AI_JOBS,
  blockReason,
  platformApi,
  type AiJob,
  type JobChoice,
  type Provider,
  type Routing,
} from "@/lib/platform-api";

/** A job's choice as the selects hold it: "" is no provider. */
type Draft = { primary: string; fallback: string };
type FieldErrors = Partial<Record<AiJob, { primary?: string; fallback?: string }>>;

/** Why a stored choice is no longer allowed, in the words of `routing.notAllowed`. */
export function notAllowedKey(
  provider: Provider | undefined,
  job: AiJob | "pin",
  cited: boolean,
): "off" | "notPassed" | "gone" | "other" {
  if (!provider) return "gone";
  return blockReason(provider, job, cited) ?? "other";
}

/**
 * One select's options: every provider, those that may not do the job listed but disabled with
 * the reason in words (switched off everywhere; not passed only on a cited job).
 */
export function ProviderOptions({
  providers,
  job,
  cited,
  value,
}: {
  providers: Provider[];
  job: AiJob | "pin";
  cited: boolean;
  /** The selected id: kept as an option when it is no longer in the list. */
  value: string;
}) {
  const t = useTranslations("platform.ai.routing");
  return (
    <>
      {value && !providers.some((p) => p.id === value) && (
        <option value={value} disabled>
          {t("unknownProvider")}
        </option>
      )}
      {providers.map((p) => {
        const reason = blockReason(p, job, cited);
        return (
          <option key={p.id} value={p.id} disabled={reason !== null}>
            {reason ? t("option", { name: p.name, reason: t(`reasons.${reason}`) }) : p.name}
          </option>
        );
      })}
    </>
  );
}

/** A stored choice that the server says is no longer allowed: a pill and the reason in words. */
export function NotAllowed({
  label,
  reason,
  fix,
}: {
  /** Which choice it is (Primary, Fallback), when there are several. */
  label?: string;
  reason: string;
  fix: string;
}) {
  const t = useTranslations("platform.ai.routing");
  return (
    <p className={`${NOTICE.warn} flex flex-wrap items-center gap-2`}>
      <Pill tone="amber">{t("notAllowedPill")}</Pill>
      {label && <span className="font-medium">{label}</span>}
      <span>{reason}</span>
      <span>{fix}</span>
    </p>
  );
}

/**
 * The four jobs, each with a primary and an optional fallback provider. Saving sends every job
 * (the API takes all of them) with only the owner's changes applied; a refusal shows its
 * sentence and the routing as stored, read again from the server.
 */
export function JobRouting({
  routing,
  providers,
  onSaved,
  reload,
}: {
  routing: Routing;
  providers: Provider[];
  onSaved: (r: Routing) => void;
  reload: () => Promise<void>;
}) {
  const t = useTranslations("platform.ai");
  const { failure } = useAiCodes();
  const [changes, setChanges] = useState<Partial<Record<AiJob, Draft>>>({});
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [focusResult, setFocusResult] = useState(false);
  const box = useRef<HTMLFormElement>(null);
  const result = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!focusResult) return;
    result.current?.focus();
    setFocusResult(false);
  }, [focusResult]);

  const stored = (job: AiJob): Draft => ({
    primary: routing.jobs[job]?.primary_id ?? "",
    fallback: routing.jobs[job]?.fallback_id ?? "",
  });
  const draft = (job: AiJob): Draft => changes[job] ?? stored(job);

  const change = (job: AiJob, part: keyof Draft, value: string) => {
    setChanges((prev) => ({ ...prev, [job]: { ...draft(job), [part]: value } }));
    setErrors((prev) => ({ ...prev, [job]: { ...prev[job], [part]: undefined } }));
    setSaved(false);
    setError(null);
  };

  const save = async () => {
    setSaved(false);
    setError(null);
    const found: FieldErrors = {};
    for (const job of AI_JOBS) {
      const d = draft(job);
      if (!d.primary) found[job] = { primary: t("routing.primaryRequired") };
      else if (d.fallback && d.fallback === d.primary)
        found[job] = { fallback: t("routing.sameProvider") };
    }
    setErrors(found);
    const first = AI_JOBS.find((job) => found[job]);
    if (first) {
      const part = found[first]?.primary ? "primary" : "fallback";
      box.current?.querySelector<HTMLElement>(`[data-focus="${first}-${part}"]`)?.focus();
      return;
    }
    // Every job, as the API requires; the unchanged ones exactly as stored.
    const jobs = Object.fromEntries(
      AI_JOBS.map((job) => {
        const d = draft(job);
        return [job, { primary_id: d.primary, fallback_id: d.fallback || null }];
      }),
    ) as Record<AiJob, JobChoice>;
    setBusy(true);
    try {
      onSaved(await platformApi.putRouting({ jobs }));
      setChanges({});
      setSaved(true);
    } catch (err) {
      // Nothing was applied: drop the edits and show the routing as it is stored.
      setError(failure(err));
      setChanges({});
      await reload();
    } finally {
      setBusy(false);
      setFocusResult(true);
    }
  };

  const nameOf = (id: string) => providers.find((p) => p.id === id);

  return (
    <Card as="section" aria-labelledby="ai-routing" className="space-y-4 p-4">
      <div>
        <h2 id="ai-routing" className="font-display text-lg font-semibold">
          {t("routing.title")}
        </h2>
        <p className="text-sm text-muted">{t("routing.intro")}</p>
        <p className="text-sm text-muted">{t("routing.citedRule")}</p>
      </div>
      <form
        ref={box}
        aria-labelledby="ai-routing"
        className="space-y-4"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        {AI_JOBS.map((job) => {
          const view = routing.jobs[job];
          const cited = view?.cited ?? false;
          const d = draft(job);
          const s = stored(job);
          const primaryBad = view && !view.primary_ok && s.primary && d.primary === s.primary;
          const fallbackBad =
            view && view.fallback_ok === false && s.fallback && d.fallback === s.fallback;
          return (
            <fieldset
              key={job}
              className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-4"
            >
              <legend className="px-1 font-medium">{t(`jobs.${job}`)}</legend>
              <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
                {cited && <Pill tone="lapis">{t("routing.cited")}</Pill>}
                <span>{t(`routing.descriptions.${job}`)}</span>
              </p>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field
                  as="select"
                  label={t("routing.primary")}
                  data-focus={`${job}-primary`}
                  value={d.primary}
                  error={errors[job]?.primary}
                  onChange={(e) => change(job, "primary", e.target.value)}
                >
                  {!d.primary && (
                    <option value="" disabled>
                      {t("routing.choose")}
                    </option>
                  )}
                  <ProviderOptions
                    providers={providers}
                    job={job}
                    cited={cited}
                    value={d.primary}
                  />
                </Field>
                <Field
                  as="select"
                  label={t("routing.fallback")}
                  data-focus={`${job}-fallback`}
                  value={d.fallback}
                  error={errors[job]?.fallback}
                  onChange={(e) => change(job, "fallback", e.target.value)}
                >
                  <option value="">{t("routing.none")}</option>
                  <ProviderOptions
                    providers={providers}
                    job={job}
                    cited={cited}
                    value={d.fallback}
                  />
                </Field>
              </div>
              {primaryBad && (
                <NotAllowed
                  label={t("routing.primary")}
                  reason={t(`routing.notAllowed.${notAllowedKey(nameOf(s.primary), job, cited)}`)}
                  fix={t("routing.fixJob")}
                />
              )}
              {fallbackBad && (
                <NotAllowed
                  label={t("routing.fallback")}
                  reason={t(`routing.notAllowed.${notAllowedKey(nameOf(s.fallback), job, cited)}`)}
                  fix={t("routing.fixJob")}
                />
              )}
            </fieldset>
          );
        })}
        <p className="flex flex-wrap items-center gap-3">
          <Button kind="brass" type="submit" disabled={busy}>
            {busy ? t("routing.saving") : t("routing.save")}
          </Button>
        </p>
        <div ref={result} tabIndex={-1} className="space-y-2 focus:outline-none">
          {saved && (
            <p role="status" className={NOTICE.ok}>
              {t("routing.saved")}
            </p>
          )}
          {error && (
            <>
              <Notice notice={error} />
              <p className="text-sm text-muted">{t("routing.reloaded")}</p>
            </>
          )}
        </div>
      </form>
    </Card>
  );
}
