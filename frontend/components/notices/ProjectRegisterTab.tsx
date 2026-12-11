"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ContractRegister } from "@/components/notices/ContractRegister";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { noticesApi, useNoticeError, type ContractView } from "@/lib/notices-api";
import { useQueryState } from "@/lib/useQueryState";

/** The register's own filters in the address: another contract's register starts without them. */
const REGISTER_KEYS = ["status", "q"] as const;

/**
 * The Register tab of the Contract screen: the register of the project's contract. With more
 * than one contract a picker chooses which (the main contract first, or `initialContract` when
 * it is one of the project's, as `?contract=` asks); with none, a sentence.
 */
export function ProjectRegisterTab({
  projectId,
  initialContract = null,
}: {
  projectId: string;
  /** The contract to show first (from the address); ignored when not one of the project's. */
  initialContract?: string | null;
}) {
  const t = useTranslations("contract");
  const toNotice = useNoticeError();
  const pickerId = useId();
  const [contracts, setContracts] = useState<ContractView[] | null>(null);
  const [chosen, setChosen] = useState<string | null>(initialContract);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const { set: setQuery } = useQueryState(REGISTER_KEYS);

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
      <p role="alert" dir="auto" className={NOTICE.error}>
        {error.text}
        {error.signInAgain && <SignInAgainButton />}
      </p>
    );
  }
  if (contracts === null) return null;
  if (contracts.length === 0)
    return (
      <Card>
        <EmptyState compact title={t("noContract")} />
      </Card>
    );
  const selected = contracts.find((c) => c.id === chosen) ?? contracts[0];
  return (
    <div className="space-y-4">
      {contracts.length > 1 && (
        <Field
          as="select"
          id={pickerId}
          label={t("picker")}
          value={selected.id}
          onChange={(e) => {
            setQuery({ status: null, q: null });
            setChosen(e.target.value);
          }}
          wrapperClassName="max-w-md"
        >
          {contracts.map((c) => (
            <option key={c.id} value={c.id}>
              {c.title}
            </option>
          ))}
        </Field>
      )}
      <ContractRegister key={selected.id} id={selected.id} embedded />
    </div>
  );
}
