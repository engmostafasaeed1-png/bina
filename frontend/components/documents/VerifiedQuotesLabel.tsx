"use client";

import { useTranslations } from "next-intl";

import { Pill } from "@/components/ui/Pill";
import type { AiVerification } from "@/lib/api";

type Props = {
  /** How the citations were checked; only "quotes" (quote-and-verify) shows the label. */
  verification: AiVerification | null | undefined;
  /** The provider's display name, as the backend gives it; nothing else about it is shown. */
  provider: string | null | undefined;
};

/**
 * "Verified quotes · <provider>": where an answer, a reading or a draft came from, when its
 * citations were checked by finding each quote in the page text. The caller renders it only
 * for a row in its success state; an answer the provider cited itself ("native") shows nothing.
 */
export function VerifiedQuotesLabel({ verification, provider }: Props) {
  const t = useTranslations("ask");
  if (verification !== "quotes") return null;
  return (
    <Pill tone="grey" data-testid="verified-quotes">
      <span dir="auto">
        {provider
          ? t.rich("verifiedQuotesFrom", {
              provider,
              name: (chunks) => <bdi>{chunks}</bdi>,
            })
          : t("verifiedQuotes")}
      </span>
    </Pill>
  );
}
