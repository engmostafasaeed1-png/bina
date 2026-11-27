"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import {
  CONTRACT_FORMS,
  GOVERNING_LANGUAGES,
  GOVERNING_LAWS,
  noticesApi,
  rememberProject,
  useNoticeError,
  type ContractIn,
  type ContractView,
  type ProjectView,
} from "@/lib/notices-api";

const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-lapis";
const secondary =
  "rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:opacity-50";

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-surface p-4">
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
    <label htmlFor={`${formId}-${key}`} className="flex flex-col text-xs text-muted">
      {label}
      <select
        id={`${formId}-${key}`}
        value={body[key]}
        onChange={(e) => set(key, e.target.value as ContractIn[K])}
        className={field}
      >
        {options.map((o) => (
          <option key={o} value={o}>
            {text(o)}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <form
      className="flex flex-wrap items-end gap-2 rounded-sm bg-surface p-4"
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
      <label htmlFor={`${formId}-title`} className="flex flex-col text-xs text-muted">
        {t("contracts.form.title")}
        <input
          id={`${formId}-title`}
          dir="auto"
          maxLength={200}
          value={body.title}
          onChange={(e) => set("title", e.target.value)}
          className={field}
        />
      </label>
      {select("form", t("contracts.form.form"), CONTRACT_FORMS, (o) => t(`forms.${o}`))}
      {select("governing_language", t("contracts.form.language"), GOVERNING_LANGUAGES, (o) =>
        t(`languages.${o}`),
      )}
      {select("governing_law", t("contracts.form.law"), GOVERNING_LAWS, (o) => t(`laws.${o}`))}
      <button type="submit" className={secondary} disabled={!body.title.trim() || busy}>
        {busy ? t("form.saving") : t("contracts.form.submit")}
      </button>
      <button type="button" className={secondary} onClick={onCancel}>
        {t("contracts.form.cancel")}
      </button>
      {error && (
        <div className="w-full">
          <Alert notice={error} />
        </div>
      )}
    </form>
  );
}

export default function ProjectPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const t = useTranslations("projects");
  const tLetters = useTranslations("letters");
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

  useEffect(() => {
    if (project) rememberProject(project.id);
  }, [project]);

  return (
    <section className="space-y-6">
      <Link href="/projects" className="text-sm underline-offset-2 hover:underline">
        {t("back")}
      </Link>
      {error && <Alert notice={error} />}
      {!error && project === null && <Alert notice={{ text: t("notFound"), signInAgain: false }} />}
      {!error && project === undefined && <p className="text-muted">{t("loading")}</p>}
      {project && contracts && (
        <>
          <header className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h1 dir="auto" className="font-display text-2xl font-medium">
                {project.name}
              </h1>
              <p dir="auto" className="mt-1 text-muted tabular-nums">
                {project.code}
              </p>
              <Link
                href={`/projects/${project.id}/letters`}
                className="mt-2 inline-block text-sm text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
              >
                {tLetters("open")}
              </Link>
            </div>
            {decide && !creating && (
              <button
                type="button"
                onClick={() => setCreating(true)}
                className="rounded-sm bg-lapis px-4 py-2 text-sm font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
              >
                {t("contracts.create")}
              </button>
            )}
          </header>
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
          <h2 className="font-display text-lg font-medium">{t("contracts.title")}</h2>
          {contracts.length === 0 ? (
            <p className="text-muted">{t("contracts.empty")}</p>
          ) : (
            <div className="overflow-x-auto rounded-sm bg-surface">
              <table className="w-full text-start text-sm">
                <thead>
                  <tr className="border-b border-line text-muted">
                    {(["title", "form", "documents", "register"] as const).map((c) => (
                      <th key={c} scope="col" className="px-4 py-3 text-start font-medium">
                        {t(`contracts.columns.${c}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {contracts.map((c) => (
                    <tr key={c.id} className="border-b border-line last:border-b-0">
                      <td className="px-4 py-3">
                        <span dir="auto" className="font-medium">
                          {c.title}
                        </span>
                        {c.is_main && (
                          <span className="ms-2 rounded-sm border border-line px-1.5 text-xs text-muted">
                            {t("contracts.main")}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3">{t(`forms.${c.form}`)}</td>
                      <td className="px-4 py-3">
                        <span>{t("contracts.documentCount", { count: c.documents.length })}</span>
                        {!c.has_general_conditions && (
                          <span className="ms-2 rounded-sm border border-amber px-1.5 text-xs text-text">
                            {t("contracts.gcMissing")}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <Link
                          href={`/contracts/${c.id}/register`}
                          className="text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
                        >
                          {t("contracts.openRegister")}
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
