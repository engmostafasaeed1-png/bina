"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  ENUM_VALUES,
  pmoApi,
  type ImportReport,
  type MappingProposal,
  type ProfileField,
  type ProfileView,
} from "@/lib/pmo-api";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";

import { ProfileBadge } from "./ProfileBadge";
import { usePmoErrorNotice, usePmoText } from "./reasonText";
import { field, Notice } from "./ui";

const NOT_IN_FILE = "";
const SAMPLE_ROWS = 5;

/** The profile's fields, or (profile unknown to this screen) the fields the proposal maps. */
function fieldsOf(proposal: MappingProposal, profile: ProfileView | undefined): ProfileField[] {
  if (profile) return profile.fields;
  return Object.keys(proposal.mapping).map((name) => ({
    name,
    required: proposal.missing_required.includes(name),
    type: name in ENUM_VALUES ? "enum" : "text",
  }));
}

/**
 * The column mapping of an import that stopped at `needs_mapping`: one select per canonical
 * field (the file's headers plus "Not in file"), required fields marked, the first rows of the
 * file, and value maps for enum fields. Confirm stays off until every required field is mapped.
 */
export function MappingEditor({
  importId,
  proposal,
  profile,
  report,
  onConfirmed,
}: {
  importId: string;
  proposal: MappingProposal;
  profile: ProfileView | undefined;
  report: ImportReport | null;
  onConfirmed: () => void;
}) {
  const t = useTranslations("pmo.mapping");
  const tPmo = useTranslations("pmo");
  const say = usePmoText();
  const toNotice = usePmoErrorNotice();
  const fields = fieldsOf(proposal, profile);
  const [mapping, setMapping] = useState<Record<string, string | null>>(() =>
    Object.fromEntries(fields.map((f) => [f.name, proposal.mapping[f.name] ?? null])),
  );
  const [valueMaps, setValueMaps] = useState<Record<string, Record<string, string>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  // An escrow file has no sample values (no buyer data is read back): say how it is matched.
  const escrowFile = proposal.profile_key.startsWith("escrow_");
  const missing = fields.filter((f) => f.required && !mapping[f.name]);
  const samples = proposal.sample_rows.slice(0, SAMPLE_ROWS);

  /** The values an enum field takes in the file: its column in the sample rows, and the report's
   * unmapped values for it. */
  const valuesOf = (name: string): string[] => {
    const header = mapping[name];
    const seen = new Set<string>();
    if (header) for (const row of samples) if (row[header]?.trim()) seen.add(row[header].trim());
    for (const u of report?.unmapped ?? []) if (u.field === name) seen.add(u.value);
    return [...seen];
  };
  const fieldColumns: Column<ProfileField>[] = [
    {
      key: "field",
      header: t("field"),
      cell: (f) => (
        <label htmlFor={`map-${f.name}`}>
          {say.field(f.name)}
          {f.required && (
            <span className="ms-2 text-xs font-medium text-on-red">{t("required")}</span>
          )}
        </label>
      ),
    },
    {
      key: "column",
      header: t("column"),
      cell: (f) => (
        <select
          id={`map-${f.name}`}
          aria-required={f.required}
          value={mapping[f.name] ?? NOT_IN_FILE}
          onChange={(e) => setMapping((m) => ({ ...m, [f.name]: e.target.value || null }))}
          className={field}
          dir="auto"
        >
          <option value={NOT_IN_FILE}>{t("notInFile")}</option>
          {proposal.headers.map((h) => (
            <option key={h} value={h}>
              {h}
            </option>
          ))}
        </select>
      ),
    },
  ];
  const sampleColumns: Column<Record<string, string>>[] = proposal.headers.map((h) => ({
    key: h,
    header: <span dir="auto">{h}</span>,
    cell: (row) => <span dir="auto">{row[h] ?? ""}</span>,
  }));
  const enumFields = fields.filter((f) => f.type === "enum" && ENUM_VALUES[f.name]);

  return (
    <Card data-testid="mapping-editor" className="p-4">
      <form
        className="space-y-4"
        onSubmit={async (e) => {
          e.preventDefault();
          if (missing.length > 0) return;
          setBusy(true);
          setError(null);
          try {
            const maps = Object.fromEntries(
              Object.entries(valueMaps).filter(([, m]) => Object.keys(m).length > 0),
            );
            await pmoApi.confirmMapping(importId, mapping, maps);
            onConfirmed();
          } catch (err) {
            setError(toNotice(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
          <ProfileBadge profile={profile} />
        </div>
        <p className="text-sm text-muted">{t("intro")}</p>
        {escrowFile && (
          <p data-testid="escrow-hint" className="text-sm text-muted">
            {tPmo("escrowHint")}
          </p>
        )}
        {proposal.profile_key === "escrow_statement" && (
          <p data-testid="escrow-hint-statement" className="text-sm text-muted">
            {tPmo("escrowHintStatement")}
          </p>
        )}
        <div className="overflow-hidden rounded-[var(--radius-ctl)] border border-line">
          <DataTable
            caption={t("tableCaption")}
            columns={fieldColumns}
            rows={fields}
            rowKey={(f) => f.name}
          />
        </div>

        {samples.length > 0 && (
          <section className="space-y-2">
            <h3 className="font-medium">{t("samples")}</h3>
            <div
              data-testid="sample-rows"
              className="overflow-hidden rounded-[var(--radius-ctl)] border border-line text-xs"
            >
              <DataTable
                caption={t("samples")}
                columns={sampleColumns}
                rows={samples}
                rowKey={(row) =>
                  proposal.headers.map((h) => row[h] ?? "").join("\u0000") + samples.indexOf(row)
                }
              />
            </div>
          </section>
        )}

        {enumFields.map((f) => {
          const values = valuesOf(f.name);
          if (values.length === 0) return null;
          return (
            <section key={f.name} className="space-y-2" data-testid={`value-map-${f.name}`}>
              <h3 className="font-medium">
                {t("valueMaps")}: {say.field(f.name)}
              </h3>
              <p className="text-xs text-muted">{t("valueMapsIntro")}</p>
              {values.map((v) => (
                <label key={v} className="flex flex-wrap items-center gap-2 text-sm">
                  <span dir="auto" className="min-w-32">
                    {v}
                  </span>
                  <select
                    value={valueMaps[f.name]?.[v] ?? ""}
                    onChange={(e) =>
                      setValueMaps((all) => {
                        const next = { ...(all[f.name] ?? {}) };
                        if (e.target.value) next[v] = e.target.value;
                        else delete next[v];
                        return { ...all, [f.name]: next };
                      })
                    }
                    className={field}
                  >
                    <option value="">{t("leaveUnmapped")}</option>
                    {ENUM_VALUES[f.name].map((target) => (
                      <option key={target} value={target}>
                        {say.enumValue(f.name, target)}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </section>
          );
        })}

        {missing.length > 0 && <p className="text-sm text-muted">{t("missing")}</p>}
        <Button kind="brass" type="submit" disabled={missing.length > 0 || busy}>
          {busy ? t("saving") : t("submit")}
        </Button>
        {error && <Notice notice={error} />}
      </form>
    </Card>
  );
}
