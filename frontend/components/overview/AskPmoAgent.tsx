"use client";

import { Sparkles } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { PmoAgentPanel } from "@/components/pmo-agent/PmoAgentPanel";
import { buttonClass } from "@/components/ui/Button";
import { isReadable } from "@/lib/entitlements";

/**
 * The button that opens the PMO assistant about this project (or, with no `projectId`, about
 * the portfolio). It shows only while the PMO module is readable for the company: the same rule
 * that shows the PMO tiles.
 */
export function AskPmoAgent({ projectId }: { projectId: string | null }) {
  const t = useTranslations("pmoAgent");
  const { data: ent } = useEntitlements();
  const [open, setOpen] = useState(false);
  if (!isReadable(ent, "pmo")) return null;
  return (
    <>
      <button
        type="button"
        className={buttonClass("ghost")}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <Sparkles aria-hidden="true" className="size-4" />
        {t("ask")}
      </button>
      <PmoAgentPanel projectId={projectId} open={open} onClose={() => setOpen(false)} />
    </>
  );
}
