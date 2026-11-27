"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { CopyCommand, OwnerGate } from "@/components/platform/OwnerGate";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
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
  const columns: Column<CompanyRow>[] = [
    {
      key: "name",
      header: t("name"),
      cell: (row) => (
        <>
          <span dir="auto">{row.name}</span>
          {row.label && (
            <span className="ms-2">
              <Pill tone="grey">{t(`labels.${row.label}`)}</Pill>
            </span>
          )}
        </>
      ),
    },
    {
      key: "tenantId",
      header: t("tenantId"),
      cell: (row) => (
        <span dir="ltr" className="font-mono text-xs">
          {row.tenant_id}
        </span>
      ),
    },
    {
      key: "users",
      header: t("users"),
      cell: (row) => row.users ?? t("usersUnknown"),
      cellClass: "tabular-nums",
    },
    {
      key: "projects",
      header: t("projects"),
      cell: (row) => row.projects,
      cellClass: "tabular-nums",
    },
    {
      key: "licence",
      header: t("licence"),
      cell: (row) =>
        row.licence_ends_on
          ? t("licenceTo", { date: formatDual(row.licence_ends_on, locale) })
          : t("noLicence"),
    },
    {
      key: "wipe",
      header: t("wipeThis"),
      // The Platform and demo companies are never wiped with this command.
      cell: (row) => (row.label === "" ? <CopyCommand command={wipeCommand(row.name)} /> : null),
    },
  ];
  return (
    <section dir={locale === "ar" ? "rtl" : "ltr"} className="space-y-6">
      <PageHeader title={t("title")} sub={t("intro")} />

      {error && <Notice notice={error} />}
      {rows === null && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {rows?.length === 0 && (
        <Card className="p-4">
          <EmptyState compact title={t("empty")} />
        </Card>
      )}
      {rows && rows.length > 0 && (
        <Card className="overflow-hidden">
          <DataTable
            caption={t("tableCaption")}
            columns={columns}
            rows={rows}
            rowKey={(row) => row.tenant_id}
          />
        </Card>
      )}
      {usersUnknown && <p className="text-sm text-muted">{t("usersUnknownNote")}</p>}

      <Card className="max-w-4xl space-y-3 p-4">
        <section aria-labelledby="platform-commands" className="space-y-3">
          <h2 id="platform-commands" className="font-display text-lg font-semibold">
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
      </Card>
    </section>
  );
}
