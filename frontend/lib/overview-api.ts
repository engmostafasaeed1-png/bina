import { request } from "@/lib/api";
import type { ContractRole, CostAmounts, EarnedValue } from "@/lib/pmo-api";

/**
 * The Overview API (backend `app/overview/api.py`): the portfolio table and one
 * project's dashboard. Read-only; amounts are decimal strings, dates ISO strings.
 */

/**
 * A block or figure the caller does not get: `not_licensed` (the company's licence lacks the
 * module) or `not_permitted` (a read-only viewer does not see cost).
 */
export type Unavailable = { unavailable: "not_licensed" | "not_permitted" };

/** A block (or a card's figure) that is either there or marked not licensed. */
export type OrUnavailable<T> = T | Unavailable;

export function isUnavailable<T>(value: OrUnavailable<T>): value is Unavailable {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    ["not_licensed", "not_permitted"].includes((value as Unavailable).unavailable)
  );
}

/** What is waiting on the user in one project. `next_due` is an ISO date (YYYY-MM-DD). */
export type Waiting = {
  deadlines: number;
  mail: number;
  change_records: number;
  /** Our deadlines due in 0 to 7 days (overdue ones are not counted). */
  deadlines_week: number;
  next_due: string | null;
};

/** The escrow column of an employer project that has an account (backend `EscrowRow`). */
export type EscrowSummary = {
  /** The open draw's status; null when no draw is open. */
  next_draw_status: "draft" | "submitted" | "approved" | null;
  worst_warning: { code: string; severity: "info" | "warn" | "alert" } | null;
};

/** One row of `GET /overview/portfolio/table`, already sorted worst-first. */
export type PortfolioRow = {
  project_id: string;
  name: string;
  code: string | null;
  contract_role: ContractRole;
  /** Decimal strings; null where the project has no schedule or cost data yet. */
  spi: OrUnavailable<string | null>;
  cpi: OrUnavailable<string | null>;
  /** Latest finish minus baseline finish, whole days. */
  days_late: OrUnavailable<number | null>;
  /** At least one schedule update was imported. */
  has_schedule: OrUnavailable<boolean>;
  /** The other side's notices received. */
  theirs_received: OrUnavailable<number>;
  waiting: Waiting;
  /** Null unless the project is the company's own as employer, has an escrow account and the escrow module is licensed. */
  escrow?: EscrowSummary | null;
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
  getPortfolioTable(): Promise<PortfolioRow[]> {
    return request("/overview/portfolio/table");
  },
  /** Ids of the projects running late; `Unavailable` without the schedule module. */
  getLateProjects(): Promise<{ project_ids: string[] } | Unavailable> {
    return request("/overview/projects/late");
  },
  getProjectOverview(projectId: string): Promise<ProjectOverview> {
    return request(`/projects/${encodeURIComponent(projectId)}/overview`);
  },
};
