"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Card } from "@/components/ui/Card";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { pmoApi, replyOverdue, todayIso, type MailDetail as Mail } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { MailOrgs, ReplyOverdue, useMailName } from "./MailList";
import { MailThread } from "./MailThread";
import { usePmoErrorNotice, usePmoText } from "./reasonText";
import { Notice } from "./ui";

/**
 * One mail beside the register: its number and subject, its fields, its PDFs (opening the
 * document viewer) and its thread. A mail of another project is not shown under this one.
 */
export function MailDetail({ projectId, mailId }: { projectId: string; mailId: string }) {
  const t = useTranslations("pmo.mail");
  const td = useTranslations("pmo.directions");
  const say = usePmoText();
  const name = useMailName();
  const toNotice = usePmoErrorNotice();
  const [mail, setMail] = useState<Mail | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [otherProject, setOtherProject] = useState(false);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .getMail(mailId)
      .then((m) => {
        if (cancelled) return;
        // A mail of another project opened under this one's address is not shown here.
        // UUIDs compare without regard to case. Each mail opened sets both, so a notice from
        // the last mail never stays on the next one.
        const ours = m.project_id.toLowerCase() === projectId.toLowerCase();
        setMail(ours ? m : null);
        setOtherProject(!ours);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [mailId, projectId, toNotice]);

  if (error) return <Notice notice={error} />;
  if (otherProject) return <Notice notice={{ text: t("detail.notFound"), signInAgain: false }} />;
  if (!mail) {
    return (
      <Card className="p-5">
        <p role="status" className="sr-only">
          {t("detail.loading")}
        </p>
        <Skeleton lines={4} />
      </Card>
    );
  }

  const list = (items: string[]) => (items.length ? say.list(items) : null);
  const overdue = replyOverdue(mail, todayIso());
  const fields: [string, React.ReactNode][] = [
    ["category", say.enumValue("mail_type", mail.category)],
    ["mailType", mail.mail_type_raw],
    ["direction", td(mail.direction)],
    ["from", [mail.from_user, mail.from_org].filter(Boolean).join(" · ") || null],
    ["to", [list(mail.to_users), list(mail.to_orgs)].filter(Boolean).join(" · ") || null],
    ["cc", list(mail.cc)],
    ["sent", <DualDate key="sent" value={mail.sent_on} />],
    [
      "replyBy",
      mail.response_required_by && (
        <span key="reply" className="flex flex-wrap items-center gap-2">
          <DualDate value={mail.response_required_by} />
          {overdue && <ReplyOverdue />}
        </span>
      ),
    ],
    ["inReplyTo", mail.in_reply_to],
    ["status", mail.status_raw],
  ];

  return (
    <div className="flex flex-col gap-4" data-testid="mail-detail">
      <DetailHeader
        title={<span dir="auto">{name(mail)}</span>}
        titleText={name(mail)}
        pills={
          <>
            <Pill tone="lapis">{say.enumValue("mail_type", mail.category)}</Pill>
            <Pill tone="grey">{td(mail.direction)}</Pill>
          </>
        }
        meta={<MailOrgs mail={mail} />}
      />
      <Card className="p-5">
        <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[max-content_1fr]">
          {fields
            .filter(([, value]) => value !== null && value !== undefined && value !== "")
            .map(([field, value]) => (
              <div key={field} className="contents">
                <dt className="text-muted">{t(`detail.fields.${field}`)}</dt>
                <dd dir="auto">{value}</dd>
              </div>
            ))}
        </dl>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="space-y-2 p-5">
          <h3 className="font-display font-semibold">{t("detail.attachments")}</h3>
          {mail.attachments.length === 0 ? (
            <p className="text-sm text-muted">{t("detail.noAttachments")}</p>
          ) : (
            <ul className="space-y-1 text-sm" data-testid="mail-attachments">
              {mail.attachments.map((a) => (
                <li key={a.document_id}>
                  <Link
                    href={`/documents/${encodeURIComponent(a.document_id)}`}
                    className="underline underline-offset-2"
                    dir="auto"
                  >
                    {a.title}
                  </Link>{" "}
                  <span className="text-xs text-muted" dir="auto">
                    {a.filename}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card className="p-5">
          <MailThread projectId={projectId} mailId={mail.id} thread={mail.thread} />
        </Card>
      </div>
    </div>
  );
}
