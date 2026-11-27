"use client";

import { useLocale, useTranslations } from "next-intl";

import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { replyOverdue, type MailView } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { usePmoText } from "./reasonText";
import { cell } from "./ui";

/** "Overdue: no reply yet", in words with an icon (never colour alone). */
export function ReplyOverdue() {
  const t = useTranslations("pmo.mail");
  return (
    <span
      data-testid="reply-overdue"
      className="inline-flex items-center gap-1 rounded-sm border border-coral px-1.5 py-0.5 text-xs font-medium text-on-red"
    >
      <span aria-hidden="true">⛔</span>
      {t("overdue")}
    </span>
  );
}

/** "From org → To org, Other org" (the arrow follows the reading direction). */
export function MailOrgs({ mail }: { mail: MailView }) {
  const t = useTranslations("pmo.mail");
  const say = usePmoText();
  return (
    <span>
      <span dir="auto">{mail.from_org ?? "—"}</span> {t("arrow")}{" "}
      <span dir="auto">{mail.to_orgs.length ? say.list(mail.to_orgs) : "—"}</span>
    </span>
  );
}

/**
 * One page of the mail register: number (opens the mail), subject, from and to organisations,
 * sent date, reply-by date (with "Overdue" in words when it has passed and nothing in the
 * thread answers), and the number of attachments.
 */
export function MailList({
  projectId,
  mails,
  today,
}: {
  projectId: string;
  mails: readonly MailView[];
  /** The user's day, `YYYY-MM-DD`. */
  today: string;
}) {
  const t = useTranslations("pmo.mail");
  const rtl = useLocale() === "ar";
  const columns = ["number", "subject", "orgs", "sent", "replyBy", "attachments"] as const;
  if (mails.length === 0) return <p className="text-muted">{t("empty")}</p>;
  return (
    <div
      className="overflow-x-auto rounded-sm bg-surface"
      dir={rtl ? "rtl" : "ltr"}
      data-testid="mail-list"
    >
      <table className="w-full text-start text-sm">
        <thead>
          <tr className="border-b border-line text-muted">
            {columns.map((c) => (
              <th key={c} scope="col" className={`${cell} font-medium`}>
                {t(`columns.${c}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {mails.map((m) => (
            <tr key={m.id} data-testid="mail-row" className="border-b border-line last:border-b-0">
              <td className={`${cell} tabular-nums`}>
                <Link
                  href={`${projectHref(projectId, "correspondence")}/${encodeURIComponent(m.id)}`}
                  className="underline underline-offset-2"
                  dir="auto"
                >
                  {m.mail_number}
                </Link>
              </td>
              <td className={cell} dir="auto">
                {m.subject ?? <span className="text-muted">{t("noSubject")}</span>}
              </td>
              <td className={cell}>
                <MailOrgs mail={m} />
              </td>
              <td className={cell}>
                <DualDate value={m.sent_on} />
              </td>
              <td className={cell}>
                <p>
                  <DualDate value={m.response_required_by} />
                </p>
                {replyOverdue(m, today) && <ReplyOverdue />}
              </td>
              <td className={`${cell} tabular-nums`}>{m.attachment_count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
