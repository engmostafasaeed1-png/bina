"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ContractRegister } from "@/components/notices/ContractRegister";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { noticesApi, useNoticeError, type ContractView } from "@/lib/notices-api";

const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-lapis";

/**
 * The Register tab of the Contract screen: the register of the project's contract. With more
 * than one contract a picker chooses which (the main contract first); with none, a sentence.
 */
export function ProjectRegisterTab({ projectId }: { projectId: string }) {
  const t = useTranslations("contract");
  const toNotice = useNoticeError();
  const pickerId = useId();
  const [contracts, setContracts] = useState<ContractView[] | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listContracts(projectId)
      .then((list) => {
        if (cancelled) return;
        // the main contract first
        setContracts([...list].sort((a, b) => Number(b.is_main) - Number(a.is_main)));
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  if (error) {
    return (
      <p role="alert" dir="auto" className="rounded-sm border-s-4 border-s-coral bg-surface p-4">
        {error.text}
        {error.signInAgain && <SignInAgainButton />}
      </p>
    );
  }
  if (contracts === null) return null;
  if (contracts.length === 0) return <p className="text-muted">{t("noContract")}</p>;
  const selected = contracts.find((c) => c.id === chosen) ?? contracts[0];
  return (
    <div className="space-y-4">
      {contracts.length > 1 && (
        <label htmlFor={pickerId} className="flex max-w-md flex-col gap-1 text-sm">
          {t("picker")}
          <select
            id={pickerId}
            value={selected.id}
            onChange={(e) => setChosen(e.target.value)}
            className={field}
          >
            {contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
      )}
      <ContractRegister key={selected.id} id={selected.id} embedded />
    </div>
  );
}
