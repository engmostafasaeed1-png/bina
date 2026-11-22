"use client";

import { useLocale } from "next-intl";
import { useEffect, useState } from "react";

import { usePathname } from "@/i18n/navigation";
import { hasSession, signIn } from "@/lib/auth";
import { guardDecision, isAuthDisabled } from "@/lib/guard";

/** Renders nothing until a valid session exists; otherwise starts the Keycloak redirect. */
export function AuthGuard({ children }: { children: React.ReactNode }) {
  const locale = useLocale();
  const pathname = usePathname();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const disabled = isAuthDisabled();
      const session = disabled ? false : await hasSession();
      if (cancelled) return;
      if (guardDecision({ disabled, hasSession: session }) === "render") setReady(true);
      else await signIn({ locale, returnTo: pathname });
    })();
    return () => {
      cancelled = true;
    };
  }, [locale, pathname]);

  return ready ? <>{children}</> : null;
}
