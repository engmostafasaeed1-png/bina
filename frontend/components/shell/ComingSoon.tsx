import { useTranslations } from "next-intl";

import { HazardBand } from "./HazardBand";

export function ComingSoon() {
  const t = useTranslations("comingSoon");
  return (
    <div className="max-w-xl overflow-hidden rounded-sm bg-surface">
      <HazardBand height={6} />
      <div className="p-8">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="mt-2 text-muted">{t("body")}</p>
      </div>
    </div>
  );
}
