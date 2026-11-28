import { EntitlementsProvider } from "@/components/licence/EntitlementsProvider";
import { AuthGuard } from "@/components/shell/AuthGuard";
import { PortalShell } from "@/components/shell/PortalShell";

export default function PortalLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGuard>
      <EntitlementsProvider>
        <PortalShell>{children}</PortalShell>
      </EntitlementsProvider>
    </AuthGuard>
  );
}
