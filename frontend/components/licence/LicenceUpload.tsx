"use client";

import { useTranslations } from "next-intl";
import { useRef } from "react";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { NOTICE } from "@/components/ui/notice";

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
    <Card as="section" aria-labelledby="licence-upload-title" className="space-y-3 p-6">
      <h2 id="licence-upload-title" className="font-display text-lg font-semibold">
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
      <Button kind="brass" disabled={busy} onClick={() => inputRef.current?.click()}>
        {busy ? t("upload.uploading") : t("upload.choose")}
      </Button>
      {outcome && "error" in outcome && (
        <p role="alert" dir="auto" className={NOTICE.error}>
          {outcome.error}
        </p>
      )}
      {outcome && "warnings" in outcome && (
        <div role="status" data-testid="upload-result" className={`space-y-1 ${NOTICE.info}`}>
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
    </Card>
  );
}
