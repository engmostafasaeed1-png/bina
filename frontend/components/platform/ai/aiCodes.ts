"use client";

import { useTranslations } from "next-intl";
import { useCallback } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import { AI_CODES } from "@/lib/platform-api";

const KNOWN: readonly string[] = AI_CODES;

/**
 * The AI console's words for a code (`platform.ai.codes`, else "error code …") and for a
 * failed call: an AI code in words, anything else as any other API error.
 */
export function useAiCodes(): {
  codeText: (code: string) => string;
  failure: (err: unknown) => ErrorNotice;
} {
  const t = useTranslations("platform.ai");
  const toNotice = useErrorNotice();
  const codeText = useCallback(
    (code: string) => (KNOWN.includes(code) ? t(`codes.${code}`) : t("unknownCode", { code })),
    [t],
  );
  const failure = useCallback(
    (err: unknown): ErrorNotice =>
      err instanceof ApiError && err.code && KNOWN.includes(err.code)
        ? { text: codeText(err.code), signInAgain: false }
        : toNotice(err),
    [codeText, toNotice],
  );
  return { codeText, failure };
}

/** The code of a refused call, when it is one. */
export function apiCode(err: unknown): string | undefined {
  return err instanceof ApiError ? err.code : undefined;
}
