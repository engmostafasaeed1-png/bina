"use client";

import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import { isLicenceCode } from "@/lib/entitlements";
import { isPmoCode } from "@/lib/pmo-api";

/**
 * Says PMO codes and names in the user's language. A PMO code (backend `app/pmo/reasons.py`)
 * reads from `pmo.codes`; a licence code (an import the worker skipped) from the existing
 * licence sentences; anything else is shown as given.
 */
export function usePmoText() {
  const t = useTranslations("pmo");
  const licence = useTranslations("documents.errors.codes");
  const named = (key: string, fallback: string) => (t.has(key) ? t(key) : fallback);
  return {
    code: (code: string): string =>
      isLicenceCode(code) ? licence(code) : isPmoCode(code) ? t(`codes.${code}`) : code,
    field: (name: string) => named(`fields.${name}`, name),
    enumValue: (field: string, value: string) => named(`enumValues.${field}.${value}`, value),
    flag: (code: string) => named(`flags.${code}`, code),
    extra: (name: string) => named(`extra.${name}`, name),
    source: (kind: string) => named(`sources.${kind}`, kind),
    status: (status: string) => named(`statuses.${status}`, status),
    list: (items: readonly (string | number | null)[]) => items.join(t("listSeparator")),
    profile: (p: { key: string; source_report: string }) =>
      named(`profiles.${p.key}`, p.source_report),
  };
}

/** Like useErrorNotice, with every PMO code of a refused request said in words too. */
export function usePmoErrorNotice(): (error: unknown) => ErrorNotice {
  const toNotice = useErrorNotice();
  const t = useTranslations("pmo.codes");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) => {
      if (error instanceof ApiError && isPmoCode(error.code)) {
        return { text: latest.current(error.code), signInAgain: false };
      }
      return toNotice(error);
    },
    [toNotice],
  );
}
