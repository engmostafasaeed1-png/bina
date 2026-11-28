"use client";

import { useLocale, useTranslations } from "next-intl";

import { licenceDate, formatUploadDay, type LicenceView } from "@/lib/licence-api";

/** Earlier licences, newest first (the backend sends them in that order). */
export function LicenceHistory({ history }: { history: LicenceView[] }) {
  const t = useTranslations("licence.admin.history");
  const locale = useLocale() === "ar" ? "ar" : "en";
  return (
    <section
      data-testid="licence-history"
      aria-labelledby="licence-history-title"
      className="space-y-3 rounded-sm bg-surface p-6"
    >
      <h2 id="licence-history-title" className="font-display text-lg font-medium">
        {t("title")}
      </h2>
      {history.length === 0 ? (
        <p className="text-sm text-muted">{t("empty")}</p>
      ) : (
        <table className="w-full text-start">
          <thead>
            <tr>
              {(["licence", "period", "accepted"] as const).map((c) => (
                <th key={c} scope="col" className="py-2 text-start font-medium">
                  {t(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {history.map((h) => (
              <tr key={h.licence_id} className="border-t border-line">
                <td className="py-2" dir="ltr">
                  {h.licence_id}
                </td>
                <td className="py-2">
                  {licenceDate(h.starts_on, locale)} – {licenceDate(h.ends_on, locale)}
                </td>
                <td className="py-2">{formatUploadDay(h.accepted_at, locale)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
