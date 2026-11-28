import { useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";

export function ComingSoon() {
  const t = useTranslations("comingSoon");
  return (
    <>
      <PageHeader title={t("title")} />
      <Card className="max-w-xl p-8">
        <p className="text-muted">{t("body")}</p>
      </Card>
    </>
  );
}
