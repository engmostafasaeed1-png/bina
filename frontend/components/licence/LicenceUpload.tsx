"use client";

import { useTranslations } from "next-intl";
import { useRef } from "react";

export type UploadOutcome = { error: string } | { warnings: string[] } | null;

const UNKNOWN_MODULE = /^Unknown module '(.+)' ignored$/;

type Props = {
  busy: boolean;
  outcome: UploadOutcome;
  onFile: (file: File) => void;
};

/** Picks a `.bina-licence` file; shows the localised refusal, or the notes of an accepted one. */
export function LicenceUpload({ busy, outcome, onFile }: Props) {
  const t = useTranslations("licence.admin");
  const inputRef = useRef<HTMLInputElement>(null);

  function warningText(warning: string): string {
    const name = UNKNOWN_MODULE.exec(warning)?.[1];
    return name ? t("warnings.unknownModule", { module: name }) : warning;
  }

  return (
    <section aria-labelledby="licence-upload-title" className="space-y-3 rounded-sm bg-surface p-6">
      <h2 id="licence-upload-title" className="font-display text-lg font-medium">
        {t("upload.title")}
      </h2>
      <p className="text-sm">{t("upload.body")}</p>
      <input
        ref={inputRef}
        data-testid="licence-file"
        type="file"
        accept=".bina-licence"
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(e) => {
          const input = e.currentTarget;
          const file = input.files?.[0];
          input.value = ""; // allow choosing the same file again
          if (file) onFile(file);
        }}
      />
      <button
        type="button"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
        className="rounded-sm bg-lapis px-4 py-2 font-medium text-white disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
      >
        {busy ? t("upload.uploading") : t("upload.choose")}
      </button>
      {outcome && "error" in outcome && (
        <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-bg p-3">
          {outcome.error}
        </p>
      )}
      {outcome && "warnings" in outcome && (
        <div
          role="status"
          data-testid="upload-result"
          className="space-y-1 rounded-sm border-s-4 border-s-lapis bg-bg p-3"
        >
          <p className="font-medium">✓ {t("upload.done")}</p>
          {outcome.warnings.length > 0 && (
            <>
              <p className="text-sm">{t("upload.warnings")}</p>
              <ul className="list-disc ps-5 text-sm">
                {outcome.warnings.map((w) => (
                  <li key={w}>{warningText(w)}</li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </section>
  );
}
