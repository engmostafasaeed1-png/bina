"use client";

import { useTranslations } from "next-intl";
import { createContext, Fragment, useContext, type ReactNode } from "react";

import { Link } from "@/i18n/navigation";
import type { PmoRef } from "@/lib/pmo-agent-api";

/** A sentence of the answer with a figure no result of the turn backs (offsets in code points). */
export type PmoFigureFlag = { start: number; end: number; sentence?: string; figures?: string[] };

type Segment = { text: string; flagged: boolean };

/** `Assessment:` / `تقدير:` at the start of a line marks a judgement or projection. */
const ASSESSMENT = /^\s*(?:Assessment|تقدير)\s*[:：]\s*/;
/** A `[...]` citation or `**bold**` run. */
const TOKEN = /\[([^[\]\n]{1,40})\]|\*\*([^*\n]+)\*\*/g;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^[\s|:-]+$/;

/** The flags as far as they are usable: whole numbers inside the text, in order, not overlapping. */
export function cleanFlags(flags: readonly unknown[], length: number): PmoFigureFlag[] {
  const good = flags.filter(
    (f): f is PmoFigureFlag =>
      typeof f === "object" &&
      f !== null &&
      Number.isInteger((f as PmoFigureFlag).start) &&
      Number.isInteger((f as PmoFigureFlag).end) &&
      (f as PmoFigureFlag).start >= 0 &&
      (f as PmoFigureFlag).end > (f as PmoFigureFlag).start &&
      (f as PmoFigureFlag).end <= length,
  );
  const out: PmoFigureFlag[] = [];
  let at = 0;
  for (const f of good.sort((a, b) => a.start - b.start)) {
    if (f.start < at) continue;
    out.push(f);
    at = f.end;
  }
  return out;
}

/** One line cut into plain and flagged runs; `from` is the line's first code point in the text. */
function lineSegments(chars: string[], from: number, flags: readonly PmoFigureFlag[]): Segment[] {
  const to = from + chars.length;
  const out: Segment[] = [];
  let at = from;
  for (const f of flags) {
    if (f.end <= from || f.start >= to) continue;
    const start = Math.max(f.start, from);
    const end = Math.min(f.end, to);
    if (start > at)
      out.push({ text: chars.slice(at - from, start - from).join(""), flagged: false });
    out.push({ text: chars.slice(start - from, end - from).join(""), flagged: true });
    at = end;
  }
  if (at < to) out.push({ text: chars.slice(at - from).join(""), flagged: false });
  return out;
}

/** Drops the first `count` code points of the runs (the `Assessment:` words, shown as a label). */
function dropPrefix(segments: Segment[], count: number): Segment[] {
  let left = count;
  const out: Segment[] = [];
  for (const s of segments) {
    const chars = Array.from(s.text);
    if (left >= chars.length) {
      left -= chars.length;
      continue;
    }
    out.push({ ...s, text: chars.slice(left).join("") });
    left = 0;
  }
  return out;
}

/** True while the answer is still being written: its refs have not arrived, so a citation is not yet "unknown". */
const RefsPending = createContext(false);

/** The record a citation stands for: an own entry of `refs` whose link stays inside the app. */
export function refFor(refs: Record<string, PmoRef>, id: string): PmoRef | null {
  for (const key of [id, id.replace(/\s+p\.\d+$/, "")]) {
    if (!Object.hasOwn(refs, key)) continue;
    const ref = refs[key];
    if (
      ref &&
      typeof ref.href === "string" &&
      ref.href.startsWith("/") &&
      !ref.href.startsWith("//")
    )
      return ref;
  }
  return null;
}

/** `[A:A1]` as a link to its record (the id of a page, `D3 p.4`, falls back to the document). */
function Citation({ id, refs }: { id: string; refs: Record<string, PmoRef> }) {
  const t = useTranslations("pmoAgent");
  const pending = useContext(RefsPending);
  const ref = refFor(refs, id);
  if (ref) {
    return (
      <Link
        href={ref.href}
        title={ref.label}
        className="mx-0.5 rounded-full bg-tint-lapis px-1.5 py-px align-baseline text-[0.8em] font-medium text-on-lapis no-underline hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
      >
        {id}
      </Link>
    );
  }
  if (pending) return <span className="text-muted">[{id}]</span>;
  return (
    <span title={t("unknownRef")} className="text-muted">
      [{id}]
    </span>
  );
}

/** Text with its citations as links and its `**bold**` runs. */
function Inline({ text, refs }: { text: string; refs: Record<string, PmoRef> }) {
  const parts: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(TOKEN)) {
    const index = m.index ?? 0;
    if (index > at) parts.push(text.slice(at, index));
    parts.push(
      m[1] !== undefined ? (
        <Citation key={index} id={m[1].trim()} refs={refs} />
      ) : (
        <strong key={index}>{m[2]}</strong>
      ),
    );
    at = index + m[0].length;
  }
  if (at < text.length) parts.push(text.slice(at));
  return <>{parts}</>;
}

function Runs({ segments, refs }: { segments: Segment[]; refs: Record<string, PmoRef> }) {
  const t = useTranslations("pmoAgent");
  return (
    <>
      {segments.map((s, i) =>
        s.flagged ? (
          <span
            key={i}
            tabIndex={0}
            title={t("unbacked")}
            data-testid="figure-flag"
            className="underline decoration-amber decoration-wavy decoration-1 underline-offset-4 focus-visible:outline-2 focus-visible:outline-lapis"
          >
            <Inline text={s.text} refs={refs} />
            <span className="sr-only"> ({t("unbacked")})</span>
          </span>
        ) : (
          <Fragment key={i}>
            <Inline text={s.text} refs={refs} />
          </Fragment>
        ),
      )}
    </>
  );
}

/** The cells of a table row, each with its first code point in the text (for the flags). */
function cellsOf(row: string, from: number): { chars: string[]; from: number }[] {
  const chars = Array.from(row);
  const cuts: number[] = [];
  chars.forEach((c, i) => c === "|" && cuts.push(i));
  return cuts.slice(0, -1).map((cut, k) => {
    let start = cut + 1;
    let end = cuts[k + 1];
    while (start < end && /\s/.test(chars[start])) start += 1;
    while (end > start && /\s/.test(chars[end - 1])) end -= 1;
    return { chars: chars.slice(start, end), from: from + start };
  });
}

function Cell({
  cell,
  flags,
  refs,
}: {
  cell: { chars: string[]; from: number };
  flags: readonly PmoFigureFlag[];
  refs: Record<string, PmoRef>;
}) {
  return <Runs segments={lineSegments(cell.chars, cell.from, flags)} refs={refs} />;
}

function MarkdownTable({
  rows,
  flags,
  refs,
}: {
  rows: { text: string; from: number }[];
  flags: readonly PmoFigureFlag[];
  refs: Record<string, PmoRef>;
}) {
  const [head, ...rest] = rows.map((r) => cellsOf(r.text, r.from));
  const body = rest.filter(
    (r) => !r.every((c) => TABLE_RULE.test(c.chars.join("")) && c.chars.includes("-")),
  );
  return (
    <div className="overflow-x-auto rounded-[var(--radius-ctl)] border border-line">
      <table className="w-full text-sm">
        <thead className="bg-surface-2 text-xs text-muted">
          <tr>
            {head.map((c, i) => (
              <th key={i} scope="col" className="px-3 py-1.5 text-start font-medium">
                <Cell cell={c} flags={flags} refs={refs} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {body.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j} className="px-3 py-1.5 text-start align-top tabular-nums">
                  <Cell cell={c} flags={flags} refs={refs} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type Block =
  | { kind: "line"; text: string; from: number }
  | { kind: "table"; rows: { text: string; from: number }[] }
  | { kind: "gap" };

function blocksOf(text: string): Block[] {
  const blocks: Block[] = [];
  let from = 0;
  let table: { text: string; from: number }[] = [];
  const flush = () => {
    if (table.length > 0) blocks.push({ kind: "table", rows: table });
    table = [];
  };
  for (const line of text.split("\n")) {
    if (TABLE_ROW.test(line)) {
      const lead = Array.from(line).length - Array.from(line.trimStart()).length;
      table.push({ text: line.trim(), from: from + lead });
    } else {
      flush();
      blocks.push(line.trim() === "" ? { kind: "gap" } : { kind: "line", text: line, from });
    }
    from += Array.from(line).length + 1;
  }
  flush();
  return blocks;
}

/**
 * The agent's answer: each `[id]` citation a link to its record, `Assessment:` lines set apart
 * with a label, sentences with unbacked figures underlined, and markdown tables drawn as tables.
 * Offsets of the flags count code points, as the backend does.
 */
export function PmoAgentAnswer({
  text,
  refs,
  flags,
  pending = false,
}: {
  text: string;
  refs: Record<string, PmoRef>;
  flags: readonly unknown[];
  /** The answer is still being written: its citations are not judged yet. */
  pending?: boolean;
}) {
  const t = useTranslations("pmoAgent");
  const good = cleanFlags(flags, Array.from(text).length);
  const blocks = blocksOf(text);
  return (
    <RefsPending.Provider value={pending}>
      <div className="space-y-2 leading-relaxed" data-testid="answer-text">
        {blocks.map((b, i) => {
          if (b.kind === "gap") return null;
          if (b.kind === "table")
            return <MarkdownTable key={i} rows={b.rows} flags={good} refs={refs} />;
          const chars = Array.from(b.text);
          const segments = lineSegments(chars, b.from, good);
          const prefix = ASSESSMENT.exec(b.text);
          if (prefix) {
            return (
              <div
                key={i}
                data-testid="assessment"
                className="space-y-1 rounded-[var(--radius-ctl)] bg-surface-2 px-3 py-2 text-sm"
              >
                <span className="block text-xs font-semibold uppercase tracking-wide text-muted">
                  {t("assessment")}
                </span>
                <p className="whitespace-pre-wrap">
                  <Runs segments={dropPrefix(segments, Array.from(prefix[0]).length)} refs={refs} />
                </p>
              </div>
            );
          }
          return (
            <p key={i} className="whitespace-pre-wrap">
              <Runs segments={segments} refs={refs} />
            </p>
          );
        })}
      </div>
    </RefsPending.Provider>
  );
}
