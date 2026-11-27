"use client";

import { useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import type { MailDetail } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";

type ThreadItem = MailDetail["thread"][number];

/** The thread oldest first (the API sends it so; a stable sort keeps same-day order). */
export function inSentOrder(thread: readonly ThreadItem[]): ThreadItem[] {
  return [...thread].sort((a, b) => a.sent_on.localeCompare(b.sent_on));
}

/** The mails of one thread in the order they were sent; the open mail is marked, not linked. */
export function MailThread({
  projectId,
  mailId,
  thread,
}: {
  projectId: string;
  mailId: string;
  thread: readonly ThreadItem[];
}) {
  const t = useTranslations("pmo.mail.detail");
  const td = useTranslations("pmo.directions");
  const noSubject = useTranslations("pmo.mail")("noSubject");
  return (
    <section className="space-y-2">
      <h3 className="font-display font-semibold">{t("thread")}</h3>
      <p className="text-sm text-muted">{t("threadIntro")}</p>
      <ol className="space-y-2" data-testid="mail-thread">
        {inSentOrder(thread).map((m) => {
          const current = m.id === mailId;
          return (
            <Card
              as="li"
              key={m.id}
              data-testid="thread-item"
              aria-current={current ? "true" : undefined}
              className={`border-s-4 p-2 text-sm ${current ? "border-s-lapis" : "border-s-line"}`}
            >
              <p className="flex flex-wrap items-center gap-2">
                {current ? (
                  <span className="font-medium tabular-nums" dir="auto">
                    {m.mail_number}
                  </span>
                ) : (
                  <Link
                    href={`${projectHref(projectId, "correspondence")}/${encodeURIComponent(m.id)}`}
                    className="font-medium tabular-nums underline underline-offset-2"
                    dir="auto"
                  >
                    {m.mail_number}
                  </Link>
                )}
                {current && <span className="text-xs text-muted">({t("thisMail")})</span>}
                <span className="text-xs text-muted">{td(m.direction)}</span>
                <span className="text-xs text-muted">
                  <DualDate value={m.sent_on} />
                </span>
              </p>
              <p dir="auto">{m.subject ?? noSubject}</p>
            </Card>
          );
        })}
      </ol>
    </section>
  );
}
