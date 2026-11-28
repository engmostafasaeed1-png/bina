"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useProjects } from "@/components/shell/useProjects";
import { Link, useRouter } from "@/i18n/navigation";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { homeFor } from "@/lib/nav";

import DeadlinesPage from "./notices/page";
import PortfolioPage from "./portfolio/page";

const link = buttonClass("ghost");

/** The platform owner has no company to show: their home is the AI settings page. */
function PlatformHome() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/platform/ai");
  }, [router]);
  return null;
}

/**
 * The home screen (see `homeFor`): the platform owner's console; Portfolio for a company with a
 * project on the developer side; else Deadlines while the notices module is readable; otherwise
 * a Core landing page, so no one lands on a 403.
 */
export default function HomeGate() {
  const t = useTranslations("licence.home");
  const tn = useTranslations("nav");
  const tp = useTranslations("projects");
  const { data: ent, error } = useEntitlements();
  const projects = useProjects();
  // Before the first answer there is nothing to show; if it failed, the Core landing is safe.
  if (!ent && !error) return null;
  // The Portfolio test needs the project list; a failed list arrives as [] (today's rule).
  if (ent && !ent.is_platform_owner && projects === null) return null;
  const home = homeFor(ent, projects);
  if (home === "platform") return <PlatformHome />;
  if (home === "portfolio") return <PortfolioPage />;
  if (home === "deadlines") return <DeadlinesPage />;
  return (
    <section className="space-y-6">
      <PageHeader title={t("title")} sub={t("intro")} />
      {ent?.status === "none" && ent.is_admin && (
        <Card data-testid="upload-licence-card" className="max-w-xl space-y-3 p-6">
          <p className="text-sm">{t("uploadBody")}</p>
          <Link href="/admin/licence" className={buttonClass("brass")}>
            {t("upload")}
          </Link>
        </Card>
      )}
      <p className="flex flex-wrap gap-2">
        <Link href="/documents" className={link}>
          {tn("contracts")}
        </Link>
        <Link href="/projects" className={link}>
          {tp("title")}
        </Link>
      </p>
    </section>
  );
}
