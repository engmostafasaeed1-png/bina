"use client";

import { ArrowRight, Lightbulb, Sparkles, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId } from "react";

import { Link } from "@/i18n/navigation";
import { setFolded, useGuideFolded } from "@/lib/guide-state";
import { GUIDES, stepHref, type GuideKey } from "@/lib/guides";

/**
 * The small button beside a screen's title that opens its guide again once folded. Nothing is
 * shown while the guide is open, or before the browser's choice is known.
 */
export function GuideToggle({ screen }: { screen: GuideKey }) {
  const t = useTranslations("guide");
  const folded = useGuideFolded(screen);
  if (folded !== true) return null;
  return (
    <button
      type="button"
      onClick={() => setFolded(screen, false)}
      className="inline-flex min-h-11 items-center gap-1.5 rounded-ctl border border-line bg-surface px-3 text-sm text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
    >
      <Lightbulb size={16} aria-hidden="true" className="text-brass" />
      {t("show")}
    </button>
  );
}

/**
 * "How this screen helps you": the value the screen gives, what the person will see, and three
 * numbered steps to get there (some with a link). Open until folded with "Got it"; the choice is
 * kept per screen in this browser.
 */
export function ScreenGuide({ screen, projectId }: { screen: GuideKey; projectId?: string }) {
  const t = useTranslations("guide");
  const g = useTranslations(`guide.${screen}`);
  const folded = useGuideFolded(screen);
  const headingId = useId();
  if (folded !== false) return null;

  const steps = GUIDES[screen].steps.map((href, i) => ({
    n: i + 1,
    title: g(`s${i + 1}`),
    body: g(`s${i + 1}Body`),
    href: stepHref(href, projectId),
  }));

  return (
    <section
      aria-labelledby={headingId}
      data-testid="screen-guide"
      className="relative mb-6 overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface transition-opacity duration-200 starting:opacity-0 motion-reduce:transition-none"
    >
      <div
        aria-hidden="true"
        className="absolute inset-y-0 start-0 w-1 bg-[linear-gradient(180deg,var(--color-lapis),var(--color-teal))]"
      />
      <div className="flex items-center justify-between gap-3 border-b border-line bg-tint-lapis/60 px-5 py-2.5">
        <h2
          id={headingId}
          className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-lapis"
        >
          <Sparkles size={14} aria-hidden="true" />
          {t("heading")}
        </h2>
        <button
          type="button"
          onClick={() => setFolded(screen, true)}
          className="inline-flex min-h-9 items-center gap-1 rounded-ctl px-2 text-sm text-muted hover:bg-surface hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {t("hide")}
          <X size={14} aria-hidden="true" />
        </button>
      </div>
      <div className="grid gap-6 p-5 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div className="space-y-3">
          <p className="font-display text-xl font-semibold leading-snug text-text">{g("value")}</p>
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">
              {t("expect")}
            </h3>
            <p className="mt-1 text-sm text-text">{g("expect")}</p>
          </div>
        </div>
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">{t("steps")}</h3>
          <ol className="mt-2 grid gap-2 sm:grid-cols-3">
            {steps.map((s) => (
              <li
                key={s.n}
                className="flex flex-col gap-1.5 rounded-ctl border border-line bg-surface-2 p-3"
              >
                <span
                  aria-hidden="true"
                  className="grid size-7 place-items-center rounded-full bg-lapis font-display text-sm font-semibold text-white tabular-nums"
                >
                  {s.n}
                </span>
                <span className="text-sm font-semibold text-text">{s.title}</span>
                <span className="text-sm text-muted">{s.body}</span>
                {s.href && (
                  <Link
                    href={s.href}
                    className="mt-auto inline-flex items-center gap-1 pt-1 text-sm font-medium text-lapis hover:underline"
                  >
                    {t("go")}
                    <span className="sr-only">: {s.title}</span>
                    <ArrowRight size={14} aria-hidden="true" className="rtl:-scale-x-100" />
                  </Link>
                )}
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}
