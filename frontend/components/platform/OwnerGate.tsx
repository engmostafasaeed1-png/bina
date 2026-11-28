"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";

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
      <code dir="ltr" className="rounded-sm bg-concrete px-2 py-1 font-mono text-xs break-all">
        {command}
      </code>
      <button
        type="button"
        onClick={() => void copy()}
        className="rounded-sm border border-line px-2 py-0.5 text-xs hover:border-ink focus-visible:outline-2 focus-visible:outline-steel"
      >
        {copied ? t("copied") : t("copy")}
      </button>
    </span>
  );
}
