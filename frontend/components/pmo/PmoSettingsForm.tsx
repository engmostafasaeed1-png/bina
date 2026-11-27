"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import {
  CONTRACT_ROLES,
  ERP_SYSTEMS,
  pmoApi,
  type ContractRole,
  type PmoProjectView,
  type PmoSettings,
} from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";
import { Notice } from "./ui";

/** "Our role on this contract": who the tenant is on this project (backend contract_role). */
function ContractRoleForm({
  project,
  onSaved,
}: {
  project: PmoProjectView;
  onSaved: (p: PmoProjectView) => void;
}) {
  const t = useTranslations("pmo");
  const toNotice = usePmoErrorNotice();
  const { decide } = usePmoAccess();
  const name = useId();
  const [role, setRole] = useState<ContractRole>(project.contract_role);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  return (
    <Card className="p-4">
      <form
        className="space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setSaved(false);
          setError(null);
          try {
            onSaved(await pmoApi.setContractRole(project.id, role));
            setSaved(true);
          } catch (err) {
            setError(toNotice(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <h2 id={`${name}-title`} className="font-display text-lg font-semibold">
          {t("settings.role.title")}
        </h2>
        <fieldset aria-labelledby={`${name}-title`} className="space-y-2">
          <p className="text-sm text-muted">{t("settings.role.hint")}</p>
          {decide ? (
            CONTRACT_ROLES.map((r) => (
              <label key={r} className="flex min-h-11 items-center gap-2 text-sm">
                <input
                  type="radio"
                  className="size-5"
                  name={name}
                  value={r}
                  checked={role === r}
                  onChange={() => setRole(r)}
                />
                {t(`roles.${r}`)}
              </label>
            ))
          ) : (
            <p data-testid="contract-role" className="text-sm font-medium">
              {t(`roles.${project.contract_role}`)}
            </p>
          )}
        </fieldset>
        {decide && (
          <Button kind="brass" type="submit" disabled={busy || role === project.contract_role}>
            {busy ? t("settings.saving") : t("settings.role.save")}
          </Button>
        )}
        {saved && (
          <p role="status" className="text-sm">
            {t("settings.role.saved")}
          </p>
        )}
        {error && <Notice notice={error} />}
      </form>
    </Card>
  );
}

/**
 * The project's PMO settings and contract role. Only CAN_DECIDE with a writable PMO licence and
 * a seat may change them; everyone else sees a read-only form.
 */
export function PmoSettingsForm({
  project,
  settings,
  onProjectSaved,
  onSettingsSaved,
}: {
  project: PmoProjectView;
  settings: PmoSettings;
  onProjectSaved: (p: PmoProjectView) => void;
  onSettingsSaved: (s: PmoSettings) => void;
}) {
  const t = useTranslations("pmo");
  const toNotice = usePmoErrorNotice();
  const { decide } = usePmoAccess();
  const id = useId();
  const [currency, setCurrency] = useState(settings.currency ?? "");
  const [own, setOwn] = useState(settings.own_organisation ?? "");
  const [erp, setErp] = useState(settings.erp_system ?? "");
  const [erpRef, setErpRef] = useState(settings.erp_project_ref ?? "");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const blankIsNull = (v: string) => v.trim() || null;

  return (
    <div className="max-w-2xl space-y-6">
      <ContractRoleForm project={project} onSaved={onProjectSaved} />
      <Card className="p-4">
        <form
          className="space-y-4"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setSaved(false);
            setError(null);
            try {
              onSettingsSaved(
                await pmoApi.putPmoSettings(project.id, {
                  currency: blankIsNull(currency.toUpperCase()),
                  own_organisation: blankIsNull(own),
                  erp_system: blankIsNull(erp),
                  erp_project_ref: blankIsNull(erpRef),
                }),
              );
              setSaved(true);
            } catch (err) {
              setError(toNotice(err));
            } finally {
              setBusy(false);
            }
          }}
        >
          <h2 className="font-display text-lg font-semibold">{t("settings.title")}</h2>
          {!decide && <p className="text-sm text-muted">{t("settings.readOnly")}</p>}
          <Field
            id={`${id}-currency`}
            label={t("settings.currency")}
            hint={t("settings.currencyHint")}
            dir="ltr"
            maxLength={3}
            value={currency}
            disabled={!decide}
            onChange={(e) => setCurrency(e.target.value)}
            className="max-w-24"
          />
          <Field
            id={`${id}-own`}
            label={t("settings.ownOrganisation")}
            hint={t("settings.ownOrganisationHint")}
            dir="auto"
            maxLength={200}
            value={own}
            disabled={!decide}
            onChange={(e) => setOwn(e.target.value)}
          />
          <Field
            as="select"
            id={`${id}-erp`}
            label={t("settings.erpSystem")}
            value={erp}
            disabled={!decide}
            onChange={(e) => setErp(e.target.value)}
          >
            <option value="">{t("settings.notSet")}</option>
            {ERP_SYSTEMS.map((s) => (
              <option key={s} value={s}>
                {t(`erpSystems.${s}`)}
              </option>
            ))}
          </Field>
          <Field
            id={`${id}-ref`}
            label={t("settings.erpProjectRef")}
            hint={t("settings.erpProjectRefHint")}
            dir="auto"
            maxLength={200}
            value={erpRef}
            disabled={!decide}
            onChange={(e) => setErpRef(e.target.value)}
          />
          <div className="text-sm text-muted">
            <p>{t("settings.p6ProjectCode")}</p>
            <p dir="auto" className="text-sm text-text">
              {settings.p6_project_code ?? t("settings.notSet")}
            </p>
            <p>{t("settings.p6ProjectCodeHint")}</p>
          </div>
          {decide && (
            <Button kind="brass" type="submit" disabled={busy}>
              {busy ? t("settings.saving") : t("settings.save")}
            </Button>
          )}
          {saved && (
            <p role="status" className="text-sm">
              {t("settings.saved")}
            </p>
          )}
          {error && <Notice notice={error} />}
        </form>
      </Card>
    </div>
  );
}
