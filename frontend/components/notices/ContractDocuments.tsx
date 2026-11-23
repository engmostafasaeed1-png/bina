"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import type { DocumentView } from "@/lib/api";
import {
  DOCUMENT_ROLES,
  noticesApi,
  useNoticeError,
  type ContractView,
  type DocumentRole,
} from "@/lib/notices-api";

type Props = {
  contract: ContractView;
  /** May attach and remove documents (a UI hint: the API checks the role again). */
  canEdit: boolean;
  onChange: (contract: ContractView) => void;
};

const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-steel";
const button =
  "rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel disabled:opacity-50";

/** The documents that make up a contract, each with its role (General Conditions, ...). */
export function ContractDocuments({ contract, canEdit, onChange }: Props) {
  const t = useTranslations("register");
  const toNotice = useNoticeError();
  const formId = useId();
  const [library, setLibrary] = useState<DocumentView[]>([]);
  const [documentId, setDocumentId] = useState("");
  const [role, setRole] = useState<DocumentRole>("general_conditions");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    if (!canEdit) return;
    let cancelled = false;
    noticesApi
      .listDocuments()
      .then((docs) => !cancelled && setLibrary(docs))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [canEdit, toNotice]);

  async function run(call: () => Promise<ContractView>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      onChange(await call());
      return true;
    } catch (err) {
      setError(toNotice(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const attached = new Set(contract.documents.map((d) => d.document_id));
  const available = library.filter((d) => !attached.has(d.id));

  return (
    <section className="space-y-3 rounded-sm bg-surface p-4">
      <h2 className="font-display text-lg font-medium">{t("documents.title")}</h2>
      {contract.documents.length === 0 ? (
        <p className="text-sm text-muted">{t("documents.empty")}</p>
      ) : (
        <ul className="divide-y divide-line text-sm">
          {contract.documents.map((d) => (
            <li key={d.document_id} className="flex flex-wrap items-center gap-3 py-2">
              <Link
                href={`/documents/${d.document_id}`}
                dir="auto"
                className="font-medium text-steel underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-steel"
              >
                {d.title}
              </Link>
              <span className="rounded-sm border border-line px-1.5 text-xs">
                {t(`roles.${d.role}`)}
              </span>
              <span className="text-muted">{t("documents.pages", { count: d.page_count })}</span>
              {canEdit && (
                <button
                  type="button"
                  className={`${button} ms-auto`}
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      await noticesApi.detachDocument(contract.id, d.document_id);
                      return noticesApi.getContract(contract.id);
                    })
                  }
                >
                  {t("documents.detach")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {canEdit && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (documentId) {
              void run(() => noticesApi.attachDocument(contract.id, documentId, role)).then(
                (done) => done && setDocumentId(""),
              );
            }
          }}
        >
          <label className="flex flex-col text-xs text-muted" htmlFor={`${formId}-doc`}>
            {t("documents.document")}
            <select
              id={`${formId}-doc`}
              value={documentId}
              onChange={(e) => setDocumentId(e.target.value)}
              className={field}
            >
              <option value="">{t("documents.choose")}</option>
              {available.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.title}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col text-xs text-muted" htmlFor={`${formId}-role`}>
            {t("documents.role")}
            <select
              id={`${formId}-role`}
              value={role}
              onChange={(e) => setRole(e.target.value as DocumentRole)}
              className={field}
            >
              {DOCUMENT_ROLES.map((r) => (
                <option key={r} value={r}>
                  {t(`roles.${r}`)}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className={button} disabled={!documentId || busy}>
            {t("documents.attach")}
          </button>
          <Link
            href="/documents"
            className="text-sm text-steel underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-steel"
          >
            {t("documents.upload")}
          </Link>
        </form>
      )}
      {error && (
        <p
          role="alert"
          dir="auto"
          className="rounded-sm border-s-4 border-s-urgent bg-concrete p-2 text-sm"
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
    </section>
  );
}
