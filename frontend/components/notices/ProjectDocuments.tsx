"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { registerHref } from "@/lib/nav";
import {
  CONTRACT_FORMS,
  GOVERNING_LANGUAGES,
  GOVERNING_LAWS,
  noticesApi,
  useNoticeError,
  type ContractIn,
  type ContractView,
  type ProjectView,
} from "@/lib/notices-api";

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

type FormProps = {
  projectId: string;
  onCreated: (c: ContractView) => void;
  onCancel: () => void;
};

function NewContractForm({ projectId, onCreated, onCancel }: FormProps) {
  const t = useTranslations("projects");
  const toNotice = useNoticeError();
  const formId = useId();
  const [body, setBody] = useState<ContractIn>({
    title: "",
    form: "fidic_2017_red",
    governing_language: "ar",
    governing_law: "SA",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const set = <K extends keyof ContractIn>(key: K, value: ContractIn[K]) =>
    setBody((b) => ({ ...b, [key]: value }));

  const select = <K extends "form" | "governing_language" | "governing_law">(
    key: K,
    label: string,
    options: readonly ContractIn[K][],
    text: (o: ContractIn[K]) => string,
  ) => (
    <Field
      as="select"
      id={`${formId}-${key}`}
      label={label}
      value={body[key]}
      onChange={(e) => set(key, e.target.value as ContractIn[K])}
      wrapperClassName="min-w-40"
    >
      {options.map((o) => (
        <option key={o} value={o}>
          {text(o)}
        </option>
      ))}
    </Field>
  );

  return (
    <Card className="p-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!body.title.trim()) return;
          setBusy(true);
          setError(null);
          try {
            onCreated(
              await noticesApi.createContract(projectId, { ...body, title: body.title.trim() }),
            );
          } catch (err) {
            setError(toNotice(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field
          id={`${formId}-title`}
          label={t("contracts.form.title")}
          dir="auto"
          maxLength={200}
          value={body.title}
          onChange={(e) => set("title", e.target.value)}
          wrapperClassName="min-w-48 flex-1"
        />
        {select("form", t("contracts.form.form"), CONTRACT_FORMS, (o) => t(`forms.${o}`))}
        {select("governing_language", t("contracts.form.language"), GOVERNING_LANGUAGES, (o) =>
          t(`languages.${o}`),
        )}
        {select("governing_law", t("contracts.form.law"), GOVERNING_LAWS, (o) => t(`laws.${o}`))}
        <Button kind="brass" type="submit" disabled={!body.title.trim() || busy}>
          {busy ? t("form.saving") : t("contracts.form.submit")}
        </Button>
        <Button kind="ghost" onClick={onCancel}>
          {t("contracts.form.cancel")}
        </Button>
        {error && (
          <div className="w-full">
            <Alert notice={error} />
          </div>
        )}
      </form>
    </Card>
  );
}

/** The project's contracts and their documents: the Documents tab of the Contract screen. */
export function ProjectDocuments({ id }: { id: string }) {
  const t = useTranslations("projects");
  const toNotice = useNoticeError();
  const { decide } = useCoreAccess();
  const [project, setProject] = useState<ProjectView | null | undefined>(undefined);
  const [contracts, setContracts] = useState<ContractView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([noticesApi.listProjects(), noticesApi.listContracts(id)])
      .then(([projects, list]) => {
        if (cancelled) return;
        setProject(projects.find((p) => p.id === id) ?? null);
        setContracts(list);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) setProject(null);
        else setError(toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [id, toNotice]);

  const columns: Column<ContractView>[] = [
    {
      key: "title",
      header: t("contracts.columns.title"),
      cell: (c) => (
        <>
          <span dir="auto" className="font-medium">
            {c.title}
          </span>
          {c.is_main && (
            <span className="ms-2">
              <Pill tone="grey">{t("contracts.main")}</Pill>
            </span>
          )}
        </>
      ),
      sortValue: (c) => c.title,
    },
    {
      key: "form",
      header: t("contracts.columns.form"),
      cell: (c) => t(`forms.${c.form}`),
      sortValue: (c) => t(`forms.${c.form}`),
    },
    {
      key: "documents",
      header: t("contracts.columns.documents"),
      cell: (c) => (
        <>
          <span>{t("contracts.documentCount", { count: c.documents.length })}</span>
          {!c.has_general_conditions && (
            <span className="ms-2">
              <Pill tone="amber">{t("contracts.gcMissing")}</Pill>
            </span>
          )}
        </>
      ),
      sortValue: (c) => c.documents.length,
    },
    {
      key: "register",
      header: t("contracts.columns.register"),
      cell: (c) => (
        <Link
          href={registerHref(id, c.id)}
          className="inline-flex min-h-11 items-center text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {t("contracts.openRegister")}
        </Link>
      ),
    },
  ];

  return (
    <section className="space-y-6">
      {error && <Alert notice={error} />}
      {!error && project === null && <Alert notice={{ text: t("notFound"), signInAgain: false }} />}
      {!error && project === undefined && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {project && contracts && (
        <>
          {decide && !creating && (
            <div className="flex justify-end">
              <Button kind="brass" onClick={() => setCreating(true)}>
                {t("contracts.create")}
              </Button>
            </div>
          )}
          {decide && creating && (
            <NewContractForm
              projectId={project.id}
              onCreated={(c) => {
                setContracts((list) => [...(list ?? []), c]);
                setCreating(false);
              }}
              onCancel={() => setCreating(false)}
            />
          )}
          <Card className="overflow-hidden">
            <div className="p-4">
              <h2 className="font-display text-lg font-semibold">{t("contracts.title")}</h2>
              {contracts.length === 0 && <EmptyState compact title={t("contracts.empty")} />}
            </div>
            {contracts.length > 0 && (
              <DataTable
                caption={t("contracts.tableCaption")}
                columns={columns}
                rows={contracts}
                rowKey={(c) => c.id}
                sortParam="contractSort"
              />
            )}
          </Card>
        </>
      )}
    </section>
  );
}
