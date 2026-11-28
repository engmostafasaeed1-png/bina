"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { apiCode, useAiCodes } from "@/components/platform/ai/aiCodes";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  AI_JOBS,
  looksGrouped,
  plainDecimal,
  platformApi,
  PROVIDER_KINDS,
  PROVIDER_PRESETS,
  REMOVE_KEY,
  sameDecimal,
  toAsciiNumber,
  type AiTestResult,
  type Provider,
  type ProviderChange,
  type ProviderIn,
  type ProviderKind,
  type ProviderTest,
  type Routing,
} from "@/lib/platform-api";

type FieldName =
  "name" | "address" | "model" | "key" | "priceIn" | "priceOut" | "context" | "confirm";
type Errors = Partial<Record<FieldName, string>>;

// The backend stores prices as Numeric(12, 6): up to 6 digits before the mark and 6 after.
const PRICE = /^\d{1,6}(\.\d{1,6})?$/;
const WHOLE = /^\d+$/;
// The backend's bounds on context_tokens.
const MIN_CONTEXT = 1000;
const MAX_CONTEXT = 100_000_000;

/** `errors` without these fields. */
function clear(errors: Errors, ...fields: FieldName[]): Errors {
  const out = { ...errors };
  for (const field of fields) delete out[field];
  return out;
}

/** The form's fields as typed, from a saved provider or empty. The key is never among them. */
function fieldsOf(p: Provider | null) {
  return {
    name: p?.name ?? "",
    kind: (p?.kind ?? "claude") as ProviderKind,
    baseUrl: p?.base_url ?? "",
    model: p?.model ?? "",
    priceIn: p ? plainDecimal(p.price_in_usd) : "",
    priceOut: p ? plainDecimal(p.price_out_usd) : "",
    context: p ? String(p.context_tokens) : "",
    confirmed: p ? p.confirmed_at !== null : false,
    enabled: p?.enabled ?? false,
  };
}
type Fields = ReturnType<typeof fieldsOf>;

function sameFields(a: Fields, b: Fields): boolean {
  return (Object.keys(a) as (keyof Fields)[]).every((k) => a[k] === b[k]);
}

/** What stops when this provider is switched off: its routing roles and pinned companies. */
type Stop =
  | { kind: "primary" | "fallback"; job: (typeof AI_JOBS)[number] }
  | { kind: "pin"; company: string | null };

function stopsOf(routing: Routing, id: string): Stop[] {
  const out: Stop[] = [];
  for (const job of AI_JOBS) {
    const choice = routing.jobs[job];
    if (!choice) continue;
    if (choice.primary_id === id) out.push({ kind: "primary", job });
    if (choice.fallback_id === id) out.push({ kind: "fallback", job });
  }
  for (const pin of routing.pins) {
    if (pin.provider_id === id) out.push({ kind: "pin", company: pin.tenant_name });
  }
  return out;
}

/**
 * Add or edit one provider. The key field is a password field that starts empty and never
 * shows a saved key (only the mask the API returns); the typed key is sent once and cleared
 * from state as soon as the save succeeds, and "Remove key" sends the API's remove signal.
 * "On" can be ticked only once the customer-document confirmation is. The heading takes the
 * focus when the form opens; `onDirty` says whether anything typed is unsaved.
 */
export function ProviderForm({
  initial,
  onSaved,
  onClose,
  onDirty,
}: {
  initial: Provider | null;
  onSaved: (p: Provider) => void;
  onClose: () => void;
  onDirty?: (dirty: boolean) => void;
}) {
  const t = useTranslations("platform.ai");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const { codeText, failure } = useAiCodes();
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);

  const base = initial;
  const [f, setF] = useState(() => fieldsOf(initial));
  const [preset, setPreset] = useState("");
  const [key, setKey] = useState("");
  const [removeKey, setRemoveKey] = useState(false);
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<ErrorNotice | null>(null);
  const [askForce, setAskForce] = useState(false);
  const [stops, setStops] = useState<Stop[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<AiTestResult | null>(null);
  const [testNeedsSave, setTestNeedsSave] = useState(false);

  useEffect(() => {
    heading.current?.focus();
  }, []);

  const dirty = !sameFields(f, fieldsOf(base)) || key !== "" || removeKey;
  useEffect(() => {
    onDirty?.(dirty);
  }, [dirty, onDirty]);

  const open = f.kind === "openai_compatible";

  const touch = (field?: FieldName) => {
    setTestResult(null);
    setTestNeedsSave(false);
    setAskForce(false);
    if (field) setErrors((prev) => clear(prev, field));
  };
  const set = <K extends keyof Fields>(name: K, value: Fields[K], field?: FieldName) => {
    setF((prev) => ({ ...prev, [name]: value }));
    touch(field);
  };

  // Prices and the context size as the API takes them: Latin digits, "." as the decimal mark.
  const priceIn = toAsciiNumber(f.priceIn);
  const priceOut = toAsciiNumber(f.priceOut);
  const context = toAsciiNumber(f.context);

  // A saved key was given for the saved address: a new address needs a new key (or the key
  // removed) and the confirmation ticked, in the same save. The API strips a trailing slash.
  const movedAddress =
    base !== null && open && f.baseUrl.trim().replace(/\/+$/, "") !== (base.base_url ?? "");
  const keyFollowsAddress = movedAddress && base?.key_set === true;

  /** Errors that need no API call: required fields, prices and the context size. */
  const check = (forTest: boolean): Errors => {
    const out: Errors = {};
    if (!f.model.trim()) out.model = t("form.required");
    if (open && !f.baseUrl.trim()) out.address = t("form.required");
    if (forTest) return out;
    if (!f.name.trim()) out.name = t("form.required");
    for (const [field, value, typed] of [
      ["priceIn", priceIn, f.priceIn],
      ["priceOut", priceOut, f.priceOut],
    ] as const) {
      if (!value) out[field] = t("form.required");
      else if (looksGrouped(typed)) out[field] = t("groupingInvalid");
      else if (!PRICE.test(value)) out[field] = t("form.priceInvalid");
    }
    if (keyFollowsAddress) {
      if (!key.trim() && !removeKey) out.key = t("form.keyRequiredForNewAddress");
      if (!f.confirmed) out.confirm = t("form.confirmRequiredForNewAddress");
    }
    if (!context) out.context = t("form.required");
    else if (
      !WHOLE.test(context) ||
      Number(context) < MIN_CONTEXT ||
      Number(context) > MAX_CONTEXT
    ) {
      out.context = t("form.contextInvalid");
    }
    return out;
  };

  /** A refusal said beside its field when it belongs to one, else under the form. */
  const refused = (err: unknown) => {
    const code = apiCode(err);
    const field: FieldName | undefined =
      code === "invalid_provider_address"
        ? "address"
        : code === "invalid_api_key" || code === "key_required_for_new_address"
          ? "key"
          : code === "provider_name_taken"
            ? "name"
            : undefined;
    if (field && code) setErrors((prev) => ({ ...prev, [field]: codeText(code) }));
    else setNotice(failure(err));
  };

  const typedKey = removeKey ? "" : key.trim();

  const createBody = (): ProviderIn => ({
    name: f.name.trim(),
    kind: f.kind,
    ...(open ? { base_url: f.baseUrl.trim() } : {}),
    model: f.model.trim(),
    ...(typedKey ? { api_key: typedKey } : {}),
    price_in_usd: priceIn,
    price_out_usd: priceOut,
    context_tokens: Number(context),
    confirmed: f.confirmed,
    enabled: f.enabled,
  });

  /** Only what differs from the saved provider. */
  const changeOf = (p: Provider): ProviderChange => {
    const out: ProviderChange = {};
    if (f.name.trim() !== p.name) out.name = f.name.trim();
    if (open && f.baseUrl.trim() !== (p.base_url ?? "")) out.base_url = f.baseUrl.trim();
    if (f.model.trim() !== p.model) out.model = f.model.trim();
    if (removeKey) out.api_key = REMOVE_KEY;
    else if (typedKey) out.api_key = typedKey;
    if (!sameDecimal(priceIn, p.price_in_usd)) out.price_in_usd = priceIn;
    if (!sameDecimal(priceOut, p.price_out_usd)) out.price_out_usd = priceOut;
    if (Number(context) !== p.context_tokens) out.context_tokens = Number(context);
    if (f.confirmed !== (p.confirmed_at !== null)) out.confirmed = f.confirmed;
    // The new address is confirmed again in the same change.
    if (out.base_url !== undefined && f.confirmed) out.confirmed = true;
    if (f.enabled !== p.enabled) out.enabled = f.enabled;
    return out;
  };

  /** Loads what stops if this provider goes off; without it the warning still stands. */
  const loadStops = async (id: string) => {
    setStops(null);
    try {
      setStops(stopsOf(await platformApi.getRouting(), id));
    } catch {
      setStops(null);
    }
  };

  const save = async (force = false) => {
    const found = check(false);
    setErrors(found);
    setNotice(null);
    setAskForce(false);
    if (Object.keys(found).length > 0) return;
    let change: ProviderChange | null = null;
    if (base) {
      change = changeOf(base);
      if (force) change.force = true;
      if (Object.keys(change).length === 0) {
        onSaved(base);
        return;
      }
    }
    setBusy(true);
    try {
      const next = base
        ? await platformApi.updateProvider(base.id, change!)
        : await platformApi.createProvider(createBody());
      // The typed key has done its job: it leaves the component's state now.
      setKey("");
      setRemoveKey(false);
      onSaved(next);
    } catch (err) {
      if (apiCode(err) === "provider_in_use" && base && change?.enabled === false && !force) {
        setAskForce(true);
        void loadStops(base.id);
      } else {
        refused(err);
      }
    } finally {
      setBusy(false);
    }
  };

  const changedTarget =
    base !== null &&
    (f.model.trim() !== base.model || (open && f.baseUrl.trim() !== (base.base_url ?? "")));

  /** A saved provider as saved (`id`), else a draft with what is typed (the key used once). */
  const testBody = (): ProviderTest => {
    if (base && !typedKey && !removeKey && !changedTarget) return { id: base.id };
    return {
      kind: f.kind,
      ...(open ? { base_url: f.baseUrl.trim() } : {}),
      model: f.model.trim(),
      ...(typedKey ? { api_key: typedKey } : {}),
    };
  };

  const test = async () => {
    const found = check(true);
    setErrors(found);
    setNotice(null);
    setTestResult(null);
    setTestNeedsSave(false);
    if (Object.keys(found).length > 0) return;
    // A changed model or address cannot be tested with the saved key (it is never sent to an
    // address typed here), and a test without it would only say "no key".
    if (base?.key_set && changedTarget && !typedKey && !removeKey) {
      setTestNeedsSave(true);
      return;
    }
    setTesting(true);
    try {
      setTestResult(await platformApi.testProvider(testBody()));
    } catch (err) {
      refused(err);
    } finally {
      setTesting(false);
    }
  };

  const stopText = (s: Stop) =>
    s.kind === "pin"
      ? t("form.stopsPin", { company: s.company ?? t("form.removedCompany") })
      : t(s.kind === "primary" ? "form.stopsPrimary" : "form.stopsFallback", {
          job: t(`jobs.${s.job}`),
        });

  const title = base ? t("form.editTitle", { name: base.name }) : t("form.addTitle");
  const keyHint = base?.key_set
    ? t("form.keySaved", { masked: base.key_masked ?? "" })
    : f.kind === "claude"
      ? t("form.keyHintClaude")
      : t("form.keyHint");

  return (
    <Card className="p-4">
      <form
        aria-labelledby={headingId}
        noValidate
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <h3
          id={headingId}
          ref={heading}
          tabIndex={-1}
          className="font-display text-lg font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {title}
        </h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label={t("form.name")}
            hint={t("form.nameHint")}
            dir="auto"
            required
            maxLength={100}
            value={f.name}
            error={errors.name}
            onChange={(e) => set("name", e.target.value, "name")}
          />
          <Field
            as="select"
            label={t("form.kind")}
            hint={base ? t("form.kindLocked") : undefined}
            disabled={base !== null}
            value={f.kind}
            onChange={(e) => {
              const kind = e.target.value as ProviderKind;
              setF((prev) => ({ ...prev, kind, baseUrl: kind === "claude" ? "" : prev.baseUrl }));
              setPreset("");
              setErrors((prev) => clear(prev, "address", "key"));
              touch();
            }}
          >
            {PROVIDER_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`providers.kinds.${k}`)}
              </option>
            ))}
          </Field>
          {open && (
            <>
              <Field
                as="select"
                label={t("form.preset")}
                value={preset}
                onChange={(e) => {
                  const chosen = PROVIDER_PRESETS.find((p) => p.key === e.target.value);
                  setPreset(e.target.value);
                  if (chosen) set("baseUrl", chosen.base_url, "address");
                }}
              >
                <option value="">{t("form.presetNone")}</option>
                {PROVIDER_PRESETS.map((p) => (
                  <option key={p.key} value={p.key}>
                    {t(`form.presets.${p.key}`)}
                  </option>
                ))}
              </Field>
              <Field
                type="url"
                label={t("form.address")}
                hint={t("form.addressHint")}
                dir="ltr"
                required
                spellCheck={false}
                maxLength={2000}
                value={f.baseUrl}
                error={errors.address}
                onChange={(e) => {
                  setPreset("");
                  set("baseUrl", e.target.value, "address");
                }}
              />
            </>
          )}
          <Field
            label={t("form.model")}
            hint={t("form.modelHint")}
            dir="ltr"
            required
            spellCheck={false}
            maxLength={200}
            value={f.model}
            error={errors.model}
            onChange={(e) => set("model", e.target.value, "model")}
          />
          <div className="space-y-2">
            <Field
              type="password"
              label={t("form.key")}
              hint={removeKey ? t("form.keyWillGo") : keyHint}
              dir="ltr"
              autoComplete="off"
              spellCheck={false}
              disabled={removeKey}
              value={removeKey ? "" : key}
              error={errors.key}
              onChange={(e) => {
                setKey(e.target.value);
                touch("key");
              }}
            />
            {base?.key_set && (
              <Button
                kind="ghost"
                className="text-sm"
                onClick={() => {
                  setKey("");
                  setRemoveKey(!removeKey);
                  touch("key");
                }}
              >
                {removeKey ? t("form.keepKey") : t("form.removeKey")}
              </Button>
            )}
          </div>
          <Field
            type="text"
            label={t("form.priceIn")}
            hint={t("form.priceHint")}
            dir="ltr"
            required
            autoComplete="off"
            inputMode="decimal"
            value={f.priceIn}
            error={errors.priceIn}
            onChange={(e) => set("priceIn", e.target.value, "priceIn")}
          />
          <Field
            type="text"
            label={t("form.priceOut")}
            hint={t("form.priceHint")}
            dir="ltr"
            required
            autoComplete="off"
            inputMode="decimal"
            value={f.priceOut}
            error={errors.priceOut}
            onChange={(e) => set("priceOut", e.target.value, "priceOut")}
          />
          <Field
            type="text"
            label={t("form.context")}
            hint={t("form.contextHint")}
            dir="ltr"
            required
            autoComplete="off"
            inputMode="numeric"
            value={f.context}
            error={errors.context}
            onChange={(e) => set("context", e.target.value, "context")}
          />
        </div>

        <div className="space-y-1">
          <label className="flex min-h-11 items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-0.5 size-5 shrink-0"
              checked={f.confirmed}
              aria-invalid={errors.confirm ? true : undefined}
              aria-describedby={errors.confirm ? `${headingId}-confirm-error` : undefined}
              onChange={(e) => {
                const confirmed = e.target.checked;
                // Without the confirmation the provider cannot be on.
                setF((prev) => ({ ...prev, confirmed, enabled: confirmed && prev.enabled }));
                touch("confirm");
              }}
            />
            <span>{t("form.confirm")}</span>
          </label>
          {movedAddress && f.confirmed && (
            <p className="ps-7 text-xs text-muted">{t("form.confirmAgain")}</p>
          )}
          {errors.confirm && (
            <p id={`${headingId}-confirm-error`} role="alert" className="ps-7 text-xs text-on-red">
              {errors.confirm}
            </p>
          )}
          {base?.confirmed_at && f.confirmed && (
            <p className="ps-7 text-xs text-muted">
              {t("form.confirmedBy", {
                who: base.confirmed_by ?? "",
                date: formatDualTimestamp(base.confirmed_at, locale),
              })}
            </p>
          )}
        </div>
        <div className="space-y-1">
          <label className="flex min-h-11 items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="size-5"
              checked={f.enabled}
              disabled={!f.confirmed}
              aria-describedby={f.confirmed ? undefined : `${headingId}-on`}
              onChange={(e) => set("enabled", e.target.checked)}
            />
            <span className="font-medium">{t("form.enabled")}</span>
          </label>
          {!f.confirmed && (
            <p id={`${headingId}-on`} className="ps-7 text-xs text-muted">
              {t("form.enabledHint")}
            </p>
          )}
        </div>

        {askForce && (
          <div className={`${NOTICE.warn} space-y-2`}>
            <p>{t("form.switchOffWarn")}</p>
            {stops && stops.length > 0 && (
              <>
                <p id={`${headingId}-stops`}>{t("form.switchOffStops")}</p>
                <ul aria-labelledby={`${headingId}-stops`} className="list-disc space-y-1 ps-5">
                  {stops.map((s, i) => (
                    <li key={i}>{stopText(s)}</li>
                  ))}
                </ul>
              </>
            )}
            <Button kind="dark" disabled={busy} onClick={() => void save(true)}>
              {t("form.switchOffAnyway")}
            </Button>
          </div>
        )}

        <p className="flex flex-wrap items-center gap-3">
          <Button kind="brass" type="submit" disabled={busy}>
            {busy ? t("form.saving") : t("form.save")}
          </Button>
          <Button kind="ghost" disabled={testing} onClick={() => void test()}>
            {testing ? t("providers.testing") : t("form.test")}
          </Button>
          <Button kind="ghost" onClick={onClose}>
            {t("form.close")}
          </Button>
        </p>
        {testNeedsSave && (
          <p role="status" className={NOTICE.info}>
            {t("form.testNeedsSave")}
          </p>
        )}
        {testResult && (
          <p role="status" className={testResult.ok ? NOTICE.ok : NOTICE.warn}>
            {testResult.ok
              ? t("providers.testOk")
              : t("providers.testFailed", { reason: codeText(testResult.code ?? "api_error") })}
          </p>
        )}
        {notice && <Notice notice={notice} />}
      </form>
    </Card>
  );
}
