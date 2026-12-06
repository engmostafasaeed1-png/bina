"use client";

import { canDecide, canUpload, useRoles } from "@/lib/notices-api";
import { canMarkSent, canWrite, canWriteCore } from "@/lib/entitlements";

import { useEntitlements } from "./EntitlementsProvider";

/**
 * What the signed-in user may change in the notices module (UI hints: the API checks again).
 * A role that writes needs the licence to allow writing and a seat; a viewer has no write role.
 */
export function useNoticesAccess() {
  const roles = useRoles();
  const { data: ent } = useEntitlements();
  const write = canWrite(ent, "notices_claims");
  return {
    /** Confirm, reject, edit, withdraw, draft, attach documents. */
    decide: canDecide(roles) && write,
    /** Upload letters and log events by hand. */
    upload: canUpload(roles) && write,
    /** Mark sent: open while read-only or after notices was dropped, but needs role and seat. */
    markSent: canDecide(roles) && canMarkSent(ent),
    /** The role alone, for reading actions such as exports. */
    roleDecide: canDecide(roles),
  };
}

/** What the user may change in Core (documents, projects, contracts): the role, and not read-only. */
export function useCoreAccess() {
  const roles = useRoles();
  const { data: ent } = useEntitlements();
  return {
    decide: canDecide(roles) && canWriteCore(ent),
    upload: canUpload(roles) && canWriteCore(ent),
  };
}

/**
 * What the user may change in the PMO module. `upload`: imports, the column mapping, the
 * baseline flag and links (backend CAN_UPLOAD); `decide`: the PMO settings and the contract role
 * (CAN_DECIDE). Both need the licence to allow writing and a seat. `p6Upload`: a P6 schedule
 * import, which the off-plan escrow module allows too (sold without PMO, it needs the schedule
 * for expected progress); with escrow alone only the P6 kinds are offered. `escrowUpload`: the
 * escrow files (units, payments, bank statement), which need the escrow licence.
 */
export function usePmoAccess() {
  const roles = useRoles();
  const { data: ent } = useEntitlements();
  const write = canWrite(ent, "pmo");
  return {
    upload: canUpload(roles) && write,
    decide: canDecide(roles) && write,
    p6Upload: canUpload(roles) && (write || canWrite(ent, "offplan_escrow")),
    escrowUpload: canUpload(roles) && canWrite(ent, "offplan_escrow"),
  };
}

/**
 * What the user may change in the price escalation module: the setup, the periods, the index
 * library and its values (backend CAN_DECIDE), and the CSV uploads (CAN_UPLOAD); each needs the
 * licence to allow writing and a seat.
 */
export function useEscalationAccess() {
  const roles = useRoles();
  const { data: ent } = useEntitlements();
  const write = canWrite(ent, "price_escalation");
  return {
    decide: canDecide(roles) && write,
    upload: canUpload(roles) && write,
  };
}

/**
 * What the user may change in the escrow module: the setup, stages, certificates and draws
 * (backend CAN_DECIDE: contracts manager or admin), with the licence allowing writes and a seat.
 */
export function useEscrowAccess() {
  const roles = useRoles();
  const { data: ent } = useEntitlements();
  return {
    decide: canDecide(roles) && canWrite(ent, "offplan_escrow"),
    /** Import the units, payments and bank statement (backend CAN_UPLOAD). */
    upload: canUpload(roles) && canWrite(ent, "offplan_escrow"),
  };
}
