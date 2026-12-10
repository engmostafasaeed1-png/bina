"use client";

import { useTranslations } from "next-intl";

import { Launchpad } from "@/components/home/Launchpad";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useProjects } from "@/components/shell/useProjects";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Link } from "@/i18n/navigation";

/**
 * The launchpad (the modules, the job role that brings its modules first, and each module's
 * main functions), with the licence upload card for an admin whose company has no licence yet.
 */
export default function ModulesGate() {
  const t = useTranslations("licence.home");
  const { data: ent, error } = useEntitlements();
  const projects = useProjects();
  if (!ent && !error) return null;
  return (
    <Launchpad ent={ent} projects={projects ?? []}>
      {ent?.status === "none" && ent.is_admin && (
        <Card data-testid="upload-licence-card" className="max-w-xl space-y-3 p-6">
          <p className="text-sm">{t("uploadBody")}</p>
          <Link href="/admin/licence" className={buttonClass("brass")}>
            {t("upload")}
          </Link>
        </Card>
      )}
    </Launchpad>
  );
}
