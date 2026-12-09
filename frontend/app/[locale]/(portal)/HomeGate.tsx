"use client";

import { useEffect } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useProjects } from "@/components/shell/useProjects";
import { useRouter } from "@/i18n/navigation";
import { homeFor } from "@/lib/nav";

const HOME_PATH = {
  platform: "/platform/ai",
  portfolio: "/portfolio",
  deadlines: "/notices",
  core: "/modules",
} as const;

/**
 * The home address opens on the user's work, not on a menu: the Portfolio (what needs
 * attention across the company's projects) for a company with a project it runs as employer,
 * else Deadlines, else All modules; the platform owner gets the platform console.
 */
export default function HomeGate() {
  const router = useRouter();
  const { data: ent, error } = useEntitlements();
  const projects = useProjects();
  // Entitlements failed: All modules is safe. Else wait for the project list, which decides.
  const target = error
    ? HOME_PATH.core
    : ent && (ent.is_platform_owner || projects !== null)
      ? HOME_PATH[homeFor(ent, projects)]
      : null;
  useEffect(() => {
    if (target) router.replace(target);
  }, [router, target]);
  return null;
}
