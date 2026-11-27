"use client";

import { useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import {
  noticesApi,
  useEventError,
  type ContractView,
  type LetterFiledView,
  type ReadingStatus,
} from "@/lib/notices-api";

import { field } from "./EventReview";

type Props = {
  projectId: string;
  /** The project's contracts; the letter goes to the main contract unless another is chosen. */
  contracts: ContractView[];
  onUploaded: (filed: LetterFiledView) => void;
};

const MAX_TITLE = 200;

const STATUS_CLASS: Record<ReadingStatus, string> = {
  queued: "border-line text-muted",
  reading: "border-line text-muted",
  done: "border-green text-on-green",
  failed: "border-coral text-on-red",
};

/** A letter's reading status in words. */
export function LetterStatusBadge({ status }: { status: ReadingStatus }) {
  const t = useTranslations("letters.statuses");
  return (
    <span className={`rounded-sm border px-1.5 py-0.5 text-xs ${STATUS_CLASS[status]}`}>
      {t(status)}
    </span>
  );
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
    <form
      onSubmit={(e) => void submit(e)}
      className="flex flex-wrap items-end gap-3 rounded-sm bg-surface p-4"
    >
      <h2 className="w-full font-display text-lg font-medium">{t("title")}</h2>
      <label htmlFor={`${formId}-file`} className="flex flex-col gap-1 text-xs text-muted">
        {t("file")}
        <input
          id={`${formId}-file`}
          ref={fileRef}
          type="file"
          accept="application/pdf,.pdf"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="text-sm text-text file:me-2 file:rounded-sm file:border file:border-line file:bg-surface file:px-2 file:py-1"
        />
      </label>
      <label htmlFor={`${formId}-title`} className="flex flex-col gap-1 text-xs text-muted">
        {t("name")}
        <input
          id={`${formId}-title`}
          dir="auto"
          maxLength={MAX_TITLE}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className={field}
        />
      </label>
      {contracts.length > 1 && (
        <label htmlFor={`${formId}-contract`} className="flex flex-col gap-1 text-xs text-muted">
          {t("contract")}
          <select
            id={`${formId}-contract`}
            value={contractId}
            onChange={(e) => setContractId(e.target.value)}
            className={field}
          >
            {contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.is_main ? t("main", { title: c.title }) : c.title}
              </option>
            ))}
          </select>
        </label>
      )}
      <button
        type="submit"
        disabled={!file || busy}
        className="rounded-sm bg-lapis px-4 py-2 text-sm font-medium text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:cursor-not-allowed disabled:opacity-50"
      >
        {busy ? t("uploading") : t("submit")}
      </button>
      {error && (
        <p
          role="alert"
          dir="auto"
          className="w-full rounded-sm border-s-4 border-s-coral bg-surface p-3 text-sm"
        >
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
          {error.registerOf && (
            <>
              {" "}
              <Link
                href={`/contracts/${error.registerOf}/register`}
                className="text-lapis underline underline-offset-2"
              >
                {t("openRegister")}
              </Link>
            </>
          )}
        </p>
      )}
    </form>
  );
}
