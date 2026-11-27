"use client";

import { useLocale, useTranslations } from "next-intl";

import { licenceDate, type LicenceStatusView, type LicenceView } from "@/lib/licence-api";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="font-medium">{children}</dd>
    </div>
  );
}

/** The licence in force: who, which edition and seat mode, both calendars, and what comes next. */
export function LicenceSummary({ licence }: { licence: LicenceStatusView }) {
  const t = useTranslations("licence.admin");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const { current } = licence;
  const known = (group: string, key: string) =>
    t.has(`${group}.${key}`) ? t(`${group}.${key}`) : key;

  return (
    <section
      data-testid="licence-summary"
      aria-labelledby="licence-summary-title"
      className="space-y-4 rounded-sm bg-surface p-6"
    >
      <h2 id="licence-summary-title" className="font-display text-lg font-medium">
        {t("summary.title")}
      </h2>
      <p className="text-sm font-medium">
        {t(`status.${licence.status}`)}
        {licence.status === "active" && licence.days_left !== null && (
          <> · {t("summary.daysLeft", { n: licence.days_left })}</>
        )}
        {licence.status === "grace" && licence.grace_ends_on && (
          <>
            {" · "}
            {t("summary.grace")} {licenceDate(licence.grace_ends_on, locale)}
          </>
        )}
      </p>
      {licence.dev_licence && <p className="text-sm">{t("summary.dev")}</p>}
      {current ? (
        <dl className="grid gap-4 sm:grid-cols-2">
          <Fact label={t("summary.customer")}>{current.customer_name}</Fact>
          <Fact label={t("summary.edition")}>{known("editions", current.edition)}</Fact>
          <Fact label={t("summary.mode")}>{known("modes", current.seat_mode)}</Fact>
          <Fact label={t("summary.starts")}>{licenceDate(current.starts_on, locale)}</Fact>
          <Fact label={t("summary.ends")}>{licenceDate(current.ends_on, locale)}</Fact>
        </dl>
      ) : (
        <p className="text-sm text-muted">{t("summary.none")}</p>
      )}
      {licence.pending.map((p: LicenceView) => (
        <div
          key={p.licence_id}
          data-testid="licence-pending"
          className="space-y-1 border-s-4 border-s-lapis ps-3"
        >
          <p className="font-medium">{t("pending.title")}</p>
          <p className="text-sm">
            {t("pending.starts", { date: licenceDate(p.starts_on, locale) })} ·{" "}
            {t("pending.until", { date: licenceDate(p.ends_on, locale) })}
          </p>
        </div>
      ))}
    </section>
  );
}
