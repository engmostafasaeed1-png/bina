"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoAccess } from "@/components/licence/useAccess";
import {
  CONTRACT_ROLES,
  ERP_SYSTEMS,
  pmoApi,
  type ContractRole,
  type PmoProjectView,
  type PmoSettings,
} from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";
import { field, Notice, primary } from "./ui";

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
    <form
      className="space-y-3 rounded-sm bg-surface p-4"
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
      <fieldset className="space-y-2">
        <legend className="font-display text-lg font-medium">{t("settings.role.title")}</legend>
        <p className="text-sm text-muted">{t("settings.role.hint")}</p>
        {decide ? (
          CONTRACT_ROLES.map((r) => (
            <label key={r} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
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
        <button type="submit" className={primary} disabled={busy || role === project.contract_role}>
          {busy ? t("settings.saving") : t("settings.role.save")}
        </button>
      )}
      {saved && (
        <p role="status" className="text-sm">
          {t("settings.role.saved")}
        </p>
      )}
      {error && <Notice notice={error} />}
    </form>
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
      <form
        className="space-y-3 rounded-sm bg-surface p-4"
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
        <h2 className="font-display text-lg font-medium">{t("settings.title")}</h2>
        {!decide && <p className="text-sm text-muted">{t("settings.readOnly")}</p>}
        <label htmlFor={`${id}-currency`} className="flex flex-col gap-1 text-xs text-muted">
          {t("settings.currency")}
          <input
            id={`${id}-currency`}
            dir="ltr"
            maxLength={3}
            value={currency}
            disabled={!decide}
            onChange={(e) => setCurrency(e.target.value)}
            className={`${field} w-24`}
          />
          <span>{t("settings.currencyHint")}</span>
        </label>
        <label htmlFor={`${id}-own`} className="flex flex-col gap-1 text-xs text-muted">
          {t("settings.ownOrganisation")}
          <input
            id={`${id}-own`}
            dir="auto"
            maxLength={200}
            value={own}
            disabled={!decide}
            onChange={(e) => setOwn(e.target.value)}
            className={field}
          />
          <span>{t("settings.ownOrganisationHint")}</span>
        </label>
        <label htmlFor={`${id}-erp`} className="flex flex-col gap-1 text-xs text-muted">
          {t("settings.erpSystem")}
          <select
            id={`${id}-erp`}
            value={erp}
            disabled={!decide}
            onChange={(e) => setErp(e.target.value)}
            className={field}
          >
            <option value="">{t("settings.notSet")}</option>
            {ERP_SYSTEMS.map((s) => (
              <option key={s} value={s}>
                {t(`erpSystems.${s}`)}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor={`${id}-ref`} className="flex flex-col gap-1 text-xs text-muted">
          {t("settings.erpProjectRef")}
          <input
            id={`${id}-ref`}
            dir="auto"
            maxLength={200}
            value={erpRef}
            disabled={!decide}
            onChange={(e) => setErpRef(e.target.value)}
            className={field}
          />
          <span>{t("settings.erpProjectRefHint")}</span>
        </label>
        <div className="text-xs text-muted">
          <p>{t("settings.p6ProjectCode")}</p>
          <p dir="auto" className="text-sm text-text">
            {settings.p6_project_code ?? t("settings.notSet")}
          </p>
          <p>{t("settings.p6ProjectCodeHint")}</p>
        </div>
        {decide && (
          <button type="submit" className={primary} disabled={busy}>
            {busy ? t("settings.saving") : t("settings.save")}
          </button>
        )}
        {saved && (
          <p role="status" className="text-sm">
            {t("settings.saved")}
          </p>
        )}
        {error && <Notice notice={error} />}
      </form>
    </div>
  );
}
