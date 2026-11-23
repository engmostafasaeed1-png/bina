"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { DocumentList } from "@/components/documents/DocumentList";
import { UploadButton } from "@/components/documents/UploadButton";
import { useErrorText } from "@/components/documents/useErrorText";
import { api, type DocumentView } from "@/lib/api";

export default function DocumentsPage() {
  const t = useTranslations("documents");
  const toText = useErrorText();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDocuments(await api.listDocuments());
      setError(null);
    } catch (err) {
      setError(toText(err));
    }
  }, [toText]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <UploadButton onUploaded={() => void load()} />
      </div>
      {error && (
        <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-urgent bg-surface p-4">
          {error}
        </p>
      )}
      {documents === null && !error && <p className="text-muted">{t("loading")}</p>}
      {documents !== null && <DocumentList documents={documents} />}
    </section>
  );
}
