"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useAiCodes } from "@/components/platform/ai/aiCodes";
import { NotAllowed, notAllowedKey, ProviderOptions } from "@/components/platform/ai/JobRouting";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import {
  platformApi,
  type Provider,
  type Routing,
  type RoutingChange,
  type RoutingPin,
} from "@/lib/platform-api";

/** Where the focus goes after the next render: a row's Unpin, its confirm button, or the result. */
type FocusTarget = { to: "unpin" | "unpinYes"; id: string } | { to: "result" };

/**
 * The companies pinned to one provider, with Unpin (confirmed), and the form to pin a company.
 * Only the companies the API offers can be pinned (never the demo or the Platform company).
 * Each change sends that one pin; a refusal shows its sentence and the pins as stored.
 */
export function CompanyPins({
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
  const t = useTranslations("platform.ai.routing");
  const tFilters = useTranslations("filters");
  const { failure } = useAiCodes();
  const [company, setCompany] = useState("");
  const [provider, setProvider] = useState("");
  const [errors, setErrors] = useState<{ company?: string; provider?: string }>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  // The pins were read again after a refusal: only then does the screen show them as stored.
  const [reloaded, setReloaded] = useState(false);
  const [focus, setFocus] = useState<FocusTarget | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!focus || !box.current) return;
    const find = (sel: string) => box.current?.querySelector<HTMLElement>(sel);
    // The result: the sentence said, else the box with the refusal.
    const target =
      focus.to === "result"
        ? (find('[data-focus="pin-done"]') ?? find('[data-focus="pin-result"]'))
        : find(`[data-focus="${focus.to}-${focus.id}"]`);
    target?.focus();
    setFocus(null);
  }, [focus]);

  const providerName = (id: string) =>
    providers.find((p) => p.id === id)?.name ?? t("unknownProvider");
  const companyName = (pin: RoutingPin) => pin.tenant_name ?? t("pins.goneCompany");

  /** Sends one pin change; on a refusal, shows its sentence and reads the stored pins again. */
  const send = async (change: RoutingChange, said: (r: Routing) => string): Promise<boolean> => {
    setDone(null);
    setError(null);
    setReloaded(false);
    onBusy(true);
    try {
      const r = await platformApi.putRouting(change);
      onSaved(r);
      setDone(said(r));
      return true;
    } catch (err) {
      setError(failure(err));
      setReloaded(await reload());
      return false;
    } finally {
      onBusy(false);
    }
  };

  const pin = async () => {
    const found = {
      company: company ? undefined : t("pins.companyRequired"),
      provider: provider ? undefined : t("pins.providerRequired"),
    };
    setErrors(found);
    if (found.company || found.provider) {
      box.current
        ?.querySelector<HTMLElement>(`[data-focus="pin-${found.company ? "company" : "provider"}"]`)
        ?.focus();
      return;
    }
    const name = routing.companies.find((c) => c.tenant_id === company)?.name ?? "";
    setBusy("pin");
    const ok = await send({ pins: [{ tenant_id: company, provider_id: provider }] }, () =>
      t("pins.pinned", { name, provider: providerName(provider) }),
    );
    if (ok) {
      setCompany("");
      setProvider("");
    }
    setBusy(null);
    setFocus({ to: "result" });
  };

  const unpin = async (p: RoutingPin) => {
    setBusy(p.tenant_id);
    await send({ pins: [{ tenant_id: p.tenant_id, provider_id: null }] }, () =>
      t("pins.unpinned", { name: companyName(p) }),
    );
    setConfirm(null);
    setBusy(null);
    setFocus({ to: "result" });
  };

  const [find, setFind] = useState("");
  const [only, setOnly] = useState<"" | "allowed" | "blocked">("");
  const needle = find.trim().toLocaleLowerCase();
  const shownPins = routing.pins.filter(
    (p) =>
      (!needle ||
        companyName(p).toLocaleLowerCase().includes(needle) ||
        providerName(p.provider_id).toLocaleLowerCase().includes(needle)) &&
      (only === "" || (only === "allowed") === p.ok),
  );

  const columns: Column<RoutingPin>[] = [
    {
      key: "company",
      header: t("pins.cols.company"),
      cell: (p) => (
        <span dir="auto" className="font-medium">
          {companyName(p)}
        </span>
      ),
      sortValue: (p) => companyName(p),
    },
    {
      key: "provider",
      header: t("pins.cols.provider"),
      cell: (p) => <span dir="auto">{providerName(p.provider_id)}</span>,
      sortValue: (p) => providerName(p.provider_id),
    },
    {
      key: "status",
      header: t("pins.cols.status"),
      cell: (p) =>
        p.ok ? (
          <Pill tone="green">{t("allowed")}</Pill>
        ) : (
          <NotAllowed
            reason={t(
              `notAllowed.${notAllowedKey(
                providers.find((x) => x.id === p.provider_id),
                "pin",
                true,
              )}`,
            )}
            fix={t("pins.fixPin")}
          />
        ),
      // Not allowed first when sorted up: those need a fix.
      sortValue: (p) => (p.ok ? 1 : 0),
    },
    {
      key: "actions",
      header: <span className="sr-only">{t("pins.cols.actions")}</span>,
      cell: (p) => (
        <div className="min-w-48 space-y-2">
          <Button
            kind="ghost"
            className="text-sm"
            data-focus={`unpin-${p.tenant_id}`}
            disabled={busy !== null || locked}
            onClick={() => {
              setDone(null);
              setConfirm(p.tenant_id);
              setFocus({ to: "unpinYes", id: p.tenant_id });
            }}
          >
            {t("pins.unpinNamed", { name: companyName(p) })}
          </Button>
          {confirm === p.tenant_id && (
            <div className="space-y-2">
              <p className="text-sm">{t("pins.unpinConfirm", { name: companyName(p) })}</p>
              <p className="flex flex-wrap gap-2">
                <Button
                  kind="dark"
                  data-focus={`unpinYes-${p.tenant_id}`}
                  disabled={busy !== null || locked}
                  onClick={() => void unpin(p)}
                >
                  {t("pins.unpinYes")}
                </Button>
                <Button
                  kind="ghost"
                  onClick={() => {
                    setConfirm(null);
                    setFocus({ to: "unpin", id: p.tenant_id });
                  }}
                >
                  {t("pins.cancel")}
                </Button>
              </p>
            </div>
          )}
        </div>
      ),
    },
  ];

  return (
    <div ref={box}>
      <Card as="section" aria-labelledby="ai-pins" className="space-y-4 p-4">
        <div>
          <h2 id="ai-pins" className="font-display text-lg font-semibold">
            {t("pins.title")}
          </h2>
          <p className="text-sm">{t("pins.intro")}</p>
          <p className="text-sm text-muted">{t("pins.rule")}</p>
        </div>

        {routing.pins.length === 0 ? (
          <EmptyState compact title={t("pins.empty")} />
        ) : (
          <>
            <FilterBar
              active={needle !== "" || only !== ""}
              onClear={() => {
                setFind("");
                setOnly("");
              }}
            >
              <ListSearch label={t("pins.find")} value={find} onChange={setFind} />
              <Field
                as="select"
                label={t("pins.cols.status")}
                value={only}
                onChange={(e) => setOnly(e.target.value as "" | "allowed" | "blocked")}
              >
                <option value="">{tFilters("any")}</option>
                <option value="allowed">{t("allowed")}</option>
                <option value="blocked">{t("pins.blocked")}</option>
              </Field>
            </FilterBar>
            {shownPins.length === 0 ? (
              <p role="status" className="text-sm text-muted">
                {t("pins.noMatch")}
              </p>
            ) : (
              <DataTable
                caption={t("pins.tableCaption")}
                columns={columns}
                rows={shownPins}
                rowKey={(p) => p.tenant_id}
                sortParam="pinSort"
              />
            )}
          </>
        )}

        <div data-focus="pin-result" tabIndex={-1} className="space-y-2 focus:outline-none">
          {done && (
            <p role="status" tabIndex={-1} data-focus="pin-done" className={NOTICE.ok}>
              {done}
            </p>
          )}
          {error && (
            <>
              <Notice notice={error} />
              {reloaded && <p className="text-sm text-muted">{t("reloaded")}</p>}
            </>
          )}
        </div>

        <form
          aria-labelledby="ai-pin-add"
          className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-4"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void pin();
          }}
        >
          <h3 id="ai-pin-add" className="font-medium">
            {t("pins.addTitle")}
          </h3>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              as="select"
              label={t("pins.company")}
              data-focus="pin-company"
              value={company}
              error={errors.company}
              onChange={(e) => {
                setCompany(e.target.value);
                setErrors((prev) => ({ ...prev, company: undefined }));
              }}
            >
              <option value="">{t("pins.chooseCompany")}</option>
              {routing.companies.map((c) => {
                const pinned = routing.pins.find((p) => p.tenant_id === c.tenant_id);
                return (
                  <option key={c.tenant_id} value={c.tenant_id}>
                    {pinned
                      ? t("pins.companyPinned", {
                          name: c.name,
                          provider: providerName(pinned.provider_id),
                        })
                      : c.name}
                  </option>
                );
              })}
            </Field>
            <Field
              as="select"
              label={t("pins.provider")}
              data-focus="pin-provider"
              value={provider}
              error={errors.provider}
              onChange={(e) => {
                setProvider(e.target.value);
                setErrors((prev) => ({ ...prev, provider: undefined }));
              }}
            >
              <option value="">{t("pins.chooseProvider")}</option>
              <ProviderOptions providers={providers} job="pin" cited value={provider} />
            </Field>
          </div>
          <p>
            <Button kind="brass" type="submit" disabled={busy !== null || locked}>
              {busy === "pin" ? t("pins.pinning") : t("pins.pin")}
            </Button>
          </p>
        </form>
      </Card>
    </div>
  );
}
