/** The Imports history's filters in the address: the status shown, and the imported dates. */
export const IMPORT_FILTERS = {
  status: { kind: "enum", values: ["queued", "parsing", "needs_mapping", "done", "failed"] },
  from: { kind: "date" },
  to: { kind: "date" },
} as const;
