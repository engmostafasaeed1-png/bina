import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";

/** Shared styles of the PMO screens. */
export const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-steel disabled:bg-concrete";
export const primary =
  "rounded-sm bg-safety px-4 py-2 text-sm font-medium text-ink hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel disabled:opacity-50";
export const cell = "px-3 py-2 text-start align-top";

/** A failed call, said in words (with "Sign in again" when the session needs it). */
export function Notice({ notice }: { notice: ErrorNotice }) {
  return (
    <p
      role="alert"
      dir="auto"
      className="rounded-sm border-s-4 border-s-urgent bg-surface p-2 text-sm"
    >
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}
