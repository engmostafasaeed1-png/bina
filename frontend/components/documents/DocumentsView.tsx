"use client";

import { useTranslations } from "next-intl";
import { Suspense, useCallback, useEffect, useState } from "react";

import { DocumentDetail } from "@/components/documents/DocumentDetail";
import { DocumentList } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { UploadButton } from "@/components/documents/UploadButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { ListSearch } from "@/components/ui/ListSearch";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { api, type DocumentView } from "@/lib/api";
import { useQueryState } from "@/lib/useQueryState";

/**
 * The documents beside the chosen one (`selectedId`, from the document's address), or beside the
 * first one on the list's address (wide screens only: narrow ones show the list alone). The
 * search is in the query (`?q=`), which the cards and the way back carry, so choosing a document
 * keeps it. The boundary lets the page render statically without the query.
 */
export function DocumentsView(props: { selectedId?: string }) {
  return (
    <Suspense fallback={<SkeletonCards />}>
      <Documents {...props} />
    </Suspense>
  );
}

function Documents({ selectedId }: { selectedId?: string }) {
  const t = useTranslations("documents");
  const toNotice = useErrorNotice();
  const { upload } = useCoreAccess();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const { values, set, query } = useQueryState(["q"] as const);
  const search = values.q ?? "";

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
          className={`mb-4 ${NOTICE.error}`}
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {emptyList && <DocumentList documents={[]} search="" />}
      {/* A failed reload keeps the list last loaded, under the notice. */}
      {!emptyList && (selectedId || documents !== null || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link href={`/documents${query}`} className="text-sm underline-offset-2 hover:underline">
              {t("back")}
            </Link>
          }
          list={
            <>
              <ListSearch label={t("find")} value={search} onChange={(q) => set({ q })} />
              {documents === null ? (
                !error && (
                  <>
                    <p role="status" className="sr-only">
                      {t("loading")}
                    </p>
                    <SkeletonCards />
                  </>
                )
              ) : (
                <DocumentList
                  documents={documents}
                  selectedId={detailId}
                  selectedWide={!selectedId}
                  search={search}
                  query={query}
                />
              )}
            </>
          }
          detail={detailId ? <DocumentDetail key={detailId} id={detailId} /> : null}
        />
      )}
    </section>
  );
}
