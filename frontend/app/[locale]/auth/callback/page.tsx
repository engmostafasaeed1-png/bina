"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect } from "react";

import { completeSignIn } from "@/lib/auth";

export default function AuthCallbackPage() {
  const t = useTranslations("auth");
  const locale = useLocale();
  useEffect(() => {
    completeSignIn().then(
      () => window.location.replace(`/${locale}/documents`),
      () => window.location.replace(`/${locale}`),
    );
  }, [locale]);
  return <p className="p-6">{t("signingIn")}</p>;
}
