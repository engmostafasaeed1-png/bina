"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { AskPanel } from "@/components/documents/AskPanel";
import { ScannedTag, useKindText } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { Card } from "@/components/ui/Card";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { api, type DocumentView } from "@/lib/api";

/** One document beside the list: its title, type, pages and Scanned tag, then the ask panel. */
export function DocumentDetail({ id }: { id: string }) {
  const t = useTranslations("documents");
  const kindText = useKindText();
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

  if (error) {
    return (
      <p role="alert" dir="auto" className={NOTICE.error}>
        {error.text}
        {error.signInAgain && <SignInAgainButton />}
      </p>
    );
  }
  if (!doc) {
    return (
      <Card className="p-5">
        <Skeleton lines={3} />
      </Card>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <DetailHeader
        title={<span dir="auto">{doc.title}</span>}
        titleText={doc.title}
        pills={
          <>
            <Pill tone="grey">{kindText(doc.kind)}</Pill>
            {!doc.has_text_layer && <ScannedTag />}
          </>
        }
        meta={<span className="tabular-nums">{t("pageCount", { count: doc.page_count })}</span>}
      />
      <Card className="p-5">
        <AskPanel documentId={doc.id} />
      </Card>
    </div>
  );
}
