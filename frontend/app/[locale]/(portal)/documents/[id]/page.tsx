"use client";

import { use } from "react";

import { DocumentsView } from "@/components/documents/DocumentsView";

/** One document, beside the list of documents (the list alone is hidden on narrow screens). */
export default function DocumentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <DocumentsView selectedId={id} />;
}
