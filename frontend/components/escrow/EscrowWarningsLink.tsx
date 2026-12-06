"use client";

import { useTranslations } from "next-intl";
import { useContext, useEffect, useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { NOTICE } from "@/components/ui/notice";
import { Link } from "@/i18n/navigation";
import { isReadable } from "@/lib/entitlements";
import { escrowApi } from "@/lib/escrow-api";

import { escrowHref } from "./shared";

/**
 * On a project's Deadlines screen: "Escrow: n warnings", linking to the escrow overview, when
 * the project is the company's own as employer, escrow is readable and it has warnings. Nothing
 * otherwise, and nothing when the escrow cannot be read (the escrow screen says why).
 */
export function EscrowWarningsLink({ projectId }: { projectId: string }) {
  const t = useTranslations("escrow");
  const { data: ent } = useEntitlements();
  const role = useContext(PmoProjectContext)?.project?.contract_role;
  const shown = role === "employer" && isReadable(ent, "offplan_escrow");
  const [count, setCount] = useState(0);

  useEffect(() => {
    if (!shown) return;
    let cancelled = false;
    escrowApi
      .getEscrow(projectId)
      .then((v) => !cancelled && setCount(v.warnings.length))
      .catch(() => !cancelled && setCount(0));
    return () => {
      cancelled = true;
    };
  }, [projectId, shown]);

  if (!shown || count === 0) return null;
  return (
    <p className={NOTICE.warn}>
      <Link
        href={escrowHref(projectId, "overview")}
        data-testid="escrow-warnings-link"
        className="font-medium underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
      >
        {t("deadlinesLink", { n: count })}
      </Link>
    </p>
  );
}
