"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { useEffect } from "react";

import { navigationRendered } from "@/components/ui/NavLink";

/**
 * Renders nothing: tells the view transition in progress (components/ui/NavLink.tsx) that the
 * address has changed and the new screen has rendered. Mounted once in the portal shell, so the
 * links themselves do not follow the address.
 */
export function NavigationWatcher() {
  const pathname = usePathname();
  const search = useSearchParams()?.toString() ?? "";
  useEffect(() => {
    navigationRendered();
  }, [pathname, search]);
  return null;
}
