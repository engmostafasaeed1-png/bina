export type GuardDecision = "render" | "redirect";

/** Pure decision for the portal guard. `NEXT_PUBLIC_AUTH_DISABLED=true` is the only bypass. */
export function guardDecision(opts: { disabled: boolean; hasSession: boolean }): GuardDecision {
  return opts.disabled || opts.hasSession ? "render" : "redirect";
}

export function isAuthDisabled(): boolean {
  return process.env.NEXT_PUBLIC_AUTH_DISABLED === "true";
}
