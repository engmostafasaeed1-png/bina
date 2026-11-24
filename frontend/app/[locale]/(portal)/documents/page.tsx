"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { DocumentList } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { useCoreAccess } from "@/components/licence/useAccess";
import { UploadButton } from "@/components/documents/UploadButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { api, type DocumentView } from "@/lib/api";

export default function DocumentsPage() {
  const t = useTranslations("documents");
  const toNotice = useErrorNotice();
  const { upload } = useCoreAccess();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const load = useCallback(async () => {
    try {
      setDocuments(await api.listDocuments());
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    }
  }, [toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        {upload && <UploadButton onUploaded={() => void load()} />}
      </div>
      {error && (
        <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-urgent bg-surface p-4">
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {documents === null && !error && <p className="text-muted">{t("loading")}</p>}
      {documents !== null && <DocumentList documents={documents} />}
    </section>
  );
}
