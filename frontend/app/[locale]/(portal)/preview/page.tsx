"use client";

import { useLocale, useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { ComingSoon } from "@/components/shell/ComingSoon";

/**
 * "Coming next": the analytics, predictions and models pages of the HTML demo, shown to admins
 * only, on sample data. The banner lives outside the frame, so it stays on screen however far
 * the preview scrolls. The frame is sandboxed and loads a static file from /preview (no network).
 */
export default function PreviewPage() {
  const { data: ent, error } = useEntitlements();
  if (!ent && !error) return null; // nothing to decide on before the first answer
  if (!ent?.is_admin) return <ComingSoon />;
  return <AdminPreview />;
}

function AdminPreview() {
  const t = useTranslations("preview");
  const locale = useLocale() === "ar" ? "ar" : "en";
  return (
    <section data-testid="preview" className="flex flex-col gap-4">
      <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
      <p
        role="note"
        data-testid="preview-banner"
        className="sticky top-0 z-10 rounded-sm border border-line border-s-4 border-s-safety bg-surface px-4 py-2 text-sm font-medium"
      >
        {t("banner")}
      </p>
      <iframe
        title={t("frameTitle")}
        src={`/preview/index.html?lang=${locale}&framed=1`}
        sandbox="allow-scripts"
        className="h-[calc(100dvh-16rem)] min-h-[560px] w-full rounded-sm border border-line bg-surface"
      />
    </section>
  );
}
