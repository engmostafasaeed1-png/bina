"use client";

import {
  useId,
  type ComponentProps,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";

/** The look of a text input, select or textarea (the mockup's `.inp`), without a width. */
export const FIELD_BASE =
  "min-h-11 rounded-[var(--radius-ctl)] border border-line bg-surface px-3 text-text focus:border-lapis focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis disabled:bg-page";
/** The same, filling its container. */
export const FIELD_CLASS = `w-full ${FIELD_BASE}`;
/** A textarea's look: the same, with room above and below the text. */
export const FIELD_TEXTAREA = `${FIELD_BASE} py-2`;
/** Added by `Field` itself when it has an error (never by the shared strings: a pristine required control is not an error). */
const FIELD_ERROR = "border-on-red";

type Own = {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  /** Classes of the wrapper around the label and the control. */
  wrapperClassName?: string;
};
type InputProps = Own & { as?: "input" } & ComponentProps<"input">;
type SelectProps = Own & { as: "select" } & ComponentProps<"select">;
type TextareaProps = Own & { as: "textarea" } & ComponentProps<"textarea">;

/**
 * A labelled text input, select or textarea: the label above, then the control, then the hint
 * and the error text, both wired to the control with `aria-describedby` (an error also sets
 * `aria-invalid`). `as="select"` takes `<option>` children; extra props go to the control.
 */
export function Field(props: InputProps | SelectProps | TextareaProps) {
  const { label, hint, error, wrapperClassName = "", as = "input", ...rest } = props;
  const generated = useId();
  const id = (rest as { id?: string }).id ?? generated;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy =
    [(rest as { "aria-describedby"?: string })["aria-describedby"], hintId, errorId]
      .filter(Boolean)
      .join(" ") || undefined;
  const { className = "", ...control } = rest as { className?: string } & Record<string, unknown>;
  const shared = {
    ...control,
    id,
    "aria-describedby": describedBy,
    "aria-invalid": error ? true : undefined,
    className:
      `${FIELD_CLASS} ${as === "textarea" ? "py-2" : ""} ${error ? FIELD_ERROR : ""} ${className}`
        .replace(/\s+/g, " ")
        .trim(),
  };
  return (
    <div className={`flex flex-col gap-1 ${wrapperClassName}`.trim()}>
      <label htmlFor={id} className="text-sm text-muted">
        {label}
      </label>
      {as === "select" ? (
        <select {...(shared as SelectHTMLAttributes<HTMLSelectElement>)} />
      ) : as === "textarea" ? (
        <textarea {...(shared as TextareaHTMLAttributes<HTMLTextAreaElement>)} />
      ) : (
        <input {...(shared as InputHTMLAttributes<HTMLInputElement>)} />
      )}
      {hint ? (
        <p id={hintId} className="text-xs text-muted">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={errorId} role="alert" className="text-xs text-on-red">
          {error}
        </p>
      ) : null}
    </div>
  );
}
