"use client";

import { useTranslations } from "next-intl";

import { signInAgain } from "@/lib/api";

/** Restarts sign-in by hand, offered when an automatic redirect would loop. */
export function SignInAgainButton() {
  const t = useTranslations("documents.errors");
  return (
    <button
      type="button"
      onClick={() => signInAgain()}
      className="ms-2 font-medium underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis"
    >
      {t("signInAgain")}
    </button>
  );
}
