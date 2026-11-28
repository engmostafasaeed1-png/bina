"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { cell, Notice } from "@/components/pmo/ui";
import { Link } from "@/i18n/navigation";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";

/** The tenant's projects, each opening its PMO schedule, with our role on each contract. */
export default function PmoProjectsPage() {
  const t = useTranslations("pmo");
  const toNotice = usePmoErrorNotice();
  const [projects, setProjects] = useState<PmoProjectView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listProjects()
      .then((list) => !cancelled && setProjects(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  return (
    <section className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="font-display text-2xl font-medium">{t("projects.title")}</h1>
          <p className="mt-1 text-muted">{t("projects.intro")}</p>
        </div>
        <Link
          href="/projects"
          className="rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-steel"
        >
          {t("projects.create")}
        </Link>
      </div>
      {error && <Notice notice={error} />}
      {projects === null && !error && <p className="text-muted">{t("projects.loading")}</p>}
      {projects?.length === 0 && <p className="text-muted">{t("projects.empty")}</p>}
      {projects && projects.length > 0 && (
        <div className="overflow-x-auto rounded-sm bg-surface">
          <table className="w-full text-start text-sm">
            <thead>
              <tr className="border-b border-line text-muted">
                {(["name", "code", "role"] as const).map((c) => (
                  <th key={c} scope="col" className={`${cell} font-medium`}>
                    {t(`projects.columns.${c}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {projects.map((p) => (
                <tr
                  key={p.id}
                  data-testid="pmo-project"
                  className="border-b border-line last:border-b-0"
                >
                  <td className={cell}>
                    <Link
                      href={`/pmo/${encodeURIComponent(p.id)}/schedule`}
                      dir="auto"
                      className="font-medium underline-offset-2 hover:underline"
                    >
                      {p.name}
                    </Link>
                  </td>
                  <td className={`${cell} tabular-nums`} dir="auto">
                    {p.code}
                  </td>
                  <td className={cell}>{t(`roles.${p.contract_role}`)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
