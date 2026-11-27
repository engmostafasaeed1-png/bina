"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useProjects } from "@/components/shell/useProjects";
import { Link, useRouter } from "@/i18n/navigation";
import { homeFor } from "@/lib/nav";

import DeadlinesPage from "./notices/page";
import PortfolioPage from "./portfolio/page";

const link =
  "rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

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
      <header className="space-y-1">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="text-sm text-muted">{t("intro")}</p>
      </header>
      {ent?.status === "none" && ent.is_admin && (
        <div
          data-testid="upload-licence-card"
          className="max-w-xl space-y-3 rounded-sm bg-surface p-6"
        >
          <p className="text-sm">{t("uploadBody")}</p>
          <Link
            href="/admin/licence"
            className="inline-block rounded-sm bg-lapis px-4 py-2 text-sm font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
          >
            {t("upload")}
          </Link>
        </div>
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
