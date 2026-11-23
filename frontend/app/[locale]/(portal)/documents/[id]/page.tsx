"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import { AskPanel } from "@/components/documents/AskPanel";
import { ScannedTag } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { api, type DocumentView } from "@/lib/api";

export default function DocumentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const t = useTranslations("documents");
  const toNotice = useErrorNotice();
  const [doc, setDoc] = useState<DocumentView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getDocument(id)
      .then((d) => !cancelled && setDoc(d))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [id, toNotice]);

  return (
    <section className="max-w-3xl space-y-6">
      <Link href="/documents" className="text-sm underline-offset-2 hover:underline">
        {t("back")}
      </Link>
      {error && (
        <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-urgent bg-surface p-4">
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {doc && (
        <>
          <header>
            <h1 dir="auto" className="font-display text-2xl font-medium">
              {doc.title}
            </h1>
            <p className="mt-1 flex items-center gap-2 text-muted">
              <span>{t("pageCount", { count: doc.page_count })}</span>
              {!doc.has_text_layer && <ScannedTag />}
            </p>
          </header>
          <AskPanel documentId={doc.id} />
        </>
      )}
    </section>
  );
}
