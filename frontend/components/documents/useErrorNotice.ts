import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { API_ERROR_CODES, errorText, needsManualSignIn } from "@/lib/api";

/** What to show for a failed API call: the sentence, and whether to offer "Sign in again". */
export type ErrorNotice = { text: string; signInAgain: boolean };

const KNOWN_CODES: readonly string[] = API_ERROR_CODES;

/**
 * Turns a failed API call into the notice to show, in the current locale.
 * The returned function is stable (it reads the latest translator from a ref), so it is safe
 * in effect dependencies without causing refetches.
 */
export function useErrorNotice(): (error: unknown) => ErrorNotice {
  const t = useTranslations("documents.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) => ({
      text: errorText(error, {
        generic: latest.current("generic"),
        sessionExpired: latest.current("sessionExpired"),
        byCode: (code) =>
          KNOWN_CODES.includes(code) ? latest.current(`codes.${code}`) : undefined,
      }),
      signInAgain: needsManualSignIn(error),
    }),
    [],
  );
}
