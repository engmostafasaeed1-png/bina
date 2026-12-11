"use client";

import { useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { tendersApi, useTenderError, type TenderView } from "@/lib/tenders-api";

/** Create a tender of the project: its title, currency and commercial weight (default 70). */
export function NewTenderForm({
  projectId,
  onCreated,
}: {
  projectId: string;
  onCreated: (tender: TenderView) => void;
}) {
  const t = useTranslations("tenders.create");
  const toNotice = useTenderError();
  const [title, setTitle] = useState("");
  const [currency, setCurrency] = useState("SAR");
  const [weight, setWeight] = useState("70");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await tendersApi.createTender(projectId, {
        title: title.trim(),
        currency: currency.trim().toUpperCase(),
        commercial_weight: weight,
      });
      setTitle("");
      onCreated(created);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="new-tender-heading">
      <h2 id="new-tender-heading" className="font-display text-lg font-semibold">
        {t("heading")}
      </h2>
      {/* Fields line up at the top (two have hints below them); the button sits on its own row. */}
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr] sm:items-start">
        <Field
          label={t("title")}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          required
          maxLength={200}
          dir="auto"
        />
        <Field
          label={t("currency")}
          hint={t("currencyHint")}
          value={currency}
          onChange={(e) => setCurrency(e.target.value)}
          required
          pattern="[A-Za-z]{3}"
          maxLength={3}
          dir="ltr"
        />
        <Field
          label={t("weight")}
          hint={t("weightHint")}
          type="number"
          min={0}
          max={100}
          step="any"
          value={weight}
          onChange={(e) => setWeight(e.target.value)}
          required
          dir="ltr"
        />
        <Button
          kind="brass"
          type="submit"
          disabled={busy || !title.trim()}
          className="justify-self-start sm:col-span-3"
        >
          {busy ? t("creating") : t("submit")}
        </Button>
      </form>
      {error && <Notice notice={error} />}
    </Card>
  );
}
