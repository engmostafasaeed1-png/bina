"use client";

import { useTranslations } from "next-intl";
import { useRef, useState } from "react";

import { Link } from "@/i18n/navigation";
import { api, ApiError, errorText, type DocumentSummary } from "@/lib/api";

const MAX_TITLE = 200;

/** The title is the file name without its extension. */
function titleFor(name: string): string {
  const base = name.replace(/\.pdf$/i, "").trim() || name.trim() || "Document";
  return base.slice(0, MAX_TITLE);
}

export function UploadButton({ onUploaded }: { onUploaded: (doc: DocumentSummary) => void }) {
  const t = useTranslations("documents");
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; existingId?: string } | null>(null);

  async function onChange(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    input.value = ""; // allow choosing the same file again
    setBusy(true);
    setError(null);
    try {
      onUploaded(await api.uploadDocument(file, titleFor(file.name), "contract"));
    } catch (err) {
      setError({
        text: errorText(err, t("errors.generic")),
        existingId:
          err instanceof ApiError && err.code === "duplicate" ? err.existingId : undefined,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-end gap-2">
      <input
        ref={inputRef}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        onChange={onChange}
      />
      <button
        type="button"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
        className="rounded-sm bg-safety px-4 py-2 font-medium text-ink disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
      >
        {busy ? t("uploading") : t("upload")}
      </button>
      {error && (
        <p role="alert" className="max-w-sm rounded-sm border-s-4 border-s-urgent bg-surface p-3">
          {error.text}
          {error.existingId && (
            <>
              {" "}
              <Link href={`/documents/${error.existingId}`} className="underline">
                {t("openExisting")}
              </Link>
            </>
          )}
        </p>
      )}
    </div>
  );
}
