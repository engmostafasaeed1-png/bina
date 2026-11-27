"use client";

import { Paperclip } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { ListCard } from "@/components/ui/ListCard";
import { matchesSearch } from "@/components/ui/ListSearch";
import { replyOverdue, type MailView } from "@/lib/pmo-api";

import { dualDateText, DualDate } from "./DualDate";
import { usePmoText } from "./reasonText";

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

/** "PRJ-COR-0001 · Access to level 3": the mail's number and subject. */
export function useMailName(): (mail: MailView) => string {
  const t = useTranslations("pmo.mail");
  return (mail) => `${mail.mail_number} · ${mail.subject ?? t("noSubject")}`;
}

/**
 * One page of the mail register as selectable cards, newest first as the API sends them: number
 * and subject (opening the mail), from and to organisations, sent date, reply-by date (with
 * "Overdue" in words when it has passed and nothing in the thread answers), and the number of
 * attachments. `search` keeps the cards whose words match.
 */
export function MailList({
  mails,
  today,
  selectedId,
  selectedWide = false,
  search,
  hrefFor,
}: {
  mails: readonly MailView[];
  /** The user's day, `YYYY-MM-DD`. */
  today: string;
  selectedId: string | null;
  /** The selection is the default first one, shown beside the list on wide screens only. */
  selectedWide?: boolean;
  search: string;
  hrefFor: (id: string) => string;
}) {
  const t = useTranslations("pmo.mail");
  const tl = useTranslations("listDetail");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const say = usePmoText();
  const name = useMailName();
  const shown = mails.filter((m) =>
    matchesSearch(
      search,
      name(m),
      m.from_org,
      say.list(m.to_orgs),
      dualDateText(m.sent_on, locale),
      replyOverdue(m, today) ? t("overdue") : null,
    ),
  );
  if (shown.length === 0) return <p className="text-sm text-muted">{tl("noMatches")}</p>;
  return (
    <ul
      className="flex flex-col gap-2"
      dir={locale === "ar" ? "rtl" : "ltr"}
      data-testid="mail-list"
    >
      {shown.map((m) => (
        <ListCard
          key={m.id}
          testId="mail-row"
          href={hrefFor(m.id)}
          selected={m.id === selectedId && (selectedWide ? "wide" : true)}
          title={name(m)}
          sub={
            <>
              <MailOrgs mail={m} /> · <DualDate value={m.sent_on} />
            </>
          }
          trailing={
            m.attachment_count > 0 ? (
              <span
                data-testid="attachment-count"
                title={t("columns.attachments")}
                className="inline-flex items-center gap-1 text-xs text-muted tabular-nums"
              >
                <Paperclip aria-hidden="true" className="size-3.5" />
                <span className="sr-only">{t("columns.attachments")}: </span>
                {m.attachment_count}
              </span>
            ) : null
          }
        >
          {m.response_required_by && (
            <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
              <span>
                {t("columns.replyBy")}: <DualDate value={m.response_required_by} />
              </span>
              {replyOverdue(m, today) && <ReplyOverdue />}
            </span>
          )}
        </ListCard>
      ))}
    </ul>
  );
}
