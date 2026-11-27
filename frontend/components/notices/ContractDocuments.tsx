"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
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
    <Card as="section" aria-labelledby={`${formId}-title`} className="space-y-3 p-4">
      <h2 id={`${formId}-title`} className="font-display text-lg font-semibold">
        {t("documents.title")}
      </h2>
      {contract.documents.length === 0 ? (
        <p className="text-sm text-muted">{t("documents.empty")}</p>
      ) : (
        <ul className="divide-y divide-line text-sm">
          {contract.documents.map((d) => (
            <li key={d.document_id} className="flex flex-wrap items-center gap-3 py-2">
              <Link
                href={`/documents/${d.document_id}`}
                dir="auto"
                className="font-medium text-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
              >
                {d.title}
              </Link>
              <Pill tone="grey">{t(`roles.${d.role}`)}</Pill>
              <span className="text-muted">{t("documents.pages", { count: d.page_count })}</span>
              {canEdit && (
                <Button
                  kind="ghost"
                  className="ms-auto"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      await noticesApi.detachDocument(contract.id, d.document_id);
                      return noticesApi.getContract(contract.id);
                    })
                  }
                >
                  {t("documents.detach")}
                </Button>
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
          <Field
            as="select"
            id={`${formId}-doc`}
            label={t("documents.document")}
            value={documentId}
            onChange={(e) => setDocumentId(e.target.value)}
            wrapperClassName="min-w-48"
          >
            <option value="">{t("documents.choose")}</option>
            {available.map((d) => (
              <option key={d.id} value={d.id}>
                {d.title}
              </option>
            ))}
          </Field>
          <Field
            as="select"
            id={`${formId}-role`}
            label={t("documents.role")}
            value={role}
            onChange={(e) => setRole(e.target.value as DocumentRole)}
            wrapperClassName="min-w-48"
          >
            {DOCUMENT_ROLES.map((r) => (
              <option key={r} value={r}>
                {t(`roles.${r}`)}
              </option>
            ))}
          </Field>
          <Button kind="ghost" type="submit" disabled={!documentId || busy}>
            {t("documents.attach")}
          </Button>
          <Link
            href="/documents"
            className="inline-flex min-h-11 items-center text-sm text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
          >
            {t("documents.upload")}
          </Link>
        </form>
      )}
      {error && (
        <p role="alert" dir="auto" className={NOTICE.error}>
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
    </Card>
  );
}
