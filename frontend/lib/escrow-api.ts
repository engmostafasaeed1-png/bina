import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError, request, requestBlob } from "@/lib/api";
import { OVERVIEW_PREFIX, written } from "@/lib/cache";
import { saveBlob } from "@/lib/notices-api";

/**
 * The off-plan escrow API (backend `app/escrow/api.py`, module `offplan_escrow`), for an
 * employer project only: any other project answers 404 `escrow_not_available`. Amounts and
 * percentages are decimal strings both ways (the API never sends floats).
 */

export const RELEASE_KINDS = ["cumulative_share", "fixed_amount"] as const;
export type ReleaseKind = (typeof RELEASE_KINDS)[number];

/** `PUT /projects/{id}/escrow`. The bank account is its last 4 digits only, never the IBAN. */
export type AccountIn = {
  regime: "sa_wafi";
  licence_number: string;
  licence_date: string | null;
  bank_name: string;
  account_last4: string | null;
  currency: "SAR";
  sellable_value: string | null;
  scope_wbs: string[];
  waiting_days: number;
  sales_ahead_points: string;
  tolerance_pct: string;
  tolerance_min: string;
};
export type AccountView = AccountIn & { id: string };

/** One stage of `PUT /projects/{id}/escrow/stages`; its place in the list is its position. */
export type StageIn = {
  id?: string | null;
  name: string;
  wbs_code: string | null;
  threshold_pct: string;
  release_kind: ReleaseKind;
  /** A cumulative share: the % of collected funds released in total once the stage is reached. */
  release_share_pct: string | null;
  release_amount: string | null;
};
export type StageView = Required<StageIn> & { id: string; position: number };

/** Expected progress of a node; `expected_pct` null: not available (never 0%). */
export type NodeView = {
  wbs_code: string | null;
  name: string;
  expected_pct: string | null;
  activities: number;
};
export type ExpectedSource = "schedule" | "manual" | "none";
export type ExpectedView = {
  source: ExpectedSource;
  update_id: string | null;
  data_date: string | null;
  total: NodeView;
  nodes: NodeView[];
  missing_codes: string[];
  ambiguous_codes: string[];
};

export type CertificateIn = {
  issued_on: string;
  issued_by: string;
  wbs_code: string | null;
  certified_pct: string;
  file_id: string | null;
};
export type CertificateView = CertificateIn & { id: string; created_at: string };

export type ManualProgressIn = { as_of: string; wbs_code: string | null; expected_pct: string };

export type EscrowFileKind = "certificate" | "evidence";
export type FileView = {
  id: string;
  kind: EscrowFileKind;
  filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_at: string;
};

/** The warning codes this screen words; step 2 adds `sales_ahead` and `balance_mismatch`. */
export const WARNING_CODES = [
  "draw_ready",
  "certificate_needed",
  "certificate_missing",
  "draw_waiting",
  "sales_ahead",
  "balance_mismatch",
] as const;
export type WarningSeverity = "info" | "warn" | "alert";
export type WarningView = {
  /** Any string: a code this screen does not know yet is shown in general words. */
  code: string;
  severity: WarningSeverity;
  stage_id: string | null;
  draw_id: string | null;
  figures: Record<string, string>;
};

export type EscrowView = {
  account: AccountView | null;
  stages: StageView[];
  expected: ExpectedView;
  certificates: CertificateView[];
  warnings: WarningView[];
  /** Step 2 (collected, sold and released figures); null until then. */
  money: Record<string, unknown> | null;
};

export const DRAW_STATUSES = ["draft", "submitted", "approved", "rejected", "paid"] as const;
export type DrawStatus = (typeof DRAW_STATUSES)[number];

/** The flow of a draw: the statuses each one may move to (backend `draws.TRANSITIONS`). */
export const DRAW_NEXT: Record<DrawStatus, readonly DrawStatus[]> = {
  draft: ["submitted"],
  submitted: ["approved", "rejected"],
  approved: ["paid"],
  rejected: [],
  paid: [],
};

/** A file uploaded for escrow, or one of the project's documents: exactly one of them. */
export type EvidenceIn = { file_id: string | null; document_id: string | null };

export type DrawIn = {
  stage_id: string;
  requested_amount?: string | null;
  collected_to_date?: string | null;
  collected_as_of?: string | null;
  certificate_ids?: string[];
  evidence?: EvidenceIn[];
};

/** What a decider changes on a draw; only the fields present are applied. */
export type DrawChange = {
  status?: DrawStatus;
  requested_amount?: string;
  amount_paid?: string;
  decision_note?: string;
  certificate_ids?: string[];
  evidence?: EvidenceIn[];
  report_text_en?: string;
  report_text_ar?: string;
};

export type DrawSummary = {
  id: string;
  stage_id: string;
  stage_name: string;
  status: DrawStatus;
  requested_amount: string;
  suggested_amount: string | null;
  amount_paid: string | null;
  expected_pct: string | null;
  created_at: string;
  submitted_at: string | null;
};

export type DrawView = DrawSummary & {
  collected_to_date: string | null;
  collected_as_of: string | null;
  schedule_update_id: string | null;
  decision_note: string | null;
  approved_at: string | null;
  rejected_at: string | null;
  paid_at: string | null;
  certificate_ids: string[];
  evidence: EvidenceIn[];
  /** How the suggested amount was worked out, in both languages. */
  suggestion_explained: { en: string; ar: string };
  report_text_en: string | null;
  report_text_ar: string | null;
  /** `template` or `ai`; null before any text. */
  report_source: string | null;
};

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const escrowApi = {
  getEscrow(projectId: string): Promise<EscrowView> {
    return request(`/projects/${id(projectId)}/escrow`);
  },
  saveAccount(projectId: string, body: AccountIn): Promise<EscrowView> {
    return written(
      request(`/projects/${id(projectId)}/escrow`, json("PUT", body)),
      OVERVIEW_PREFIX,
    );
  },
  saveStages(projectId: string, stages: StageIn[]): Promise<EscrowView> {
    return written(
      request(`/projects/${id(projectId)}/escrow/stages`, json("PUT", stages)),
      OVERVIEW_PREFIX,
    );
  },
  uploadEscrowFile(projectId: string, kind: EscrowFileKind, file: File): Promise<FileView> {
    const form = new FormData();
    form.set("kind", kind);
    form.set("file", file);
    return request(`/projects/${id(projectId)}/escrow/files`, { method: "POST", body: form });
  },
  addCertificate(projectId: string, body: CertificateIn): Promise<CertificateView> {
    return written(
      request(`/projects/${id(projectId)}/escrow/certificates`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  addManualProgress(projectId: string, body: ManualProgressIn): Promise<EscrowView> {
    return written(
      request(`/projects/${id(projectId)}/escrow/manual-progress`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  listDraws(projectId: string): Promise<DrawSummary[]> {
    return request(`/projects/${id(projectId)}/escrow/draws`);
  },
  createDraw(projectId: string, body: DrawIn): Promise<DrawView> {
    return written(
      request(`/projects/${id(projectId)}/escrow/draws`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  getDraw(drawId: string): Promise<DrawView> {
    return request(`/escrow/draws/${id(drawId)}`);
  },
  updateDraw(drawId: string, body: DrawChange): Promise<DrawView> {
    return written(request(`/escrow/draws/${id(drawId)}`, json("PATCH", body)), OVERVIEW_PREFIX);
  },
  /** A new draft from a rejected draw. */
  copyDraw(drawId: string): Promise<DrawView> {
    return written(request(`/escrow/draws/${id(drawId)}/copy`, json("POST", {})), OVERVIEW_PREFIX);
  },
  /** Asks the AI to write a draft draw's report text; the job skips when there is no AI. */
  requestReport(drawId: string): Promise<{ job_id: string }> {
    return request(`/escrow/draws/${id(drawId)}/report`, json("POST", {}));
  },
  /** The draw pack's API path (a ZIP); it needs the token, so download with `downloadPack`. */
  packHref(drawId: string): string {
    return `/escrow/draws/${id(drawId)}/pack`;
  },
  async downloadPack(drawId: string, filename: string): Promise<void> {
    saveBlob(await requestBlob(escrowApi.packHref(drawId)), filename);
  },
  async downloadFile(fileId: string, filename: string): Promise<void> {
    saveBlob(await requestBlob(`/escrow/files/${id(fileId)}`), filename);
  },
};

/** Escrow API codes with their own sentence under `escrow.errors`. */
export const ESCROW_ERROR_CODES = [
  "escrow_not_available",
  "no_account",
  "stage_has_draw",
  "unknown_stage",
  "unknown_file",
  "file_not_found",
  "schedule_exists",
  "too_large",
  "draw_not_found",
  "unknown_certificate",
  "unknown_document",
  "amount_needed",
  "amount_paid_needed",
  "amount_paid_unexpected",
  "draw_locked",
  "nothing_to_change",
  "bad_transition",
  "statement_line_not_found",
  "unknown_draw",
  "line_not_outgoing",
  "draw_not_payable",
  "draw_already_matched",
] as const;
const ESCROW_CODES: readonly string[] = ESCROW_ERROR_CODES;

/** Like useErrorNotice, with the escrow codes localised first (a bare 413 is `too_large`). */
export function useEscrowError(): (error: unknown) => ErrorNotice {
  const toNotice = useErrorNotice();
  const t = useTranslations("escrow.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) => {
      if (error instanceof ApiError) {
        const code = error.code ?? (error.status === 413 ? "too_large" : undefined);
        if (code && ESCROW_CODES.includes(code)) {
          return { text: latest.current(code), signInAgain: false };
        }
      }
      return toNotice(error);
    },
    [toNotice],
  );
}

/** A percentage string as the screen shows it: "42.5%", Latin digits; null when absent. */
export function pctText(value: string | null | undefined, locale: string): string | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return `${new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 2 }).format(n)}%`;
}
