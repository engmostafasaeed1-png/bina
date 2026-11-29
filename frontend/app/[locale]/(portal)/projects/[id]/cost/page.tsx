"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { CostSummary } from "@/components/pmo/CostSummary";
import { CostTable, ElementLines } from "@/components/pmo/CostTable";
import { DualDate } from "@/components/pmo/DualDate";
import { EarnedValuePanel } from "@/components/pmo/EarnedValuePanel";
import { LeftOutNotice } from "@/components/pmo/LeftOutNotice";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { ListSearch } from "@/components/ui/ListSearch";
import { Skeleton } from "@/components/ui/Skeleton";
import { useCurrentPmoProject } from "@/components/pmo/usePmoProject";
import {
  SNAPSHOT_KINDS,
  pmoApi,
  type CostElementTotals,
  type CostElementsView,
  type EarnedValue,
} from "@/lib/pmo-api";
import { seesCost } from "@/lib/entitlements";
import { accepts } from "@/lib/useListFilters";
import { useQueryState } from "@/lib/useQueryState";

const COST_KEYS = ["q"] as const;
const SEARCH_WAIT_MS = 300;

/**
 * The project's cost by element (labels by our contract role), the lines left out of the
 * totals, an element's lines, and earned value. A reader who sees no cost (a viewer) gets the
 * no-permission notice and no cost request; while the entitlements load, nothing is asked, and
 * when they cannot be read the page says why instead of loading forever.
 */
export default function PmoCostPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo.cost");
  const tErrors = useTranslations("documents.errors");
  const { data: ent, error: entError } = useEntitlements();
  const allowed = seesCost(ent);
  const refused = ent !== null && !allowed;
  const toNotice = usePmoErrorNotice();
  const { project, error: projectError } = useCurrentPmoProject(projectId);
  const [view, setView] = useState<CostElementsView | null>(null);
  const [offset, setOffset] = useState(0);
  // The element search, kept in the address; typing waits a moment before asking the API.
  const { values, set: setQuery } = useQueryState(COST_KEYS);
  const q = values.q && accepts({ kind: "text" }, values.q) ? values.q : "";
  const [typed, setTyped] = useState(q);
  useEffect(() => setTyped(q), [q]);
  useEffect(() => {
    if (typed.trim() === q.trim()) return;
    const timer = setTimeout(() => {
      setOffset(0);
      setQuery({ q: typed.trim() || null });
    }, SEARCH_WAIT_MS);
    return () => clearTimeout(timer);
  }, [typed, q, setQuery]);
  const [ev, setEv] = useState<EarnedValue | null>(null);
  const [open, setOpen] = useState<CostElementTotals | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    if (!allowed) return;
    let cancelled = false;
    pmoApi
      .listCostElements(projectId, offset, undefined, q)
      .then((v) => !cancelled && setView(v))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [allowed, projectId, offset, q, toNotice]);

  useEffect(() => {
    if (!allowed) return;
    let cancelled = false;
    pmoApi
      .getEarnedValue(projectId)
      .then((e) => !cancelled && setEv(e))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [allowed, projectId, toNotice]);

  // the default role's words when the project cannot be read (the layout says why)
  const role = project
    ? project.contract_role
    : project === null || projectError
      ? "contractor"
      : undefined;
  if (ent === null && entError) {
    return (
      <div className="space-y-6">
        <ToolHeader tool="cost" />
        <Notice notice={toNotice(entError)} />
      </div>
    );
  }
  if (refused) {
    return (
      <div className="space-y-6">
        <ToolHeader tool="cost" />
        <Notice notice={{ text: tErrors("codes.forbidden"), signInAgain: false }} />
      </div>
    );
  }
  return (
    <div className="space-y-6">
      <ToolHeader tool="cost" />
      {error && <Notice notice={error} />}
      {(view === null || !role) && !error && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={6} />
        </Card>
      )}
      {view && role && (
        <>
          {(view.total > 0 || q) && <CostSummary view={view} ev={ev} role={role} />}
          <Card id="cost-elements" className="scroll-mt-4 overflow-hidden">
            <div className="space-y-3 p-4">
              <h2 className="font-display text-lg font-semibold">{t("tableCaption")}</h2>
              <dl className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
                {SNAPSHOT_KINDS.map((kind) => (
                  <div key={kind} className="flex gap-2">
                    <dt className="text-muted">{t(`asOf.${kind}`)}</dt>
                    <dd data-testid={`as-of-${kind}`}>
                      {view.as_of[kind] ? <DualDate value={view.as_of[kind]} /> : t("notImported")}
                    </dd>
                  </div>
                ))}
              </dl>
              <p className="text-sm text-muted">
                {view.currency ? t("currency", { currency: view.currency }) : t("noCurrency")}
              </p>
              <LeftOutNotice leftOut={view.left_out} />
              {(view.total > 0 || q) && (
                <div className="max-w-sm">
                  <ListSearch label={t("search")} value={typed} onChange={setTyped} />
                </div>
              )}
              {view.total === 0 && (
                <p role="status" className="text-muted">
                  {q ? t("noMatch") : t("empty")}
                </p>
              )}
            </div>
            {view.total !== 0 && (
              <CostTable
                view={view}
                role={role}
                offset={offset}
                onPage={setOffset}
                onOpen={setOpen}
              />
            )}
          </Card>
          {open && (
            <ElementLines
              key={open.cost_element_id}
              element={open}
              role={role}
              onClose={() => setOpen(null)}
            />
          )}
        </>
      )}
      {ev && (
        <Card id="earned-value" className="scroll-mt-4 p-4">
          <EarnedValuePanel ev={ev} currency={view?.currency ?? null} headingAs="h2" />
        </Card>
      )}
    </div>
  );
}
