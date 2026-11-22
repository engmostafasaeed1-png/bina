import { setRequestLocale } from "next-intl/server";

import { ComingSoon } from "@/components/shell/ComingSoon";

export default async function OverviewPage({ params }: { params: Promise<{ locale: string }> }) {
  setRequestLocale((await params).locale);
  return <ComingSoon />;
}
