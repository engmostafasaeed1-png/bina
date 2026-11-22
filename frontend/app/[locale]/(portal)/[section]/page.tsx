import { notFound } from "next/navigation";
import { setRequestLocale } from "next-intl/server";

import { ComingSoon } from "@/components/shell/ComingSoon";
import { routing } from "@/i18n/routing";
import { COMING_SOON_SLUGS } from "@/lib/nav";

export const dynamicParams = false;

export function generateStaticParams() {
  return routing.locales.flatMap((locale) =>
    COMING_SOON_SLUGS.map((section) => ({ locale, section })),
  );
}

export default async function SectionPage({
  params,
}: {
  params: Promise<{ locale: string; section: string }>;
}) {
  const { locale, section } = await params;
  if (!COMING_SOON_SLUGS.includes(section)) notFound();
  setRequestLocale(locale);
  return <ComingSoon />;
}
