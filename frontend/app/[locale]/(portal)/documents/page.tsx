import { getTranslations, setRequestLocale } from "next-intl/server";

export default async function DocumentsPage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("documents");
  return (
    <section className="rounded-sm bg-surface p-8">
      <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
      <p className="mt-2 text-muted">{t("body")}</p>
    </section>
  );
}
