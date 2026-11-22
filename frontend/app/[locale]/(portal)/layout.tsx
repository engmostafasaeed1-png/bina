import { AuthGuard } from "@/components/shell/AuthGuard";
import { HazardBand } from "@/components/shell/HazardBand";
import { SidebarNav } from "@/components/shell/SidebarNav";
import { TopBar } from "@/components/shell/TopBar";

export default function PortalLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGuard>
      <div className="flex min-h-dvh flex-col">
        <TopBar />
        <HazardBand height={6} />
        <div className="flex flex-1">
          <SidebarNav />
          <main className="flex-1 bg-concrete p-6">{children}</main>
        </div>
      </div>
    </AuthGuard>
  );
}
