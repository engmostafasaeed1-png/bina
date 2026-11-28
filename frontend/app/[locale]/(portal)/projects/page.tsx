"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { HazardBand } from "@/components/shell/HazardBand";
import { Link } from "@/i18n/navigation";
import { formatDualTimestamp } from "@/lib/hijri";
import { noticesApi, useNoticeError, type ProjectView } from "@/lib/notices-api";

const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-steel";
const secondary =
  "rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel disabled:opacity-50";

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
    <form
      className="flex flex-wrap items-end gap-2 rounded-sm bg-surface p-4"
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
      <label htmlFor={`${formId}-name`} className="flex flex-col text-xs text-muted">
        {t("form.name")}
        <input
          id={`${formId}-name`}
          dir="auto"
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
          className={field}
        />
      </label>
      <label htmlFor={`${formId}-code`} className="flex flex-col text-xs text-muted">
        {t("form.code")}
        <input
          id={`${formId}-code`}
          dir="auto"
          maxLength={50}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          className={field}
        />
      </label>
      <button type="submit" className={secondary} disabled={!ready || busy}>
        {busy ? t("form.saving") : t("form.submit")}
      </button>
      <button type="button" className={secondary} onClick={onCancel}>
        {t("form.cancel")}
      </button>
      {error && (
        <p
          role="alert"
          dir="auto"
          className="w-full rounded-sm border-s-4 border-s-urgent p-2 text-sm"
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
    </form>
  );
}

export default function ProjectsPage() {
  const t = useTranslations("projects");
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

  return (
    <section className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        {decide && !creating && (
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="rounded-sm bg-safety px-4 py-2 text-sm font-medium text-ink hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel"
          >
            {t("create")}
          </button>
        )}
      </div>
      {decide && creating && (
        <NewProjectForm
          onCreated={(p) => {
            setProjects((list) => [p, ...(list ?? [])]);
            setCreating(false);
          }}
          onCancel={() => setCreating(false)}
        />
      )}
      {error && (
        <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-urgent bg-surface p-4">
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {projects === null && !error && <p className="text-muted">{t("loading")}</p>}
      {projects !== null && projects.length === 0 && (
        <div className="max-w-xl overflow-hidden rounded-sm bg-surface">
          <HazardBand height={6} />
          <div className="p-8">
            <h2 className="font-display text-2xl font-medium">{t("empty.title")}</h2>
            <p className="mt-2 text-muted">{t("empty.body")}</p>
          </div>
        </div>
      )}
      {projects !== null && projects.length > 0 && (
        <div className="overflow-x-auto rounded-sm bg-surface">
          <table className="w-full text-start">
            <thead>
              <tr className="border-b border-line text-sm text-muted">
                {(["name", "code", "created"] as const).map((c) => (
                  <th key={c} scope="col" className="px-4 py-3 text-start font-medium">
                    {t(`columns.${c}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.id} className="border-b border-line last:border-b-0">
                  <td className="px-4 py-3">
                    <Link
                      href={`/projects/${p.id}`}
                      dir="auto"
                      className="font-medium underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-steel"
                    >
                      {p.name}
                    </Link>
                  </td>
                  <td className="px-4 py-3 tabular-nums" dir="auto">
                    {p.code}
                  </td>
                  <td className="px-4 py-3">{formatDualTimestamp(p.created_at, locale)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
