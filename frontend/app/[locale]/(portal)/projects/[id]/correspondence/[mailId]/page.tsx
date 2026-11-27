"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { DualDate } from "@/components/pmo/DualDate";
import { MailOrgs, ReplyOverdue } from "@/components/pmo/MailList";
import { MailThread } from "@/components/pmo/MailThread";
import { usePmoErrorNotice, usePmoText } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import { pmoApi, replyOverdue, todayIso, type MailDetail } from "@/lib/pmo-api";

/** One mail: its fields, its PDFs (opening the document viewer) and its thread. */
export default function PmoMailPage({
  params,
}: {
  params: Promise<{ id: string; mailId: string }>;
}) {
  const { id: projectId, mailId } = use(params);
  const t = useTranslations("pmo.mail");
  const td = useTranslations("pmo.directions");
  const say = usePmoText();
  const toNotice = usePmoErrorNotice();
  const [mail, setMail] = useState<MailDetail | null>(null);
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

  const list = (items: string[]) => (items.length ? say.list(items) : null);
  const fields: [string, React.ReactNode][] = mail
    ? [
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
              {replyOverdue(mail, todayIso()) && <ReplyOverdue />}
            </span>
          ),
        ],
        ["inReplyTo", mail.in_reply_to],
        ["status", mail.status_raw],
      ]
    : [];

  return (
    <div className="space-y-4">
      <ToolHeader tool="correspondence" />
      <Link
        href={projectHref(projectId, "correspondence")}
        className="text-sm underline-offset-2 hover:underline"
      >
        {t("detail.back")}
      </Link>
      {error && <Notice notice={error} />}
      {otherProject && <Notice notice={{ text: t("detail.notFound"), signInAgain: false }} />}
      {!mail && !error && !otherProject && <p className="text-muted">{t("detail.loading")}</p>}
      {mail && (
        <>
          <header>
            <h2 className="font-display text-lg font-medium">
              <span dir="auto" className="tabular-nums">
                {mail.mail_number}
              </span>
              {" · "}
              <span dir="auto">{mail.subject ?? t("noSubject")}</span>
            </h2>
            <p className="text-sm text-muted">
              <MailOrgs mail={mail} />
            </p>
          </header>
          <dl className="grid gap-x-4 gap-y-2 rounded-sm bg-surface p-3 text-sm sm:grid-cols-[max-content_1fr]">
            {fields
              .filter(([, value]) => value !== null && value !== undefined && value !== "")
              .map(([name, value]) => (
                <div key={name} className="contents">
                  <dt className="text-muted">{t(`detail.fields.${name}`)}</dt>
                  <dd dir="auto">{value}</dd>
                </div>
              ))}
          </dl>
          <section className="space-y-2">
            <h2 className="font-display text-lg font-medium">{t("detail.attachments")}</h2>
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
          </section>
          <MailThread projectId={projectId} mailId={mail.id} thread={mail.thread} />
        </>
      )}
    </div>
  );
}
