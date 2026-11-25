"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import {
  LINK_ENDS,
  LINK_KINDS,
  pmoApi,
  type LinkEndType,
  type LinkIn,
  type LinkKind,
} from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";
import { Notice, field, primary } from "./ui";

type Choice = { value: string; label: string };

const label = (code: string, name: string | null) => (name ? `${code} — ${name}` : code);

/** Records of one end type that match `q` (code, number, name or subject), as choices. */
async function findRecords(projectId: string, type: LinkEndType, q: string): Promise<Choice[]> {
  switch (type) {
    case "activity": {
      // activities are picked from the latest update by data date
      const updates = await pmoApi.listScheduleUpdates(projectId);
      const latest = [...updates].sort((a, b) => b.data_date.localeCompare(a.data_date))[0];
      if (!latest) return [];
      const page = await pmoApi.listActivities(latest.id, q);
      return page.items.map((a) => ({ value: a.code, label: label(a.code, a.name) }));
    }
    case "cost_element": {
      const view = await pmoApi.listCostElements(projectId);
      const needle = q.trim().toLocaleLowerCase();
      return view.items
        .filter((e) => `${e.code} ${e.name ?? ""}`.toLocaleLowerCase().includes(needle))
        .map((e) => ({ value: e.cost_element_id, label: label(e.code, e.name) }));
    }
    case "mail": {
      const page = await pmoApi.listMail(projectId, { q });
      return page.items.map((m) => ({ value: m.id, label: label(m.mail_number, m.subject) }));
    }
    case "unifier_record": {
      const page = await pmoApi.listChangeRecords(projectId, { q });
      return page.items.map((r) => ({ value: r.id, label: label(r.record_number, r.title) }));
    }
  }
}

/** A search box for one end of the link and the matching records to choose from. */
function RecordPicker({
  projectId,
  type,
  chosen,
  onChoose,
}: {
  projectId: string;
  type: LinkEndType;
  chosen: Choice | null;
  onChoose: (choice: Choice) => void;
}) {
  const t = useTranslations("pmo.links.manual");
  const toNotice = usePmoErrorNotice();
  const name = useId();
  const [q, setQ] = useState("");
  const [found, setFound] = useState<Choice[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const search = () => {
    setError(null);
    findRecords(projectId, type, q)
      .then(setFound)
      .catch((err) => setError(toNotice(err)));
  };
  return (
    <fieldset className="space-y-2">
      <legend className="font-medium">{t(`ends.${type}`)}</legend>
      <div className="flex flex-wrap items-end gap-2">
        <input
          type="search"
          aria-label={t(`ends.${type}`)}
          placeholder={t("searchHint")}
          className={field}
          dir="auto"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              search();
            }
          }}
        />
        <button
          type="button"
          className="rounded-sm border border-line px-3 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-steel"
          onClick={search}
        >
          {t("find")}
        </button>
      </div>
      {error && <Notice notice={error} />}
      {found && found.length === 0 && <p className="text-muted">{t("noMatch")}</p>}
      {found && found.length > 0 && (
        <ul className="max-h-48 space-y-1 overflow-y-auto">
          {found.map((c) => (
            <li key={c.value}>
              <label className="flex items-center gap-2">
                <input
                  type="radio"
                  name={name}
                  checked={chosen?.value === c.value}
                  onChange={() => onChoose(c)}
                />
                <span dir="auto">{c.label}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {chosen && (
        <p className="text-muted" dir="auto">
          {t("chosen", { label: chosen.label })}
        </p>
      )}
    </fieldset>
  );
}

/**
 * A link a person makes: a kind, then a searchable picker for each of its two ends. The link
 * is confirmed at once. A pair that is linked already is named with that link's status.
 */
export function ManualLinkForm({
  projectId,
  onCreated,
}: {
  projectId: string;
  onCreated: () => void;
}) {
  const t = useTranslations("pmo.links");
  const toNotice = usePmoErrorNotice();
  const [kind, setKind] = useState<LinkKind | "">("");
  const [ends, setEnds] = useState<[Choice | null, Choice | null]>([null, null]);
  const [saving, setSaving] = useState(false);
  const [created, setCreated] = useState(false);
  const [exists, setExists] = useState<string | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [left, right] = ends;

  const submit = () => {
    if (!kind || !left || !right) return;
    const [l, r] = LINK_ENDS[kind];
    const body: LinkIn = { kind, [l.field]: left.value, [r.field]: right.value };
    setSaving(true);
    setCreated(false);
    setExists(null);
    setError(null);
    pmoApi
      .createLink(projectId, body)
      .then(() => {
        setCreated(true);
        setEnds([null, null]);
        onCreated();
      })
      .catch((err) => {
        if (err instanceof ApiError && err.code === "link_exists") {
          setExists(err.existingStatus ?? "");
        } else {
          setError(toNotice(err));
        }
      })
      .finally(() => setSaving(false));
  };

  const statusWord = (status: string) =>
    t.has(`statuses.${status}`) ? t(`statuses.${status}` as "statuses.proposed") : status;

  return (
    <section
      data-testid="manual-link"
      aria-labelledby="pmo-manual-link"
      className="space-y-3 rounded-sm bg-surface p-3 text-sm"
    >
      <h3 id="pmo-manual-link" className="font-display text-base font-medium">
        {t("manual.title")}
      </h3>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label className="flex w-fit flex-col gap-1">
          {t("manual.kind")}
          <select
            className={field}
            value={kind}
            onChange={(e) => {
              setKind(e.target.value as LinkKind | "");
              setEnds([null, null]);
              setCreated(false);
              setExists(null);
            }}
          >
            <option value="">{t("manual.chooseKind")}</option>
            {LINK_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`kinds.${k}`)}
              </option>
            ))}
          </select>
        </label>
        {kind && (
          <div className="grid gap-4 md:grid-cols-2">
            {LINK_ENDS[kind].map((end, i) => (
              <RecordPicker
                key={`${kind}-${i}`}
                projectId={projectId}
                type={end.type}
                chosen={ends[i]}
                onChoose={(c) => {
                  setEnds((now) => (i === 0 ? [c, now[1]] : [now[0], c]));
                  setCreated(false);
                  setExists(null);
                }}
              />
            ))}
          </div>
        )}
        <button type="submit" className={primary} disabled={saving || !kind || !left || !right}>
          {saving ? t("manual.saving") : t("manual.create")}
        </button>
      </form>
      {created && <p role="status">{t("manual.created")}</p>}
      {exists !== null && (
        <p
          data-testid="link-exists"
          role="alert"
          className="rounded-sm border-s-4 border-s-urgent p-2"
        >
          {t("manual.exists", { status: statusWord(exists) })}
        </p>
      )}
      {error && <Notice notice={error} />}
    </section>
  );
}
