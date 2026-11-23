import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { errorText } from "@/lib/api";

/**
 * Turns a failed API call into the sentence to show, in the current locale.
 * The returned function is stable (it reads the latest translator from a ref), so it is safe
 * in effect dependencies without causing refetches.
 */
export function useErrorText(): (error: unknown) => string {
  const t = useTranslations("documents.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) =>
      errorText(error, {
        generic: latest.current("generic"),
        sessionExpired: latest.current("sessionExpired"),
      }),
    [],
  );
}
