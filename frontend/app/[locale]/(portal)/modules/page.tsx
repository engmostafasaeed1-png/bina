import { setRequestLocale } from "next-intl/server";

import ModulesGate from "./ModulesGate";

/** All modules: the launchpad of module tiles, job roles and each module's main functions. */
export default async function ModulesPage({ params }: { params: Promise<{ locale: string }> }) {
  setRequestLocale((await params).locale);
  return <ModulesGate />;
}
