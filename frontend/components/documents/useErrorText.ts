import { useTranslations } from "next-intl";

import { errorText } from "@/lib/api";

/** Turns a failed API call into the sentence to show, in the current locale. */
export function useErrorText(): (error: unknown) => string {
  const t = useTranslations("documents.errors");
  return (error) =>
    errorText(error, { generic: t("generic"), sessionExpired: t("sessionExpired") });
}
