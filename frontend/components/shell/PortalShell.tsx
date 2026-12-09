"use client";

import { Suspense } from "react";

import { LicenceBanner } from "@/components/licence/LicenceBanner";

import { NavigationWatcher } from "./NavigationWatcher";
import { SideMenu } from "./SideMenu";
import { TopBar } from "./TopBar";
import { Trail } from "./Trail";
import { ProjectsProvider } from "./useProjects";

/**
 * The portal frame: side menu beside a column of top bar, trail, licence banner and the page.
 * Below 768 px the column's parts join the outer column (`contents`) so the menu, then a
 * strip, sits between the top bar and the trail.
 */
export function PortalShell({ children }: { children: React.ReactNode }) {
  return (
    <ProjectsProvider>
      <Suspense fallback={null}>
        <NavigationWatcher />
      </Suspense>
      <div className="flex min-h-dvh flex-col bg-page md:flex-row">
        <div className="order-2 md:order-none md:shrink-0 print:hidden">
          <SideMenu />
        </div>
        <div className="contents md:flex md:min-w-0 md:flex-1 md:flex-col">
          <div className="order-1 print:hidden">
            <TopBar />
          </div>
          <div className="order-3 flex min-w-0 flex-1 flex-col">
            <div className="print:hidden">
              <Trail />
              <LicenceBanner />
            </div>
            <main className="flex-1" style={{ viewTransitionName: "content" }}>
              <div className="mx-auto w-full max-w-[1400px] p-4 md:p-8">{children}</div>
            </main>
          </div>
        </div>
      </div>
    </ProjectsProvider>
  );
}
