"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

import { Launchpad } from "@/components/home/Launchpad";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useProjects } from "@/components/shell/useProjects";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Link, useRouter } from "@/i18n/navigation";

/** The platform owner has no company to show: their home is the AI settings page. */
function PlatformHome() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/platform/ai");
  }, [router]);
  return null;
}

/**
 * The home screen: the platform owner's console; for everyone else the launchpad (the modules,
 * the job role that brings its modules first, and each module's main functions), with the
 * licence upload card for an admin whose company has no licence yet.
 */
export default function HomeGate() {
  const t = useTranslations("licence.home");
  const { data: ent, error } = useEntitlements();
  const projects = useProjects();
  // Before the first answer there is nothing to show; if it failed, the launchpad is safe.
  if (!ent && !error) return null;
  if (ent?.is_platform_owner) return <PlatformHome />;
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
