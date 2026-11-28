"use client";

import { ProviderList } from "@/components/platform/ai/ProviderList";

/**
 * The Providers tab of the AI console: list, add, edit, test and delete providers, with their
 * accuracy results. The heading, the owner gate and the master switch are in the layout.
 */
export default function PlatformAiProvidersPage() {
  return <ProviderList />;
}
