"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { projectHref } from "@/lib/nav";
import { formatDualTimestamp } from "@/lib/hijri";
import { noticesApi, useNoticeError, type ProjectView } from "@/lib/notices-api";

type FormProps = { onCreated: (p: ProjectView) => void; onCancel: () => void };

function NewProjectForm({ onCreated, onCancel }: FormProps) {
  const t = useTranslations("projects");
  const toNotice = useNoticeError();
  const formId = useId();
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const ready = name.trim() !== "" && code.trim() !== "";

  return (
    <Card className="p-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!ready) return;
          setBusy(true);
          setError(null);
          try {
            onCreated(await noticesApi.createProject({ name: name.trim(), code: code.trim() }));
          } catch (err) {
            setError(toNotice(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field
          id={`${formId}-name`}
          label={t("form.name")}
          dir="auto"
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
          wrapperClassName="min-w-48 flex-1"
        />
        <Field
          id={`${formId}-code`}
          label={t("form.code")}
          dir="auto"
          maxLength={50}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          wrapperClassName="min-w-48 flex-1"
        />
        <Button kind="brass" type="submit" disabled={!ready || busy}>
          {busy ? t("form.saving") : t("form.submit")}
        </Button>
        <Button kind="ghost" onClick={onCancel}>
          {t("form.cancel")}
        </Button>
        {error && (
          <div className="w-full">
            <Notice notice={error} />
          </div>
        )}
      </form>
    </Card>
  );
}

export default function ProjectsPage() {
  const t = useTranslations("projects");
  const tPmo = useTranslations("pmo");
  const tRoles = useTranslations("projectOverview");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useNoticeError();
  const { decide } = useCoreAccess();
  const [projects, setProjects] = useState<ProjectView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listProjects()
      .then((list) => !cancelled && setProjects(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const columns: Column<ProjectView>[] = [
    {
      key: "name",
      header: t("columns.name"),
      cell: (p) => (
        <span dir="auto" className="font-medium">
          {p.name}
        </span>
      ),
    },
    {
      key: "code",
      header: t("columns.code"),
      cell: (p) => <span dir="auto">{p.code}</span>,
      cellClass: "tabular-nums",
    },
    {
      key: "role",
      header: tPmo("projects.columns.role"),
      cell: (p) => <Pill tone="grey">{tRoles(`roles.${p.contract_role ?? "contractor"}`)}</Pill>,
    },
    {
      key: "created",
      header: t("columns.created"),
      cell: (p) => formatDualTimestamp(p.created_at, locale),
    },
  ];

  return (
    <section className="space-y-6">
      <PageHeader
        title={t("title")}
        actions={
          decide && !creating ? (
            <Button kind="brass" onClick={() => setCreating(true)}>
              {t("create")}
            </Button>
          ) : undefined
        }
      />
      {decide && creating && (
        <NewProjectForm
          onCreated={(p) => {
            setProjects((list) => [p, ...(list ?? [])]);
            setCreating(false);
          }}
          onCancel={() => setCreating(false)}
        />
      )}
      {error && <Notice notice={error} />}
      {projects === null && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={5} />
        </Card>
      )}
      {projects !== null && projects.length === 0 && (
        <EmptyState title={t("empty.title")} body={t("empty.body")} />
      )}
      {projects !== null && projects.length > 0 && (
        <Card>
          <h2 className="font-display px-4 pt-4 text-lg font-semibold">
            {t("count", { count: projects.length })}
          </h2>
          <div className="mt-3">
            <DataTable
              caption={t("tableCaption")}
              columns={columns}
              rows={projects}
              rowKey={(p) => p.id}
              rowHref={(p) => projectHref(p.id, "overview")}
            />
          </div>
        </Card>
      )}
    </section>
  );
}
