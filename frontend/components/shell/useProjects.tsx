"use client";

import { createContext, useContext, useEffect, useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { cached, CACHE_KEYS, subscribe } from "@/lib/cache";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";

/** Null until the list arrives; [] for the platform owner and when the call failed. */
const ProjectsContext = createContext<PmoProjectView[] | null>(null);

/**
 * The company's projects for the shell (menu, trail, jump box): asked for once per page load
 * (and again when a write changes the list), after the entitlements say who the user is. The
 * answer is kept for 30 seconds in the response cache. The platform owner has no company: no
 * call.
 */
export function ProjectsProvider({ children }: { children: React.ReactNode }) {
  const { data: ent } = useEntitlements();
  const [projects, setProjects] = useState<PmoProjectView[] | null>(null);
  const known = ent !== null;
  const owner = ent?.is_platform_owner === true;

  useEffect(() => {
    if (!known) return;
    if (owner) {
      setProjects([]);
      return;
    }
    let cancelled = false;
    const load = () =>
      cached(CACHE_KEYS.projects, () => pmoApi.listProjects())
        .then((list) => !cancelled && setProjects(list))
        .catch(() => !cancelled && setProjects((now) => now ?? [])); // the page shows errors, not the shell
    void load();
    // A project was created or changed: the menu shows the new list.
    const stop = subscribe((prefix) => {
      if (CACHE_KEYS.projects.startsWith(prefix)) {
        void load();
      }
    });
    return () => {
      cancelled = true;
      stop();
    };
  }, [known, owner]);

  return <ProjectsContext.Provider value={projects}>{children}</ProjectsContext.Provider>;
}

export function useProjects(): PmoProjectView[] | null {
  return useContext(ProjectsContext);
}
