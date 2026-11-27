"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { Button } from "@/components/ui/Button";

/**
 * Renders the platform console only for the platform owner. Anyone else gets one sentence and
 * no API call (the routes would answer 403). Nothing shows before the entitlements answer.
 */
export function OwnerGate({ children }: { children: React.ReactNode }) {
  const t = useTranslations("platform");
  const { data: ent, error } = useEntitlements();
  if (!ent && !error) return null;
  if (!ent?.is_platform_owner) return <p className="text-muted">{t("ownerOnly")}</p>;
  return <>{children}</>;
}

/** A command to run, shown as code (always left to right) with a Copy button. */
export function CopyCommand({ command }: { command: string }) {
  const t = useTranslations("platform.companies");
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
    } catch {
      setCopied(false); // no clipboard (an insecure origin): the command stays selectable
    }
  };
  return (
    <span className="flex flex-wrap items-center gap-2">
      <code
        dir="ltr"
        className="rounded-[var(--radius-ctl)] bg-surface-2 px-2 py-1 font-mono text-xs break-all"
      >
        {command}
      </code>
      <Button kind="ghost" onClick={() => void copy()} className="text-sm">
        {copied ? t("copied") : t("copy")}
      </Button>
    </span>
  );
}
