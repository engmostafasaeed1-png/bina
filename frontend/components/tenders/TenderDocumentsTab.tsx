"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import type { DocumentView } from "@/lib/api";
import {
  TENDER_DOCUMENT_ROLES,
  tendersApi,
  useTenderError,
  type TenderDocumentRole,
  type TenderDocumentView,
  type TenderView,
} from "@/lib/tenders-api";

import { TenderCheck } from "./TenderCheck";

/**
 * The tender's documents, each in its role; an editor attaches a stored document (attaching it
 * again changes its role). Under them, the tender check and its findings.
 */
export function TenderDocumentsTab({
  tender,
  canEdit,
  onTender,
}: {
  tender: TenderView;
  canEdit: boolean;
  onTender: (tender: TenderView) => void;
}) {
  const t = useTranslations("tenders.documents");
  const tRole = useTranslations("tenders.roles");
  const columns: Column<TenderDocumentView>[] = [
    {
      key: "title",
      header: t("columns.title"),
      cell: (d) => <span dir="auto">{d.title}</span>,
      sortValue: (d) => d.title,
    },
    {
      key: "role",
      header: t("columns.role"),
      cell: (d) => tRole(d.role),
      sortValue: (d) => tRole(d.role),
    },
  ];
  return (
    <div className="space-y-4">
      <Card as="section" className="space-y-3 p-5" aria-labelledby="tender-docs-heading">
        <h2 id="tender-docs-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        {tender.documents.length === 0 ? (
          <p className="text-sm text-muted">{t("none")}</p>
        ) : (
          <DataTable
            caption={t("caption")}
            columns={columns}
            rows={tender.documents}
            rowKey={(d) => d.document_id}
            sortParam="docSort"
          />
        )}
        {canEdit && <AttachForm tender={tender} onTender={onTender} />}
      </Card>
      <TenderCheck
        tenderId={tender.id}
        hasDocuments={tender.documents.length > 0}
        canEdit={canEdit}
      />
    </div>
  );
}

function AttachForm({
  tender,
  onTender,
}: {
  tender: TenderView;
  onTender: (tender: TenderView) => void;
}) {
  const t = useTranslations("tenders.documents");
  const tRole = useTranslations("tenders.roles");
  const toNotice = useTenderError();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [documentId, setDocumentId] = useState("");
  const [role, setRole] = useState<TenderDocumentRole>("specification");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listDocuments()
      .then(
        (list) =>
          !cancelled && setDocuments([...list].sort((a, b) => a.title.localeCompare(b.title))),
      )
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!documentId) return;
    setBusy(true);
    setError(null);
    try {
      onTender(await tendersApi.attachDocument(tender.id, documentId, role));
      setDocumentId("");
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2 border-t border-line pt-3">
      <h3 className="font-semibold">{t("attachHeading")}</h3>
      {documents !== null && documents.length === 0 ? (
        <p className="text-sm text-muted">{t("noStored")}</p>
      ) : (
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end">
          <Field
            as="select"
            label={t("document")}
            value={documentId}
            onChange={(e) => setDocumentId(e.target.value)}
            required
          >
            <option value="">{t("pick")}</option>
            {(documents ?? []).map((d) => (
              <option key={d.id} value={d.id}>
                {d.title}
              </option>
            ))}
          </Field>
          <Field
            as="select"
            label={t("role")}
            value={role}
            onChange={(e) => setRole(e.target.value as TenderDocumentRole)}
          >
            {TENDER_DOCUMENT_ROLES.map((r) => (
              <option key={r} value={r}>
                {tRole(r)}
              </option>
            ))}
          </Field>
          <Button kind="ghost" type="submit" disabled={busy || !documentId}>
            {busy ? t("attaching") : t("attach")}
          </Button>
        </form>
      )}
      {error && <Notice notice={error} />}
    </div>
  );
}
