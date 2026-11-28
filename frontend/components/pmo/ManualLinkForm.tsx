"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import {
  LINK_ENDS,
  LINK_KINDS,
  PICKER_DEBOUNCE_MS,
  PICKER_LIMIT,
  PICKER_MIN_CHARS,
  pmoApi,
  type LinkEndType,
  type LinkIn,
  type LinkKind,
} from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field, FIELD_CLASS } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";

import { Notice } from "./ui";

type Choice = { value: string; label: string };
/** The matches, or `null` when activities cannot be searched: no schedule update yet. */
type Found = Choice[] | null;

const label = (code: string, name: string | null) => (name ? `${code} — ${name}` : code);

/**
 * At most PICKER_LIMIT records of one end type that match `q` (code, number, name or subject),
 * searched by the backend. Activities are picked from `latestUpdate`, the latest update by data
 * date (as earned value counts them).
 */
async function findRecords(
  projectId: string,
  type: LinkEndType,
  q: string,
  latestUpdate: () => Promise<string | null>,
): Promise<Found> {
  switch (type) {
    case "activity": {
      const updateId = await latestUpdate();
      if (!updateId) return null;
      const page = await pmoApi.listActivities(updateId, q, PICKER_LIMIT);
      return page.items.map((a) => ({ value: a.code, label: label(a.code, a.name) }));
    }
    case "cost_element": {
      const found = await pmoApi.searchCostElements(projectId, q, PICKER_LIMIT);
      return found.map((e) => ({ value: e.cost_element_id, label: label(e.code, e.name) }));
    }
    case "mail": {
      const page = await pmoApi.listMail(projectId, { q }, 0, PICKER_LIMIT);
      return page.items.map((m) => ({ value: m.id, label: label(m.mail_number, m.subject) }));
    }
    case "unifier_record": {
      const page = await pmoApi.listChangeRecords(projectId, { q }, 0, PICKER_LIMIT);
      return page.items.map((r) => ({ value: r.id, label: label(r.record_number, r.title) }));
    }
  }
}

/**
 * A search box for one end of the link and the matching records to choose from. It searches
 * PICKER_DEBOUNCE_MS after the last key once the text has PICKER_MIN_CHARS characters.
 */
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
  const [found, setFound] = useState<Found | undefined>(undefined);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const latest = useRef<Promise<string | null> | null>(null);
  const term = q.trim();
  const enough = term.length >= PICKER_MIN_CHARS;

  useEffect(() => {
    if (!enough) return;
    let cancelled = false;
    const latestUpdate = () => {
      // one schedule lookup per picker, not one per search
      latest.current ??= pmoApi
        .listScheduleUpdates(projectId)
        .then(
          (updates) =>
            [...updates].sort((a, b) => b.data_date.localeCompare(a.data_date))[0]?.id ?? null,
        )
        .catch((err) => {
          latest.current = null;
          throw err;
        });
      return latest.current;
    };
    const timer = setTimeout(() => {
      findRecords(projectId, type, term, latestUpdate)
        .then((f) => {
          if (cancelled) return;
          setFound(f);
          setError(null);
        })
        .catch((err) => !cancelled && setError(toNotice(err)));
    }, PICKER_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [projectId, type, term, enough, toNotice]);

  const shown = enough ? found : undefined;
  return (
    <fieldset className="space-y-2">
      <legend className="font-medium">{t(`ends.${type}`)}</legend>
      <input
        type="search"
        aria-label={t(`ends.${type}`)}
        placeholder={t("searchHint")}
        className={FIELD_CLASS}
        dir="auto"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setFound(undefined);
        }}
      />
      {!enough && (
        <p className="text-xs text-muted">{t("minChars", { count: PICKER_MIN_CHARS })}</p>
      )}
      {error && <Notice notice={error} />}
      {shown === null && <p className="text-muted">{t("noSchedule")}</p>}
      {shown && shown.length === 0 && <p className="text-muted">{t("noMatch")}</p>}
      {shown && shown.length > 0 && (
        <ul className="max-h-48 space-y-1 overflow-y-auto">
          {shown.map((c) => (
            <li key={c.value}>
              <label className="flex min-h-11 items-center gap-2">
                <input
                  type="radio"
                  className="size-5"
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
      {shown && shown.length >= PICKER_LIMIT && (
        <p data-testid="picker-more" className="text-xs text-muted">
          {t("refine", { count: PICKER_LIMIT })}
        </p>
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
  const codes = useTranslations("pmo.codes");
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
    <section data-testid="manual-link" aria-labelledby="pmo-manual-link">
      <Card className="space-y-3 p-4 text-sm">
        <h2 id="pmo-manual-link" className="font-display text-lg font-semibold">
          {t("manual.title")}
        </h2>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <Field
            as="select"
            label={t("manual.kind")}
            wrapperClassName="w-fit"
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
          </Field>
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
          <Button kind="brass" type="submit" disabled={saving || !kind || !left || !right}>
            {saving ? t("manual.saving") : t("manual.create")}
          </Button>
        </form>
        {created && <p role="status">{t("manual.created")}</p>}
        {exists !== null && (
          <p data-testid="link-exists" role="alert" className={NOTICE.error}>
            {exists ? t("manual.exists", { status: statusWord(exists) }) : codes("link_exists")}
          </p>
        )}
        {error && <Notice notice={error} />}
      </Card>
    </section>
  );
}
