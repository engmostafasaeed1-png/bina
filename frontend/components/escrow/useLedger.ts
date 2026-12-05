"use client";

import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { LEDGER_LIMIT, useEscrowError, type LedgerFilters } from "@/lib/escrow-api";

/**
 * A list of the units, payments or bank lines, read again whenever its filters change (a
 * search or status goes to the API, which filters). `null` rows: still loading. `capped`: the
 * API's limit was reached, so there may be more rows than shown.
 */
export function useLedger<Row>(
  load: (filters: LedgerFilters) => Promise<Row[]>,
  filters: LedgerFilters,
) {
  const toNotice = useEscrowError();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const { q, status } = filters;

  useEffect(() => {
    let cancelled = false;
    load({ ...(q ? { q } : {}), ...(status ? { status } : {}) })
      .then((list) => {
        if (cancelled) return;
        setRows(list);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
    // `load` is a fresh closure per render; the filters it reads are the dependencies
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, status, toNotice]);

  return { rows, setRows, error, capped: (rows?.length ?? 0) >= LEDGER_LIMIT };
}
