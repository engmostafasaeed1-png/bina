"use client";

import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { useEscrowError } from "@/lib/escrow-api";

/**
 * A button for a change that cannot be taken back (delete, undo): it first asks, in an
 * `alertdialog` with the question and a confirm and a cancel button, and only then calls `act`.
 * A refusal shows in words under the question.
 */
export function ConfirmAction({
  label,
  question,
  confirmLabel,
  cancelLabel,
  act,
  id,
  small = false,
}: {
  label: string;
  question: string;
  confirmLabel: string;
  cancelLabel: string;
  act: () => Promise<unknown>;
  /** Makes the question's element id unique on the page. */
  id: string;
  /** A text-sized trigger, for a table row. */
  small?: boolean;
}) {
  const toNotice = useEscrowError();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await act();
      setAsking(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  if (!asking) {
    return small ? (
      <button
        type="button"
        className="text-sm text-muted underline underline-offset-2"
        onClick={() => setAsking(true)}
      >
        {label}
      </button>
    ) : (
      <Button kind="ghost" onClick={() => setAsking(true)}>
        {label}
      </Button>
    );
  }
  return (
    <div
      role="alertdialog"
      aria-labelledby={`confirm-${id}`}
      className="space-y-3 rounded-[var(--radius-ctl)] border border-line bg-tint-amber p-4"
    >
      <p id={`confirm-${id}`} className="text-on-amber">
        {question}
      </p>
      {error && <Notice notice={error} />}
      <div className="flex flex-wrap gap-2">
        <Button kind="brass" onClick={() => void confirm()} disabled={busy}>
          {confirmLabel}
        </Button>
        <Button kind="ghost" onClick={() => setAsking(false)} disabled={busy}>
          {cancelLabel}
        </Button>
      </div>
    </div>
  );
}
