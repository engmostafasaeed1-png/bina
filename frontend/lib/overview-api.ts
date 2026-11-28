import { request } from "@/lib/api";
import type { ContractRole, CostAmounts, EarnedValue } from "@/lib/pmo-api";

/**
 * The Overview API (backend `app/overview/api.py`): the admin's portfolio strip and one
 * project's dashboard. Read-only; amounts are decimal strings, dates ISO strings.
 */

/** A block of a module the company's licence does not include. */
export type Unavailable = { unavailable: "not_licensed" };

/** A block (or a card's figure) that is either there or marked not licensed. */
export type OrUnavailable<T> = T | Unavailable;

export function isUnavailable<T>(value: OrUnavailable<T>): value is Unavailable {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    (value as Unavailable).unavailable === "not_licensed"
  );
}

/** One card of `GET /overview/portfolio`. */
export type PortfolioCard = {
  project_id: string;
  name: string;
  contract_role: ContractRole;
  /** The latest schedule update's finish (a naive P6 timestamp). */
  forecast_finish: OrUnavailable<string | null>;
  /** Days the finish moved against the update before; null for the first update. */
  finish_moved_days: OrUnavailable<number | null>;
  spi: OrUnavailable<string | null>;
  cpi: OrUnavailable<string | null>;
  /** Our running deadlines due within 14 days (today included). */
  ours_due_14d: OrUnavailable<number>;
  /** Their notices received after their period ended. */
  theirs_late: OrUnavailable<number>;
  /** Links proposed and not yet decided. */
  links_to_review: OrUnavailable<number>;
};

export type OverviewTrendPoint = { data_date: string; finish: string | null };

export type OverviewCost = {
  currency: string | null;
  totals: CostAmounts;
  left_out: Record<string, number>;
  as_of: { budget: string | null; commitment: string | null };
};

/** Our running deadlines: overdue, and due within 7, 14 and 30 days (each includes the shorter). */
export type DeadlineCounts = { overdue: number; d7: number; d14: number; d30: number };

/** Their periods running, their notices received (all of them), and how many came late. */
export type WatchingCounts = { running: number; received: number; late: number };

export type CorrespondenceCounts = { awaiting_reply: number; overdue: number };

export type ChangeRecordCounts = {
  /** Records per status as the export wrote it, most first. */
  by_status: { status: string | null; count: number }[];
  approved: number;
  /** The approved amount per currency, where records carry one. */
  value: { currency: string | null; amount: string }[];
};

export type SourceHealth = {
  source: string;
  last_import_at: string | null;
  skipped: number | null;
};

export type LinkCounts = { proposed: number; confirmed: number };

/** `GET /projects/{id}/overview`. */
export type ProjectOverview = {
  project_id: string;
  name: string;
  contract_role: ContractRole;
  /** The company's day the deadlines and reply-by dates are counted on. */
  as_of: string;
  finish_trend: OrUnavailable<OverviewTrendPoint[]>;
  baseline_finish: OrUnavailable<string | null>;
  earned_value: OrUnavailable<EarnedValue>;
  cost: OrUnavailable<OverviewCost>;
  deadlines: OrUnavailable<DeadlineCounts>;
  watching: OrUnavailable<WatchingCounts>;
  correspondence: OrUnavailable<CorrespondenceCounts>;
  change_records: OrUnavailable<ChangeRecordCounts>;
  data_health: OrUnavailable<SourceHealth[]>;
  links: OrUnavailable<LinkCounts>;
};

export const overviewApi = {
  getPortfolio(): Promise<PortfolioCard[]> {
    return request("/overview/portfolio");
  },
  getProjectOverview(projectId: string): Promise<ProjectOverview> {
    return request(`/projects/${encodeURIComponent(projectId)}/overview`);
  },
};
