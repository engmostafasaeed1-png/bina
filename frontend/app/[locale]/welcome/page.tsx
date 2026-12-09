import type { Metadata } from "next";
import Image from "next/image";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { buttonClass } from "@/components/ui/Button";
import { ThemeToggle } from "@/components/welcome/ThemeToggle";
import { TourTabs } from "@/components/welcome/TourTabs";
import { isLocale } from "@/i18n/routing";

// The public welcome (landing) page. It sits outside the (portal) group, so it needs no
// sign-in. No customer logos, statistics or prices: only what the product does today.

const EMAIL = "info@qurtubatalks.com";

type Step = { title: string; body: string };
type Module = Step & { isNew?: boolean };
type Integration = { name: string; detail: string; planned: boolean };
type Faq = { q: string; a: string };

export async function generateMetadata({
  params,
}: {
  params: Promise<{ locale: string }>;
}): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "welcome.meta" });
  return {
    title: t("title"),
    description: t("description"),
    alternates: { languages: { en: "/en/welcome", ar: "/ar/welcome" } },
  };
}

function SectionHead({ id, title, subtitle }: { id: string; title: string; subtitle?: string }) {
  return (
    <div className="max-w-2xl">
      <h2
        id={id}
        className="scroll-mt-24 font-display text-3xl font-medium tracking-tight text-text sm:text-4xl"
      >
        {title}
      </h2>
      {subtitle ? <p className="mt-3 text-lg text-muted">{subtitle}</p> : null}
    </div>
  );
}

const ICONS: string[] = [
  // schedule bars
  "M4 6h10M4 12h16M4 18h7",
  // document with clock
  "M7 3h7l4 4v6M7 3v18h6M14 3v4h4M17 15v3l2 1M17 21a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  // scales
  "M12 3v18M5 7h14M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0zM8 21h8",
  // vault
  "M4 5h16v14H4zM12 9v6M9 12h6M4 19v2M20 19v2",
  // page with lines
  "M6 3h12v18H6zM9 8h6M9 12h6M9 16h4",
  // chat bubble
  "M4 5h16v11H9l-5 4zM8 9h8M8 12h5",
];

function Icon({ d }: { d: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className="size-6"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={d} />
    </svg>
  );
}

export default async function WelcomePage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  setRequestLocale(locale);
  const t = await getTranslations({ locale, namespace: "welcome" });

  const other = locale === "ar" ? "en" : "ar";
  const mailto = `mailto:${EMAIL}?subject=${encodeURIComponent(t("mail.subject"))}`;
  const points = t.raw("hero.points") as string[];
  const chips = t.raw("chips.items") as string[];
  const steps = t.raw("how.steps") as Step[];
  const modules = t.raw("modules.items") as Module[];
  const roles = t.raw("roles.items") as Step[];
  const trust = t.raw("trust.items") as Step[];
  const integrations = t.raw("integrations.items") as Integration[];
  const pilot = t.raw("pilot.steps") as Step[];
  const faq = t.raw("faq.items") as Faq[];
  const tabs = t.raw("tour.tabs") as { label: string; alt: string }[];

  const navLinks: [string, string][] = [
    ["how", t("nav.how")],
    ["modules", t("nav.modules")],
    ["trust", t("nav.trust")],
    ["pilot", t("nav.pilot")],
    ["faq", t("nav.faq")],
  ];

  return (
    <div className="bg-page text-text">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:start-4 focus:top-4 focus:z-50 focus:rounded-[var(--radius-ctl)] focus:bg-surface focus:px-4 focus:py-2 focus:text-text focus:outline-2 focus:outline-lapis"
      >
        {t("nav.skip")}
      </a>

      {/* Header */}
      <header className="sticky top-0 z-40 border-b border-line bg-surface/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3 sm:px-6">
          <a
            href="#top"
            className="flex items-center gap-2 rounded-[var(--radius-ctl)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
          >
            <Image src="/brand/project3d-mark.svg" alt="" width={40} height={33} />
            <span
              className="hidden font-display text-lg font-medium whitespace-nowrap min-[440px]:inline"
              dir="ltr"
            >
              Project 3D AI
            </span>
          </a>
          <nav aria-label={t("nav.label")} className="ms-6 hidden lg:block">
            <ul className="flex gap-1">
              {navLinks.map(([id, label]) => (
                <li key={id}>
                  <a
                    href={`#${id}`}
                    className="rounded-[var(--radius-ctl)] px-3 py-2 text-sm text-muted hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
                  >
                    {label}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
          <div className="ms-auto flex items-center gap-2">
            <a
              href={`/${other}/welcome`}
              hrefLang={other}
              lang={other}
              className="inline-flex min-h-11 items-center rounded-[var(--radius-ctl)] px-2 text-sm whitespace-nowrap text-text hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis sm:px-3"
            >
              {t("nav.language")}
            </a>
            <ThemeToggle toDark={t("nav.themeDark")} toLight={t("nav.themeLight")} />
            <a href={`/${locale}`} className={buttonClass("ghost", "text-sm max-sm:hidden")}>
              {t("nav.signIn")}
            </a>
            <a href={mailto} className={buttonClass("brass", "text-sm whitespace-nowrap")}>
              {t("nav.cta")}
            </a>
          </div>
        </div>
      </header>

      <main id="main">
        {/* Hero */}
        <section
          id="top"
          aria-labelledby="hero-title"
          className="relative overflow-hidden bg-nav text-white"
        >
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-[radial-gradient(60%_60%_at_80%_10%,rgb(43_89_232/0.35),transparent),radial-gradient(40%_50%_at_10%_90%,rgb(18_181_166/0.22),transparent)]"
          />
          <div className="relative mx-auto grid max-w-6xl gap-12 px-4 py-16 sm:px-6 lg:grid-cols-[1.05fr_1fr] lg:items-center lg:py-24">
            <div>
              <p className="text-sm font-medium tracking-wide text-[#d8b055]">
                {t("hero.eyebrow")}
              </p>
              <h1
                id="hero-title"
                className="mt-4 font-display text-5xl font-medium tracking-tight sm:text-6xl"
              >
                {t("hero.title")}
              </h1>
              <p className="mt-5 max-w-xl text-lg text-navfg">{t("hero.subtitle")}</p>
              <div className="mt-8 flex flex-wrap gap-3">
                <a href={mailto} className={buttonClass("brass")}>
                  {t("hero.cta")}
                </a>
                <a
                  href="#how"
                  className="inline-flex min-h-11 items-center justify-center rounded-[var(--radius-ctl)] border border-white/25 px-4 text-white hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
                >
                  {t("hero.secondary")}
                </a>
              </div>
              <ul className="mt-8 space-y-3">
                {points.map((p) => (
                  <li key={p} className="flex gap-3 text-navfg">
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 24 24"
                      className="mt-0.5 size-5 shrink-0 text-teal"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                    >
                      <path d="M5 12.5l4.5 4.5L19 7.5" />
                    </svg>
                    <span>{p}</span>
                  </li>
                ))}
              </ul>
            </div>

            {/* Demo chat card */}
            <figure className="rounded-[var(--radius-hero)] bg-surface p-5 text-text shadow-2xl sm:p-6">
              <figcaption className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-2 font-display font-medium">
                  <span className="inline-flex rounded-full bg-lapis px-2 py-0.5 text-xs font-semibold text-white">
                    AI
                  </span>
                  {t("chat.label")}
                </span>
                <span className="rounded-full bg-tint-amber px-2.5 py-1 text-xs font-medium text-on-amber">
                  {t("chat.demo")}
                </span>
              </figcaption>
              <p className="mt-5 ms-auto max-w-[85%] rounded-[var(--radius-card)] bg-surface-2 px-4 py-3 text-sm font-medium">
                {t("chat.question")}
              </p>
              <div className="mt-4 space-y-3 text-sm leading-relaxed">
                <p>
                  {t("chat.answer1")}{" "}
                  <span className="whitespace-nowrap rounded-md bg-tint-lapis px-1.5 py-0.5 text-xs text-on-lapis">
                    {t("chat.sourceSchedule")}
                  </span>
                </p>
                <p>
                  {t("chat.answer2")}{" "}
                  <span className="whitespace-nowrap rounded-md bg-tint-lapis px-1.5 py-0.5 text-xs text-on-lapis">
                    {t("chat.sourceEv")}
                  </span>
                </p>
                <p className="rounded-[var(--radius-ctl)] border-s-4 border-amber bg-tint-amber px-3 py-2 text-on-amber">
                  {t("chat.decision")}
                </p>
                <p className="text-xs text-muted">{t("chat.assessment")}</p>
              </div>
              <div className="mt-4 flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line px-4 py-3 text-sm">
                <span className="font-medium">{t("chat.pending")}</span>
                <span className="rounded-full bg-tint-grey px-2.5 py-1 text-xs text-on-grey">
                  {t("chat.pendingState")}
                </span>
              </div>
            </figure>
          </div>

          <div className="relative mx-auto max-w-6xl px-4 pb-14 sm:px-6">
            <p className="text-sm text-navfg">{t("chips.title")}</p>
            <ul className="mt-3 flex flex-wrap gap-2">
              {chips.map((c) => (
                <li
                  key={c}
                  className="rounded-full border border-white/20 bg-white/5 px-3.5 py-2 text-sm text-white"
                >
                  {c}
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* How it works */}
        <section
          aria-labelledby="how"
          className="mx-auto max-w-6xl scroll-mt-20 px-4 py-20 sm:px-6"
        >
          <SectionHead id="how" title={t("how.title")} subtitle={t("how.subtitle")} />
          <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {steps.map((s, i) => (
              <li
                key={s.title}
                className="rounded-[var(--radius-card)] border border-line bg-surface p-6"
              >
                <span className="inline-flex size-9 items-center justify-center rounded-full bg-tint-lapis font-display font-medium text-on-lapis">
                  {i + 1}
                </span>
                <h3 className="mt-4 font-display text-lg font-medium">{s.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{s.body}</p>
              </li>
            ))}
          </ol>
        </section>

        {/* Modules */}
        <section aria-labelledby="modules" className="scroll-mt-20 bg-surface-2 py-20">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead id="modules" title={t("modules.title")} subtitle={t("modules.subtitle")} />
            <ul className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {modules.map((m, i) => (
                <li
                  key={m.title}
                  className="rounded-[var(--radius-card)] border border-line bg-surface p-6 transition-shadow hover:shadow-[var(--shadow-hover)]"
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex size-11 items-center justify-center rounded-[var(--radius-ctl)] bg-tint-lapis text-on-lapis">
                      <Icon d={ICONS[i % ICONS.length]} />
                    </span>
                    {m.isNew ? (
                      <span className="rounded-full bg-tint-green px-2.5 py-1 text-xs font-medium text-on-green">
                        {t("modules.new")}
                      </span>
                    ) : null}
                  </div>
                  <h3 className="mt-4 font-display text-lg font-medium">{m.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{m.body}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Tour */}
        <section aria-labelledby="tour" className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
          <SectionHead id="tour" title={t("tour.title")} subtitle={t("tour.subtitle")} />
          <div className="mt-8">
            <TourTabs tabs={tabs} note={t("tour.note")} />
          </div>
        </section>

        {/* Roles */}
        <section aria-labelledby="roles" className="mx-auto max-w-6xl px-4 pb-20 sm:px-6">
          <SectionHead id="roles" title={t("roles.title")} />
          <ul className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {roles.map((r) => (
              <li
                key={r.title}
                className="rounded-[var(--radius-card)] border border-line bg-surface p-6"
              >
                <h3 className="font-display text-lg font-medium">{r.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{r.body}</p>
              </li>
            ))}
          </ul>
          <p className="mt-6 text-muted">{t("roles.contractors")}</p>
        </section>

        {/* Trust */}
        <section aria-labelledby="trust" className="scroll-mt-20 bg-nav py-20 text-white">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <div className="max-w-2xl">
              <h2
                id="trust"
                className="font-display text-3xl font-medium tracking-tight sm:text-4xl"
              >
                {t("trust.title")}
              </h2>
              <p className="mt-3 text-lg text-navfg">{t("trust.subtitle")}</p>
            </div>
            <ul className="mt-10 grid gap-x-8 gap-y-8 sm:grid-cols-2 lg:grid-cols-3">
              {trust.map((item) => (
                <li key={item.title} className="border-s-2 border-teal ps-5">
                  <h3 className="font-display text-lg font-medium">{item.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-navfg">{item.body}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Integrations */}
        <section aria-labelledby="integrations" className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
          <SectionHead
            id="integrations"
            title={t("integrations.title")}
            subtitle={t("integrations.subtitle")}
          />
          <ul className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {integrations.map((it) => (
              <li
                key={it.name}
                className="flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line bg-surface px-5 py-4"
              >
                <div>
                  <p className="font-medium" dir="auto">
                    {it.name}
                  </p>
                  <p className="text-sm text-muted">{it.detail}</p>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-medium ${
                    it.planned ? "bg-tint-grey text-on-grey" : "bg-tint-green text-on-green"
                  }`}
                >
                  {it.planned ? t("integrations.planned") : t("integrations.today")}
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-xs text-muted">{t("integrations.disclaimer")}</p>
        </section>

        {/* Pilot */}
        <section aria-labelledby="pilot" className="scroll-mt-20 bg-surface-2 py-20">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead id="pilot" title={t("pilot.title")} subtitle={t("pilot.subtitle")} />
            <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {pilot.map((s, i) => (
                <li
                  key={s.title}
                  className="relative rounded-[var(--radius-card)] border border-line bg-surface p-6"
                >
                  <span className="text-sm font-medium text-lapis">
                    {String(i + 1).padStart(2, "0")}
                  </span>
                  <h3 className="mt-2 font-display text-lg font-medium">{s.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* FAQ */}
        <section
          aria-labelledby="faq"
          className="mx-auto max-w-3xl scroll-mt-20 px-4 py-20 sm:px-6"
        >
          <SectionHead id="faq" title={t("faq.title")} />
          <div className="mt-8 divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface">
            {faq.map((f) => (
              <details key={f.q} className="group px-5">
                <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-4 py-4 font-medium focus-visible:outline-2 focus-visible:outline-lapis [&::-webkit-details-marker]:hidden">
                  {f.q}
                  <svg
                    aria-hidden="true"
                    viewBox="0 0 24 24"
                    className="size-5 shrink-0 text-muted transition-transform group-open:rotate-45"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                  >
                    <path d="M12 5v14M5 12h14" />
                  </svg>
                </summary>
                <p className="pb-5 leading-relaxed text-muted">{f.a}</p>
              </details>
            ))}
          </div>
        </section>

        {/* Final call to action */}
        <section aria-labelledby="final" className="px-4 pb-20 sm:px-6">
          <div className="relative mx-auto max-w-6xl overflow-hidden rounded-[var(--radius-hero)] bg-nav px-6 py-14 text-center text-white sm:px-12">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 bg-[radial-gradient(50%_80%_at_50%_0%,rgb(43_89_232/0.35),transparent)]"
            />
            <div className="relative">
              <h2
                id="final"
                className="font-display text-3xl font-medium tracking-tight sm:text-4xl"
              >
                {t("final.title")}
              </h2>
              <p className="mx-auto mt-3 max-w-xl text-lg text-navfg">{t("final.subtitle")}</p>
              <a href={mailto} className={buttonClass("brass", "mt-8")}>
                {t("final.cta")}
              </a>
              <p className="mt-4 text-sm text-navfg">
                {t("final.or")}{" "}
                <a
                  href={mailto}
                  className="text-white underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-white"
                  dir="ltr"
                >
                  {EMAIL}
                </a>
              </p>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-8 text-sm text-muted sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <p>{t("footer.rights")}</p>
          <p>{t("footer.note")}</p>
        </div>
      </footer>
    </div>
  );
}
