"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { CopyCommand, OwnerGate } from "@/components/platform/OwnerGate";
import { cell, Notice } from "@/components/pmo/ui";
import { formatDual } from "@/lib/hijri";
import { COMMANDS, platformApi, wipeCommand, type CompanyRow } from "@/lib/platform-api";

/** The companies of this installation, read-only, and the commands that change them. */
export default function PlatformCompaniesPage() {
  return (
    <OwnerGate>
      <CompaniesScreen />
    </OwnerGate>
  );
}

const COMMAND_KEYS = ["create", "addUser", "list", "wipe", "cleanup"] as const;

function CompaniesScreen() {
  const t = useTranslations("platform.companies");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useErrorNotice();
  const [rows, setRows] = useState<CompanyRow[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    platformApi
      .listCompanies()
      .then((list) => !cancelled && setRows(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const usersUnknown = rows?.some((r) => r.users === null) ?? false;
  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="space-y-6">
      <header className="max-w-3xl space-y-1">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="text-muted">{t("intro")}</p>
      </header>

      {error && <Notice notice={error} />}
      {rows === null && !error && <p className="text-muted">{t("loading")}</p>}
      {rows?.length === 0 && <p className="text-muted">{t("empty")}</p>}
      {rows && rows.length > 0 && (
        <div className="overflow-x-auto rounded-sm bg-surface">
          <table className="w-full text-sm">
            <thead className="border-b border-line text-muted">
              <tr>
                <th className={cell}>{t("name")}</th>
                <th className={cell}>{t("tenantId")}</th>
                <th className={cell}>{t("users")}</th>
                <th className={cell}>{t("projects")}</th>
                <th className={cell}>{t("licence")}</th>
                <th className={cell}>{t("wipeThis")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.tenant_id} className="border-b border-line last:border-0">
                  <td className={cell}>
                    <span dir="auto">{row.name}</span>
                    {row.label && (
                      <span className="ms-2 rounded-sm bg-concrete px-1.5 py-0.5 text-xs">
                        {t(`labels.${row.label}`)}
                      </span>
                    )}
                  </td>
                  <td className={`${cell} font-mono text-xs`} dir="ltr">
                    {row.tenant_id}
                  </td>
                  <td className={`${cell} tabular-nums`}>{row.users ?? t("usersUnknown")}</td>
                  <td className={`${cell} tabular-nums`}>{row.projects}</td>
                  <td className={cell}>
                    {row.licence_ends_on
                      ? t("licenceTo", { date: formatDual(row.licence_ends_on, locale) })
                      : t("noLicence")}
                  </td>
                  <td className={cell}>
                    {/* The Platform and demo companies are never wiped with this command. */}
                    {row.label === "" && <CopyCommand command={wipeCommand(row.name)} />}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {usersUnknown && <p className="text-sm text-muted">{t("usersUnknownNote")}</p>}

      <section aria-labelledby="platform-commands" className="max-w-4xl space-y-3">
        <h2 id="platform-commands" className="font-display text-lg font-medium">
          {t("commands.title")}
        </h2>
        <p className="text-sm text-muted">{t("commands.intro")}</p>
        <ul className="space-y-3">
          {COMMAND_KEYS.map((key) => (
            <li key={key} className="space-y-1 text-sm">
              <span className="block">{t(`commands.${key}`)}</span>
              <CopyCommand command={COMMANDS[key]} />
            </li>
          ))}
        </ul>
      </section>
    </section>
  );
}
