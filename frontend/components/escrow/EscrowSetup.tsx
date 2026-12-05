"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscrowAccess } from "@/components/licence/useAccess";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Link } from "@/i18n/navigation";
import {
  escrowApi,
  pctText,
  useEscrowError,
  type AccountIn,
  type CertificateView,
  type EscrowView,
  type ReleaseKind,
  type StageIn,
} from "@/lib/escrow-api";
import { projectHref } from "@/lib/nav";

import { isDecimal, isPct, plainNumber } from "./shared";

type Saved = (view: EscrowView) => void;

function Section({
  id,
  title,
  intro,
  children,
}: {
  id: string;
  title: string;
  intro?: string;
  children: React.ReactNode;
}) {
  return (
    <Card as="section" id={id} aria-labelledby={`${id}-title`} className="space-y-3 p-4">
      <div>
        <h2 id={`${id}-title`} className="font-display text-lg font-semibold">
          {title}
        </h2>
        {intro && <p className="mt-1 text-sm text-muted">{intro}</p>}
      </div>
      {children}
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}

function Status({ text }: { text: string }) {
  return (
    <p role="status" className="text-sm text-muted">
      {text}
    </p>
  );
}

/**
 * The escrow setup: the account (the bank account by its last 4 digits only) and the progress
 * scope, the draw stages as the licence states them, the consultant's certificates, expected
 * progress by hand while the project has no P6 schedule, and where to import one. A reader sees
 * it all without a control to change it.
 */
export function EscrowSetup({
  projectId,
  escrow,
  onSaved,
}: {
  projectId: string;
  escrow: EscrowView;
  onSaved: Saved;
}) {
  const t = useTranslations("escrow.setup");
  const { decide } = useEscrowAccess();
  const hasAccount = escrow.account !== null;
  return (
    <div className="space-y-6">
      {!decide && <p className={NOTICE.info}>{t("readOnly")}</p>}
      {decide ? (
        <AccountForm projectId={projectId} escrow={escrow} onSaved={onSaved} />
      ) : (
        <AccountFacts escrow={escrow} />
      )}
      {decide && !hasAccount && <p className="text-sm text-muted">{t("needAccount")}</p>}
      {hasAccount &&
        (decide ? (
          <StagesEditor
            key={escrow.stages.map((s) => s.id).join()}
            projectId={projectId}
            escrow={escrow}
            onSaved={onSaved}
          />
        ) : (
          <StagesTable escrow={escrow} />
        ))}
      {hasAccount && <Certificates projectId={projectId} escrow={escrow} onSaved={onSaved} />}
      {hasAccount && decide && escrow.expected.source !== "schedule" && (
        <ManualProgress projectId={projectId} escrow={escrow} onSaved={onSaved} />
      )}
      <Section id="p6" title={t("p6.title")} intro={t("p6.body")}>
        <div>
          <Link href={projectHref(projectId, "imports")} className={buttonClass("ghost")}>
            {t("p6.link")}
          </Link>
        </div>
      </Section>
    </div>
  );
}

function AccountFacts({ escrow }: { escrow: EscrowView }) {
  const t = useTranslations("escrow.setup.account");
  const ts = useTranslations("escrow.setup.scope");
  const tn = useTranslations("escrow");
  const a = escrow.account;
  return (
    <Section id="account" title={t("title")}>
      {!a ? (
        <p className="text-muted">{tn("overview.noAccount")}</p>
      ) : (
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Fact label={t("licence")}>
            <bdi>{a.licence_number}</bdi>
          </Fact>
          <Fact label={t("licenceDate")}>
            {a.licence_date ? <DualDate value={a.licence_date} /> : tn("notStated")}
          </Fact>
          <Fact label={t("bank")}>
            <bdi>{a.bank_name}</bdi>
          </Fact>
          <Fact label={t("last4")}>
            {a.account_last4 ? (
              <span dir="ltr">{t("masked", { last4: a.account_last4 })}</span>
            ) : (
              tn("notStated")
            )}
          </Fact>
          <Fact label={t("sellable")}>
            {a.sellable_value ? (
              <Money amount={a.sellable_value} currency="SAR" />
            ) : (
              tn("notStated")
            )}
          </Fact>
          <Fact label={ts("title")}>
            {a.scope_wbs.length === 0 ? ts("whole") : <bdi>{a.scope_wbs.join(", ")}</bdi>}
          </Fact>
        </dl>
      )}
    </Section>
  );
}

const LAST4 = /^[0-9]{4}$/;

function AccountForm({
  projectId,
  escrow,
  onSaved,
}: {
  projectId: string;
  escrow: EscrowView;
  onSaved: Saved;
}) {
  const t = useTranslations("escrow.setup.account");
  const toNotice = useEscrowError();
  const a = escrow.account;
  const [licence, setLicence] = useState(a?.licence_number ?? "");
  const [licenceDate, setLicenceDate] = useState(a?.licence_date ?? "");
  const [bank, setBank] = useState(a?.bank_name ?? "");
  const [last4, setLast4] = useState(a?.account_last4 ?? "");
  const [sellable, setSellable] = useState(a?.sellable_value ? plainNumber(a.sellable_value) : "");
  const [waiting, setWaiting] = useState(String(a?.waiting_days ?? 30));
  const [scope, setScope] = useState<string[]>(a?.scope_wbs ?? []);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  // More than 4 characters or anything but digits is refused at once (an IBAN is never kept);
  // fewer than 4 digits when saving.
  const last4Bad =
    last4 !== "" && (!/^[0-9]*$/.test(last4) || last4.length > 4 || (tried && last4.length < 4));
  const sellableOk = sellable === "" || isDecimal(sellable, 4);
  const waitingOk = /^\d{1,3}$/.test(waiting) && Number(waiting) <= 365;
  const required = licence.trim() !== "" && bank.trim() !== "";
  const valid = required && (last4 === "" || LAST4.test(last4)) && sellableOk && waitingOk;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setSaved(false);
    if (!valid) return;
    setBusy(true);
    setError(null);
    const body: AccountIn = {
      regime: "sa_wafi",
      licence_number: licence.trim(),
      licence_date: licenceDate || null,
      bank_name: bank.trim(),
      account_last4: last4 || null,
      currency: "SAR",
      sellable_value: sellable || null,
      scope_wbs: scope,
      waiting_days: Number(waiting),
      sales_ahead_points: a?.sales_ahead_points ?? "20",
      tolerance_pct: a?.tolerance_pct ?? "0.5",
      tolerance_min: a?.tolerance_min ?? "10000",
    };
    try {
      onSaved(await escrowApi.saveAccount(projectId, body));
      setSaved(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      as="form"
      id="account"
      aria-labelledby="account-title"
      onSubmit={(e) => void save(e)}
      className="space-y-3 p-4"
    >
      <h2 id="account-title" className="font-display text-lg font-semibold">
        {t("title")}
      </h2>
      <p className="text-sm text-muted">{t("currency")}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field
          label={t("licence")}
          dir="auto"
          autoComplete="off"
          maxLength={100}
          value={licence}
          onChange={(e) => setLicence(e.target.value)}
          error={tried && !licence.trim() ? t("required") : undefined}
        />
        <Field
          label={t("licenceDate")}
          type="date"
          value={licenceDate}
          onChange={(e) => setLicenceDate(e.target.value)}
        />
        <Field
          label={t("bank")}
          dir="auto"
          maxLength={200}
          value={bank}
          onChange={(e) => setBank(e.target.value)}
          error={tried && !bank.trim() ? t("required") : undefined}
        />
        <Field
          label={t("last4")}
          hint={t("last4Hint")}
          inputMode="numeric"
          dir="ltr"
          autoComplete="off"
          value={last4}
          onChange={(e) => setLast4(e.target.value.trim())}
          error={last4Bad ? t("last4Invalid") : undefined}
        />
        <Field
          label={t("sellable")}
          inputMode="decimal"
          dir="ltr"
          value={sellable}
          onChange={(e) => setSellable(e.target.value.trim())}
          error={sellableOk ? undefined : t("amountInvalid")}
        />
        <Field
          label={t("waiting")}
          inputMode="numeric"
          dir="ltr"
          value={waiting}
          onChange={(e) => setWaiting(e.target.value.trim())}
          error={waitingOk ? undefined : t("waitingInvalid")}
        />
      </div>
      <ScopePicker escrow={escrow} scope={scope} onChange={setScope} />
      {error && <Notice notice={error} />}
      {saved && <Status text={t("saved")} />}
      <Button kind="brass" type="submit" disabled={busy}>
        {busy ? t("saving") : t("save")}
      </Button>
    </Card>
  );
}

/**
 * The progress scope: the WBS nodes of the latest schedule update to tick, and any code typed
 * in (all of it typed while the project has no schedule). None chosen: the whole schedule.
 */
function ScopePicker({
  escrow,
  scope,
  onChange,
}: {
  escrow: EscrowView;
  scope: string[];
  onChange: (scope: string[]) => void;
}) {
  const t = useTranslations("escrow.setup.scope");
  const [typed, setTyped] = useState("");
  const fromUpdate =
    escrow.expected.source === "schedule"
      ? escrow.expected.nodes
          .filter((n) => n.wbs_code !== null && !escrow.expected.missing_codes.includes(n.wbs_code))
          .map((n) => ({ code: n.wbs_code as string, name: n.name }))
      : [];
  const known = new Set(fromUpdate.map((n) => n.code));
  const others = scope.filter((c) => !known.has(c));
  const toggle = (code: string, on: boolean) =>
    onChange(on ? [...scope, code] : scope.filter((c) => c !== code));
  const add = () => {
    const code = typed.trim();
    if (code && !scope.includes(code)) onChange([...scope, code]);
    setTyped("");
  };
  return (
    <fieldset className="space-y-2">
      <legend className="font-medium">{t("title")}</legend>
      <p className="text-sm text-muted">{t("intro")}</p>
      {fromUpdate.length > 0 ? (
        <div className="space-y-1">
          <p className="text-xs text-muted">{t("fromUpdate")}</p>
          {fromUpdate.map((n) => (
            <label key={n.code} className="flex min-h-11 items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={scope.includes(n.code)}
                onChange={(e) => toggle(n.code, e.target.checked)}
                className="size-4 accent-lapis"
              />
              <span dir="ltr" className="tabular-nums">
                {n.code}
              </span>
              {n.name && n.name !== n.code && <bdi className="text-muted">{n.name}</bdi>}
            </label>
          ))}
        </div>
      ) : (
        <p className="text-xs text-muted">{t("freeText")}</p>
      )}
      {others.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {others.map((code) => (
            <li
              key={code}
              className="inline-flex items-center gap-1 rounded-full border border-line bg-surface py-1 ps-3 pe-1 text-sm"
            >
              <span dir="ltr">{code}</span>
              <button
                type="button"
                aria-label={t("remove", { code })}
                title={t("remove", { code })}
                onClick={() => toggle(code, false)}
                className="min-h-8 min-w-8 rounded-full text-muted hover:bg-page"
              >
                <span aria-hidden="true">×</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <Field
          label={t("code")}
          dir="ltr"
          autoComplete="off"
          maxLength={100}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              add();
            }
          }}
        />
        <Button kind="ghost" onClick={add} disabled={!typed.trim()}>
          {t("add")}
        </Button>
      </div>
      {scope.length === 0 && <p className="text-sm text-muted">{t("whole")}</p>}
    </fieldset>
  );
}

// --- Stages --------------------------------------------------------------------------------

type Row = {
  key: string;
  id: string | null;
  name: string;
  wbs: string;
  threshold: string;
  kind: ReleaseKind;
  /** The share as typed in the current mode: cumulative, or this stage's own. */
  share: string;
  amount: string;
};
type Mode = "cumulative" | "perStage";

/** A percentage in hundredths, so adding shares never drifts ("10.1" + "20.2" = 3030). */
const hundredths = (v: string): number => (isPct(v) ? Math.round(Number(v) * 100) : 0);
const fromHundredths = (h: number): string => String(h / 100);

/** Each share row's cumulative share, in hundredths, for the rows as typed in `mode`. */
function cumulativeOf(rows: readonly Row[], mode: Mode): (number | null)[] {
  let total = 0;
  return rows.map((r) => {
    if (r.kind !== "cumulative_share") return null;
    if (mode === "cumulative") return hundredths(r.share);
    total += hundredths(r.share);
    return total;
  });
}

let rowSeq = 0;
const newKey = () => `new-${++rowSeq}`;

function StagesEditor({
  projectId,
  escrow,
  onSaved,
}: {
  projectId: string;
  escrow: EscrowView;
  onSaved: Saved;
}) {
  const t = useTranslations("escrow.setup.stages");
  const locale = useLocale();
  const toNotice = useEscrowError();
  const modeName = useId();
  const [mode, setMode] = useState<Mode>("cumulative");
  const [rows, setRows] = useState<Row[]>(() =>
    escrow.stages.map((s) => ({
      key: s.id,
      id: s.id,
      name: s.name,
      wbs: s.wbs_code ?? "",
      threshold: plainNumber(s.threshold_pct),
      kind: s.release_kind,
      share: plainNumber(s.release_share_pct),
      amount: plainNumber(s.release_amount),
    })),
  );
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const cumulative = cumulativeOf(rows, mode);
  const rowValid = (r: Row) =>
    r.name.trim() !== "" &&
    isPct(r.threshold) &&
    (r.kind === "cumulative_share" ? isPct(r.share) : isDecimal(r.amount, 4));
  const allValid = rows.every(rowValid);
  const overHundred = cumulative.some((c) => c !== null && c > 10000);

  /** Shares typed one way, shown the other: cumulative ↔ each stage's own. */
  function switchMode(to: Mode) {
    if (to === mode) return;
    const cum = cumulativeOf(rows, mode);
    let previous = 0;
    setRows(
      rows.map((r, i) => {
        if (r.kind !== "cumulative_share") return r;
        const c = cum[i] ?? 0;
        const share = to === "perStage" ? c - previous : c;
        previous = c;
        return r.share === "" ? r : { ...r, share: fromHundredths(share) };
      }),
    );
    setMode(to);
  }

  const update = (key: string, change: Partial<Row>) =>
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...change } : r)));
  const move = (i: number, by: -1 | 1) =>
    setRows((rs) => {
      const j = i + by;
      if (j < 0 || j >= rs.length) return rs;
      const out = [...rs];
      [out[i], out[j]] = [out[j], out[i]];
      return out;
    });

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setSaved(false);
    if (!allValid || overHundred) return;
    setBusy(true);
    setError(null);
    const body: StageIn[] = rows.map((r, i) => ({
      ...(r.id ? { id: r.id } : {}),
      name: r.name.trim(),
      wbs_code: r.wbs.trim() || null,
      threshold_pct: r.threshold,
      release_kind: r.kind,
      release_share_pct: r.kind === "cumulative_share" ? fromHundredths(cumulative[i] ?? 0) : null,
      release_amount: r.kind === "fixed_amount" ? r.amount : null,
    }));
    try {
      onSaved(await escrowApi.saveStages(projectId, body));
      setSaved(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      as="form"
      id="stages"
      aria-labelledby="stages-title"
      onSubmit={(e) => void save(e)}
      className="space-y-3 p-4"
    >
      <div>
        <h2 id="stages-title" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("intro")}</p>
      </div>
      <fieldset className="flex flex-wrap items-center gap-4">
        <legend className="mb-1 text-sm text-muted">{t("mode")}</legend>
        {(["cumulative", "perStage"] as const).map((m) => (
          <label key={m} className="flex min-h-11 items-center gap-2 text-sm">
            <input
              type="radio"
              name={modeName}
              checked={mode === m}
              onChange={() => switchMode(m)}
              className="size-4 accent-lapis"
            />
            {m === "cumulative" ? t("modeCumulative") : t("modePerStage")}
          </label>
        ))}
      </fieldset>
      {rows.length === 0 && <p className="text-muted">{t("none")}</p>}
      <ol className="space-y-3">
        {rows.map((r, i) => (
          <li
            key={r.key}
            data-testid="stage-row"
            className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-3"
          >
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Field
                label={t("name")}
                dir="auto"
                maxLength={200}
                value={r.name}
                onChange={(e) => update(r.key, { name: e.target.value })}
                wrapperClassName="lg:col-span-2"
              />
              <Field
                label={t("threshold")}
                inputMode="decimal"
                dir="ltr"
                value={r.threshold}
                onChange={(e) => update(r.key, { threshold: e.target.value.trim() })}
              />
              <Field
                label={t("wbs")}
                dir="ltr"
                maxLength={100}
                value={r.wbs}
                onChange={(e) => update(r.key, { wbs: e.target.value })}
              />
              <Field
                as="select"
                label={t("kind")}
                value={r.kind}
                onChange={(e) => update(r.key, { kind: e.target.value as ReleaseKind })}
              >
                {(["cumulative_share", "fixed_amount"] as const).map((k) => (
                  <option key={k} value={k}>
                    {t(`kinds.${k}`)}
                  </option>
                ))}
              </Field>
              {r.kind === "cumulative_share" ? (
                <>
                  <Field
                    label={mode === "perStage" ? t("stageShare") : t("share")}
                    inputMode="decimal"
                    dir="ltr"
                    value={r.share}
                    onChange={(e) => update(r.key, { share: e.target.value.trim() })}
                  />
                  {mode === "perStage" && (
                    <div className="flex flex-col gap-1">
                      <span className="text-sm text-muted">{t("cumulative")}</span>
                      <output
                        data-testid="stage-cumulative"
                        className="flex min-h-11 items-center font-medium tabular-nums"
                      >
                        {pctText(fromHundredths(cumulative[i] ?? 0), locale)}
                      </output>
                    </div>
                  )}
                </>
              ) : (
                <Field
                  label={t("amount")}
                  inputMode="decimal"
                  dir="ltr"
                  value={r.amount}
                  onChange={(e) => update(r.key, { amount: e.target.value.trim() })}
                />
              )}
            </div>
            {tried && !rowValid(r) && (
              <p role="alert" className="text-xs text-on-red">
                {t("invalid")}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              <Button kind="ghost" onClick={() => move(i, -1)} disabled={i === 0}>
                {t("up")}
              </Button>
              <Button kind="ghost" onClick={() => move(i, 1)} disabled={i === rows.length - 1}>
                {t("down")}
              </Button>
              <Button
                kind="ghost"
                onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))}
              >
                {t("remove")}
              </Button>
            </div>
          </li>
        ))}
      </ol>
      {overHundred && (
        <p role="alert" className={NOTICE.warn}>
          {t("overHundred")}
        </p>
      )}
      {error && <Notice notice={error} />}
      {saved && <Status text={t("saved")} />}
      <div className="flex flex-wrap gap-2">
        <Button
          kind="ghost"
          onClick={() =>
            setRows((rs) => [
              ...rs,
              {
                key: newKey(),
                id: null,
                name: "",
                wbs: "",
                threshold: "",
                kind: "cumulative_share",
                share: "",
                amount: "",
              },
            ])
          }
        >
          {t("add")}
        </Button>
        <Button kind="brass" type="submit" disabled={busy}>
          {busy ? t("saving") : t("save")}
        </Button>
      </div>
    </Card>
  );
}

function StagesTable({ escrow }: { escrow: EscrowView }) {
  const t = useTranslations("escrow.setup.stages");
  const locale = useLocale();
  const columns: Column<EscrowView["stages"][number]>[] = [
    { key: "name", header: t("name"), cell: (s) => <bdi>{s.name}</bdi> },
    {
      key: "threshold",
      header: t("threshold"),
      cell: (s) => pctText(s.threshold_pct, locale),
      cellClass: "tabular-nums",
    },
    {
      key: "release",
      header: t("kind"),
      cell: (s) =>
        s.release_kind === "cumulative_share" ? (
          `${t("kinds.cumulative_share")}: ${pctText(s.release_share_pct, locale) ?? "—"}`
        ) : (
          <>
            {t("kinds.fixed_amount")}: <Money amount={s.release_amount} currency="SAR" />
          </>
        ),
    },
    {
      key: "wbs",
      header: t("wbs"),
      cell: (s) => (s.wbs_code ? <span dir="ltr">{s.wbs_code}</span> : "—"),
    },
  ];
  return (
    <Section id="stages" title={t("title")} intro={t("intro")}>
      {escrow.stages.length === 0 ? (
        <p className="text-muted">{t("none")}</p>
      ) : (
        <DataTable
          caption={t("title")}
          columns={columns}
          rows={escrow.stages}
          rowKey={(s) => s.id}
        />
      )}
    </Section>
  );
}

// --- Certificates and expected progress by hand ----------------------------------------------

function Certificates({
  projectId,
  escrow,
  onSaved,
}: {
  projectId: string;
  escrow: EscrowView;
  onSaved: Saved;
}) {
  const t = useTranslations("escrow.setup.certificates");
  const locale = useLocale();
  const toNotice = useEscrowError();
  const { decide } = useEscrowAccess();
  const [error, setError] = useState<ErrorNotice | null>(null);
  const rows = [...escrow.certificates].sort(
    (a, b) => b.issued_on.localeCompare(a.issued_on) || b.created_at.localeCompare(a.created_at),
  );
  const columns: Column<CertificateView>[] = [
    {
      key: "issued",
      header: t("issuedOn"),
      cell: (c) => <DualDate value={c.issued_on} />,
      cellClass: "tabular-nums",
    },
    { key: "by", header: t("issuedBy"), cell: (c) => <bdi>{c.issued_by}</bdi> },
    {
      key: "scope",
      header: t("scope"),
      cell: (c) => (c.wbs_code ? <span dir="ltr">{c.wbs_code}</span> : t("wholeProject")),
    },
    {
      key: "pct",
      header: t("pct"),
      cell: (c) => pctText(c.certified_pct, locale),
      cellClass: "tabular-nums",
    },
    {
      key: "file",
      header: t("file"),
      cell: (c) =>
        c.file_id ? (
          <button
            type="button"
            className="text-lapis underline underline-offset-2"
            onClick={() =>
              void escrowApi
                .downloadFile(c.file_id as string, `certificate-${c.issued_on}`)
                .catch((err) => setError(toNotice(err)))
            }
          >
            {t("download")}
          </button>
        ) : (
          "—"
        ),
    },
  ];
  return (
    <Section id="certificates" title={t("title")} intro={t("intro")}>
      {rows.length === 0 ? (
        <p className="text-muted">{t("none")}</p>
      ) : (
        <div className="-mx-4 overflow-hidden">
          <DataTable caption={t("caption")} columns={columns} rows={rows} rowKey={(c) => c.id} />
        </div>
      )}
      {error && <Notice notice={error} />}
      {decide && <CertificateForm projectId={projectId} onSaved={onSaved} />}
    </Section>
  );
}

function CertificateForm({ projectId, onSaved }: { projectId: string; onSaved: Saved }) {
  const t = useTranslations("escrow.setup.certificates");
  const toNotice = useEscrowError();
  const [issuedOn, setIssuedOn] = useState("");
  const [issuedBy, setIssuedBy] = useState("");
  const [wbs, setWbs] = useState("");
  const [pct, setPct] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const valid = issuedOn !== "" && issuedBy.trim() !== "" && isPct(pct);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setAdded(false);
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      const uploaded = file
        ? await escrowApi.uploadEscrowFile(projectId, "certificate", file)
        : null;
      await escrowApi.addCertificate(projectId, {
        issued_on: issuedOn,
        issued_by: issuedBy.trim(),
        wbs_code: wbs.trim() || null,
        certified_pct: pct,
        file_id: uploaded?.id ?? null,
      });
      onSaved(await escrowApi.getEscrow(projectId));
      setIssuedOn("");
      setIssuedBy("");
      setWbs("");
      setPct("");
      setFile(null);
      setFileKey((k) => k + 1);
      setTried(false);
      setAdded(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(e) => void add(e)} className="space-y-3 border-t border-line pt-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field
          label={t("issuedOn")}
          type="date"
          value={issuedOn}
          onChange={(e) => setIssuedOn(e.target.value)}
        />
        <Field
          label={t("issuedBy")}
          dir="auto"
          maxLength={200}
          value={issuedBy}
          onChange={(e) => setIssuedBy(e.target.value)}
        />
        <Field
          label={t("pct")}
          inputMode="decimal"
          dir="ltr"
          value={pct}
          onChange={(e) => setPct(e.target.value.trim())}
        />
        <Field
          label={t("wbs")}
          dir="ltr"
          maxLength={100}
          value={wbs}
          onChange={(e) => setWbs(e.target.value)}
        />
        <label className="flex flex-col gap-1 text-sm text-muted lg:col-span-2">
          {t("file")}
          <input
            key={fileKey}
            type="file"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="text-sm text-text"
          />
        </label>
      </div>
      {tried && !valid && (
        <p role="alert" className="text-xs text-on-red">
          {t("invalid")}
        </p>
      )}
      {error && <Notice notice={error} />}
      {added && <Status text={t("added")} />}
      <Button kind="brass" type="submit" disabled={busy}>
        {busy ? t("adding") : t("add")}
      </Button>
    </form>
  );
}

function ManualProgress({
  projectId,
  escrow,
  onSaved,
}: {
  projectId: string;
  escrow: EscrowView;
  onSaved: Saved;
}) {
  const t = useTranslations("escrow.setup.manual");
  const toNotice = useEscrowError();
  const [asOf, setAsOf] = useState("");
  const [wbs, setWbs] = useState("");
  const [pct, setPct] = useState("");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const valid = asOf !== "" && isPct(pct);
  const codes = escrow.account?.scope_wbs ?? [];

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setSaved(false);
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      onSaved(
        await escrowApi.addManualProgress(projectId, {
          as_of: asOf,
          wbs_code: wbs || null,
          expected_pct: pct,
        }),
      );
      setPct("");
      setTried(false);
      setSaved(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      as="form"
      id="manual"
      aria-labelledby="manual-title"
      onSubmit={(e) => void save(e)}
      className="space-y-3 p-4"
    >
      <div>
        <h2 id="manual-title" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("intro")}</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field
          label={t("asOf")}
          type="date"
          value={asOf}
          onChange={(e) => setAsOf(e.target.value)}
        />
        {codes.length > 0 ? (
          <Field as="select" label={t("wbs")} value={wbs} onChange={(e) => setWbs(e.target.value)}>
            <option value="">—</option>
            {codes.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Field>
        ) : (
          <Field
            label={t("wbs")}
            dir="ltr"
            maxLength={100}
            value={wbs}
            onChange={(e) => setWbs(e.target.value.trim())}
          />
        )}
        <Field
          label={t("pct")}
          inputMode="decimal"
          dir="ltr"
          value={pct}
          onChange={(e) => setPct(e.target.value.trim())}
        />
      </div>
      {tried && !valid && (
        <p role="alert" className="text-xs text-on-red">
          {t("invalid")}
        </p>
      )}
      {error && <Notice notice={error} />}
      {saved && <Status text={t("saved")} />}
      <Button kind="brass" type="submit" disabled={busy}>
        {busy ? t("saving") : t("save")}
      </Button>
    </Card>
  );
}
