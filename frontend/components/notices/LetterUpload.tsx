"use client";

import { useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { registerHref } from "@/lib/nav";
import {
  noticesApi,
  useEventError,
  type ContractView,
  type LetterFiledView,
  type ReadingStatus,
} from "@/lib/notices-api";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import type { Tone } from "@/lib/status";

type Props = {
  projectId: string;
  /** The project's contracts; the letter goes to the main contract unless another is chosen. */
  contracts: ContractView[];
  onUploaded: (filed: LetterFiledView) => void;
};

const MAX_TITLE = 200;

const STATUS_TONE: Record<ReadingStatus, Tone> = {
  queued: "grey",
  reading: "lapis",
  done: "green",
  failed: "red",
};

/** A letter's reading status in words. */
export function LetterStatusBadge({ status }: { status: ReadingStatus }) {
  const t = useTranslations("letters.statuses");
  return <Pill tone={STATUS_TONE[status]}>{t(status)}</Pill>;
}

/** Uploads a project letter (PDF) to be read for possible events. */
export function LetterUpload({ projectId, contracts, onUploaded }: Props) {
  const t = useTranslations("letters.upload");
  const toNotice = useEventError();
  const formId = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const main = contracts.find((c) => c.is_main) ?? contracts[0];
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [contractId, setContractId] = useState(main?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<(ErrorNotice & { registerOf?: string }) | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const filed = await noticesApi.uploadLetter(
        projectId,
        file,
        title.trim() || null,
        contractId || null, // none: the backend files it to the main contract
      );
      setFile(null);
      setTitle("");
      if (fileRef.current) fileRef.current.value = "";
      onUploaded(filed);
    } catch (err) {
      const blocked = err instanceof ApiError && err.code === "register_not_confirmed";
      setError({ ...toNotice(err), registerOf: blocked ? contractId : undefined });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="p-4">
      <form onSubmit={(e) => void submit(e)} className="flex flex-wrap items-end gap-3">
        <h2 className="w-full font-display text-lg font-semibold">{t("title")}</h2>
        <Field
          id={`${formId}-file`}
          ref={fileRef}
          type="file"
          label={t("file")}
          accept="application/pdf,.pdf"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="py-2 text-sm"
          wrapperClassName="min-w-56 flex-1"
        />
        <Field
          id={`${formId}-title`}
          label={t("name")}
          dir="auto"
          maxLength={MAX_TITLE}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          wrapperClassName="min-w-56 flex-1"
        />
        {contracts.length > 1 && (
          <Field
            as="select"
            id={`${formId}-contract`}
            label={t("contract")}
            value={contractId}
            onChange={(e) => setContractId(e.target.value)}
            wrapperClassName="min-w-56 flex-1"
          >
            {contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.is_main ? t("main", { title: c.title }) : c.title}
              </option>
            ))}
          </Field>
        )}
        <Button kind="brass" type="submit" disabled={!file || busy}>
          {busy ? t("uploading") : t("submit")}
        </Button>
        {error && (
          <p role="alert" dir="auto" className={`w-full ${NOTICE.error}`}>
            {error.text}
            {error.signInAgain && <SignInAgainButton />}
            {error.registerOf && (
              <>
                {" "}
                <Link
                  href={registerHref(projectId, error.registerOf)}
                  className="font-medium underline underline-offset-2"
                >
                  {t("openRegister")}
                </Link>
              </>
            )}
          </p>
        )}
      </form>
    </Card>
  );
}
