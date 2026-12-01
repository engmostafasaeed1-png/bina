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
import { Link } from "@/i18n/navigation";
import {
  AI_JOBS,
  blockReason,
  platformApi,
  type AiJob,
  type JobChoice,
  type Provider,
  type Routing,
  toolsPassed,
} from "@/lib/platform-api";

/** A job's choice as the selects hold it: "" is no provider. */
type Draft = { primary: string; fallback: string };
type Part = keyof Draft;
const PARTS: readonly Part[] = ["primary", "fallback"];
type FieldErrors = Partial<Record<AiJob, Partial<Record<Part, string>>>>;
/** One select the owner changed: the value chosen, and the stored value it was chosen over. */
type Edit = { value: string; base: string };
type Edits = Partial<Record<AiJob, Partial<Record<Part, Edit>>>>;

/** A job's stored choice in a routing view, as the selects hold it. */
function storedOf(r: Routing, job: AiJob): Draft {
  return { primary: r.jobs[job]?.primary_id ?? "", fallback: r.jobs[job]?.fallback_id ?? "" };
}

/** Why a stored choice is no longer allowed, in the words of `routing.notAllowed`. */
export function notAllowedKey(
  provider: Provider | undefined,
  job: AiJob | "pin",
  cited: boolean,
): "off" | "notPassed" | "toolsRequired" | "gone" | "other" {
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
 * Every job, each with a primary and an optional fallback provider. The owner's edits are
 * kept per select. Saving reads the routing again first and puts only the edited selects onto
 * it, since the API takes every job: a choice changed elsewhere meanwhile is kept, and an edit
 * of a select that was changed elsewhere stops the save. A stored choice the API would refuse
 * is marked on its select before anything is sent. A refusal shows its sentence and the
 * routing as stored, read again from the server.
 */
export function JobRouting({
  routing,
  providers,
  onSaved,
  reload,
  locked,
  onBusy,
}: {
  routing: Routing;
  providers: Provider[];
  onSaved: (r: Routing) => void;
  /** Reads the stored routing again; true when it did (the screen now shows it). */
  reload: () => Promise<boolean>;
  /** Another save on the page is in flight. */
  locked: boolean;
  onBusy: (busy: boolean) => void;
}) {
  const t = useTranslations("platform.ai");
  const { failure } = useAiCodes();
  const [edits, setEdits] = useState<Edits>({});
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  // The routing was read again after a refusal: only then does the screen show it as stored.
  const [reloaded, setReloaded] = useState(false);
  const [changedElsewhere, setChangedElsewhere] = useState(false);
  const [focusResult, setFocusResult] = useState(false);
  const box = useRef<HTMLFormElement>(null);
  const result = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!focusResult) return;
    result.current?.focus();
    setFocusResult(false);
  }, [focusResult]);

  const stored = (job: AiJob): Draft => storedOf(routing, job);
  const draft = (job: AiJob): Draft => {
    const s = stored(job);
    const e = edits[job];
    return { primary: e?.primary?.value ?? s.primary, fallback: e?.fallback?.value ?? s.fallback };
  };

  const change = (job: AiJob, part: Part, value: string) => {
    setEdits((prev) => {
      const base = prev[job]?.[part]?.base ?? stored(job)[part];
      const forJob = { ...prev[job] };
      if (value === base) delete forJob[part];
      else forJob[part] = { value, base };
      return { ...prev, [job]: forJob };
    });
    setErrors((prev) => ({ ...prev, [job]: { ...prev[job], [part]: undefined } }));
    setSaved(false);
    setError(null);
    setReloaded(false);
    setChangedElsewhere(false);
  };

  /** Marks the errors and focuses the first marked select; true when there is one. */
  const mark = (found: FieldErrors): boolean => {
    setErrors(found);
    const first = AI_JOBS.find((job) => found[job]?.primary || found[job]?.fallback);
    if (!first) return false;
    const part = found[first]?.primary ? "primary" : "fallback";
    box.current?.querySelector<HTMLElement>(`[data-focus="${first}-${part}"]`)?.focus();
    return true;
  };

  /** A missing primary, or a fallback equal to its primary. */
  const shapeError = (d: Draft): FieldErrors[AiJob] => {
    if (!d.primary) return { primary: t("routing.primaryRequired") };
    if (d.fallback && d.fallback === d.primary) return { fallback: t("routing.sameProvider") };
    return undefined;
  };

  /** A stored choice the owner did not edit that the API would refuse (it checks every job). */
  const refused = (fresh: Routing, job: AiJob, part: Part, value: string): boolean => {
    if (!value || edits[job]?.[part]) return false;
    const view = fresh.jobs[job];
    const ok = part === "primary" ? view?.primary_ok : view?.fallback_ok !== false;
    const p = providers.find((x) => x.id === value);
    return !ok || !p || blockReason(p, job, view?.cited ?? false) !== null;
  };

  const save = async () => {
    setSaved(false);
    setError(null);
    setReloaded(false);
    setChangedElsewhere(false);
    const local: FieldErrors = {};
    for (const job of AI_JOBS) {
      const e = shapeError(draft(job));
      if (e) local[job] = e;
    }
    if (mark(local)) return;
    let focusAfter = true;
    setBusy(true);
    onBusy(true);
    try {
      let fresh: Routing;
      try {
        fresh = await platformApi.getRouting();
      } catch (err) {
        setError(failure(err));
        return;
      }
      // An edited select changed elsewhere since it was edited: stop and show what is stored.
      const conflict = AI_JOBS.some((job) =>
        PARTS.some((part) => {
          const e = edits[job]?.[part];
          return e !== undefined && storedOf(fresh, job)[part] !== e.base;
        }),
      );
      if (conflict) {
        setEdits({});
        setErrors({});
        await reload();
        setChangedElsewhere(true);
        return;
      }
      onSaved(fresh);
      const merged = {} as Record<AiJob, Draft>;
      for (const job of AI_JOBS) {
        const f = storedOf(fresh, job);
        const e = edits[job];
        merged[job] = {
          primary: e?.primary?.value ?? f.primary,
          fallback: e?.fallback?.value ?? f.fallback,
        };
      }
      const found: FieldErrors = {};
      for (const job of AI_JOBS) {
        const d = merged[job];
        const bad = PARTS.find((part) => refused(fresh, job, part, d[part]));
        const e = bad
          ? { [bad]: t("routing.chooseOtherFirst", { job: t(`jobs.${job}`) }) }
          : shapeError(d);
        if (e) found[job] = e;
      }
      if (mark(found)) {
        focusAfter = false;
        return;
      }
      // Every job, as the API requires: the fresh stored values with the owner's edits on top.
      const jobs = {} as Record<AiJob, JobChoice>;
      for (const job of AI_JOBS) {
        jobs[job] = { primary_id: merged[job].primary, fallback_id: merged[job].fallback || null };
      }
      onSaved(await platformApi.putRouting({ jobs }));
      setEdits({});
      setSaved(true);
    } catch (err) {
      // Nothing was applied: drop the edits and show the routing as it is stored.
      setError(failure(err));
      setEdits({});
      setReloaded(await reload());
    } finally {
      setBusy(false);
      onBusy(false);
      if (focusAfter) setFocusResult(true);
    }
  };

  const nameOf = (id: string) => providers.find((p) => p.id === id);
  /** A chosen provider that is not Claude and holds no current tools check (on a tools job). */
  const lacksTools = (id: string): Provider | undefined => {
    const p = nameOf(id);
    return p && p.kind !== "claude" && !toolsPassed(p) ? p : undefined;
  };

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
          const needsTools = view?.tools ?? false;
          // The "not allowed" line above already says it for a stored choice the API refuses.
          const toolsLacking = needsTools
            ? [
                ...(d.primary && !primaryBad ? [lacksTools(d.primary)] : []),
                ...(d.fallback && !fallbackBad ? [lacksTools(d.fallback)] : []),
              ].filter((p): p is Provider => p !== undefined)
            : [];
          return (
            <fieldset
              key={job}
              className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-4"
            >
              <legend className="px-1 font-medium">{t(`jobs.${job}`)}</legend>
              <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
                {cited && <Pill tone="lapis">{t("routing.cited")}</Pill>}
                {needsTools && <Pill tone="lapis">{t("routing.toolsJob")}</Pill>}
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
              {needsTools && <p className="text-sm text-muted">{t("routing.toolsRule")}</p>}
              {toolsLacking.map((p) => (
                <p key={p.id} role="alert" className={NOTICE.warn}>
                  {t("routing.toolsWarning", { name: p.name })}{" "}
                  <Link
                    href="/platform/ai"
                    className="inline-flex min-h-11 items-center underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
                  >
                    {t("routing.toolsLink")}
                  </Link>
                </p>
              ))}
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
          <Button kind="brass" type="submit" disabled={busy || locked}>
            {busy ? t("routing.saving") : t("routing.save")}
          </Button>
        </p>
        <div ref={result} tabIndex={-1} className="space-y-2 focus:outline-none">
          {saved && (
            <p role="status" className={NOTICE.ok}>
              {t("routing.saved")}
            </p>
          )}
          {changedElsewhere && (
            <p role="alert" className={NOTICE.warn}>
              {t("routing.changedElsewhere")}
            </p>
          )}
          {error && (
            <>
              <Notice notice={error} />
              {reloaded && <p className="text-sm text-muted">{t("routing.reloaded")}</p>}
            </>
          )}
        </div>
      </form>
    </Card>
  );
}
