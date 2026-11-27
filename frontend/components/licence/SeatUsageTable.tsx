"use client";

import { useTranslations } from "next-intl";

import type { SeatsView } from "@/lib/licence-api";

/** Used over allowed, one row per module (or one pooled row); says so in words when over. */
export function SeatUsageTable({ seats }: { seats: SeatsView }) {
  const t = useTranslations("licence.admin");
  const name = (key: string) => (key === "pooled" ? t("pooledRow") : t(`modules.${key}`));
  return (
    <section
      data-testid="seat-usage"
      aria-labelledby="seat-usage-title"
      className="space-y-3 rounded-sm bg-surface p-6"
    >
      <h2 id="seat-usage-title" className="font-display text-lg font-medium">
        {t("usage.title")}
      </h2>
      {seats.usage.length === 0 ? (
        <p className="text-sm text-muted">{t("usage.empty")}</p>
      ) : (
        <table className="w-full text-start">
          <thead>
            <tr>
              <th scope="col" className="py-2 text-start font-medium">
                {t("usage.module")}
              </th>
              <th scope="col" className="py-2 text-start font-medium">
                {t("usage.used")}
              </th>
            </tr>
          </thead>
          <tbody>
            {seats.usage.map((u) => (
              <tr key={u.seat_key} className="border-t border-line">
                <td className="py-2">{name(u.seat_key)}</td>
                <td className="py-2">
                  <span dir="ltr">
                    {u.used} / {u.allowed}
                  </span>
                  {u.over_by > 0 && (
                    <span className="ms-3 font-medium text-on-red">
                      ⚠ {t("usage.overLimit", { n: u.over_by })}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {seats.usage.some((u) => u.over_by > 0) && (
        <p className="text-sm text-muted">{t("usage.overHint")}</p>
      )}
    </section>
  );
}
