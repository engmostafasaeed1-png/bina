"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { DocumentDetail } from "@/components/documents/DocumentDetail";
import { DocumentList } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { UploadButton } from "@/components/documents/UploadButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { Card } from "@/components/ui/Card";
import { ListSearch } from "@/components/ui/ListSearch";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { api, type DocumentView } from "@/lib/api";

/**
 * The documents beside the chosen one (`selectedId`, from the document's address), or beside the
 * first one on the list's address (wide screens only: narrow ones show the list alone).
 */
export function DocumentsView({ selectedId }: { selectedId?: string }) {
  const t = useTranslations("documents");
  const toNotice = useErrorNotice();
  const { upload } = useCoreAccess();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [search, setSearch] = useState("");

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

  const detailId = selectedId ?? documents?.[0]?.id ?? null;
  const emptyList = documents !== null && documents.length === 0 && !selectedId;

  return (
    <section>
      <PageHeader
        title={t("title")}
        actions={upload ? <UploadButton onUploaded={() => void load()} /> : undefined}
      />
      {error && (
        <p
          role="alert"
          dir="auto"
          className="mb-4 rounded-sm border-s-4 border-s-coral bg-surface p-4"
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {emptyList && <DocumentList documents={[]} search="" />}
      {!emptyList && (selectedId || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link href="/documents" className="text-sm underline-offset-2 hover:underline">
              {t("back")}
            </Link>
          }
          list={
            <>
              <ListSearch label={t("find")} value={search} onChange={setSearch} />
              {documents === null ? (
                !error && <ListSkeleton />
              ) : (
                <DocumentList documents={documents} selectedId={detailId} search={search} />
              )}
            </>
          }
          detail={detailId ? <DocumentDetail key={detailId} id={detailId} /> : null}
        />
      )}
    </section>
  );
}

/** Cards standing in for the list while it loads. */
export function ListSkeleton() {
  return (
    <div className="flex flex-col gap-2">
      {[0, 1, 2].map((i) => (
        <Card key={i} className="p-3">
          <Skeleton lines={2} />
        </Card>
      ))}
    </div>
  );
}
