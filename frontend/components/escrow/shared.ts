import type { DrawStatus } from "@/lib/escrow-api";
import { projectHref } from "@/lib/nav";
import type { Tone } from "@/lib/status";

/** The escrow tool's address on a tab, with more of the query (`&draw=…`) and a hash. */
export function escrowHref(projectId: string, tab: string, more = "", hash = ""): string {
  return `${projectHref(projectId, "escrow")}?tab=${tab}${more}${hash}`;
}

/** One draw's page inside the Draws tab. */
export function drawHref(projectId: string, drawId: string): string {
  return escrowHref(projectId, "draws", `&draw=${encodeURIComponent(drawId)}`);
}

/** The imports page with the escrow files chosen: `profile` is the escrow profile's key. */
export function importHref(projectId: string, profile: string): string {
  return `${projectHref(projectId, "imports")}?source=escrow&profile=${encodeURIComponent(profile)}`;
}

export const DRAW_STATUS_TONE: Record<DrawStatus, Tone> = {
  draft: "grey",
  submitted: "lapis",
  approved: "amber",
  rejected: "red",
  paid: "green",
};

/** A decimal typed by a person: digits with up to `places` decimals ("250000", "12.5"). */
export function isDecimal(value: string, places: number): boolean {
  return new RegExp(String.raw`^\d+(\.\d{1,${places}})?$`).test(value);
}

/** A percentage typed by a person: 0 to 100 with up to 2 decimals. */
export function isPct(value: string): boolean {
  return isDecimal(value, 2) && Number(value) <= 100;
}

/** "10.00" → "10", "12.50" → "12.5": a percentage as a person would type it. */
export function plainNumber(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "";
  const n = Number(value);
  return Number.isFinite(n) ? String(n) : value;
}
