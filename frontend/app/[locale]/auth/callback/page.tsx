"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect } from "react";

import { completeSignIn, resolveReturnPath } from "@/lib/auth";

export default function AuthCallbackPage() {
  const t = useTranslations("auth");
  const locale = useLocale();
  useEffect(() => {
    // completeSignIn is memoised, so React Strict Mode's double effect completes only once.
    completeSignIn().then(
      (user) => window.location.replace(resolveReturnPath(user?.state, locale)),
      () => window.location.replace(`/${locale}`),
    );
  }, [locale]);
  return <p className="p-6">{t("signingIn")}</p>;
}
