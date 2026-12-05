"use client";

import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import { escrowApi, useEscrowError, type EscrowView } from "@/lib/escrow-api";

/**
 * The project's escrow view (`GET /projects/{id}/escrow`), loaded once; a write hands back the
 * new view through `setEscrow`, and it is read again when `refresh` changes (the tab, so the
 * warnings follow a draw changed on the Draws tab). `notAvailable`: the API says the project is
 * not the company's own as employer (404 `escrow_not_available`).
 */
export function useEscrow(projectId: string, refresh?: string) {
  const toNotice = useEscrowError();
  const [escrow, setEscrow] = useState<EscrowView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [notAvailable, setNotAvailable] = useState(false);

  useEffect(() => {
    let cancelled = false;
    escrowApi
      .getEscrow(projectId)
      .then((v) => !cancelled && setEscrow(v))
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.code === "escrow_not_available") setNotAvailable(true);
        else setError(toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice, refresh]);

  return { escrow, error, notAvailable, setEscrow };
}
