import type { Metadata } from "next";
import Image from "next/image";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { buttonClass } from "@/components/ui/Button";
import { BlueprintReveal, type BlueprintItem } from "@/components/welcome/BlueprintReveal";
import { CountUp } from "@/components/welcome/CountUp";
import { CraneScroll } from "@/components/welcome/CraneScroll";
import { HeroDaypart, type DaypartText } from "@/components/welcome/HeroDaypart";
import { HeroChat, type HeroChatText } from "@/components/welcome/HeroChat";
import { HeroVideo } from "@/components/welcome/HeroVideo";
import { HERO_POSTER } from "@/components/welcome/heroVideoSources";
import { MobileMenu } from "@/components/welcome/MobileMenu";
import { GroupIcon, ModuleExplorer } from "@/components/welcome/ModuleExplorer";
import { ThemeToggle } from "@/components/welcome/ThemeToggle";
import { TimelineDemo, type TimelineText } from "@/components/welcome/TimelineDemo";
import { TourTabs } from "@/components/welcome/TourTabs";
import { WelcomeEffects } from "@/components/welcome/WelcomeEffects";
import { demoTimeline } from "@/components/welcome/welcomeMotion";
import { isLocale } from "@/i18n/routing";

import "@/components/welcome/welcome.css";

// The public welcome (landing) page. It sits outside the (portal) group, so it needs no
// sign-in. No customer logos, statistics or prices: only what the product does today, and an
// honest status table for what is new or planned.

const EMAIL = "info@qurtubatalks.com";

type Step = { title: string; body: string };
type Item = Step & { isNew?: boolean };
type Group = {
  key: string;
  title: string;
  lead: string;
  image: string;
  alt: string;
  items: Item[];
};
type Integration = { name: string; detail: string; planned: boolean };
type Faq = { q: string; a: string };
type Source = { name: string; what: string };
type ForecastCard = Step & { example: string };
type StatusRow = { area: string; state: "available" | "pilot" | "planned" };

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

function SectionHead({
  id,
  kicker,
  title,
  subtitle,
  dark = false,
  center = false,
}: {
  id: string;
  kicker?: string;
  title: string;
  subtitle?: string;
  dark?: boolean;
  center?: boolean;
}) {
  return (
    <div data-reveal className={`max-w-2xl ${center ? "mx-auto text-center" : ""}`}>
      {kicker ? (
        <p
          className={`flex items-center gap-2 text-sm font-semibold tracking-wide ${center ? "justify-center" : ""} ${dark ? "text-[#ffb500]" : "text-lapis"}`}
        >
          <span aria-hidden="true" className="h-0.5 w-6 rounded-full bg-current" />
          {kicker}
        </p>
      ) : null}
      <h2
        id={id}
        className={`mt-3 scroll-mt-24 font-display text-3xl font-medium tracking-tight sm:text-4xl ${dark ? "text-white" : "text-text"}`}
      >
        {title}
      </h2>
      {subtitle ? (
        <p className={`mt-3 text-lg ${dark ? "text-navfg" : "text-muted"}`}>{subtitle}</p>
      ) : null}
    </div>
  );
}

function Check({ className = "text-teal" }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className={`mt-0.5 size-5 shrink-0 ${className}`}
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
    >
      <path d="M5 12.5l4.5 4.5L19 7.5" />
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
  const chips = t.raw("hero.chips") as string[];
  const chat = t.raw("chat") as HeroChatText;
  const ticker = t.raw("ticker.items") as string[];
  const sources = t.raw("problem.sources") as Source[];
  const problemQs = t.raw("problem.questions") as string[];
  const steps = t.raw("how.steps") as Step[];
  const blueprint = (
    t.raw("blueprint.items") as { step: string; title: string; body: string; alt: string }[]
  ).map((it, i): BlueprintItem => ({
    ...it,
    src: `/welcome/site/${["plan", "coordinate", "build"][i]}.webp`,
  }));
  const timeline = t.raw("timeline") as TimelineText & { stats: string[] };
  const daypart = t.raw("daypart") as DaypartText;
  // The figures in the count-up strip come from the same demo project as the slider.
  const demoStats = [demoTimeline(9).slipDays, 3, 4];
  const fTrust = t.raw("forecast.trust") as string[];
  const fCards = t.raw("forecast.cards") as ForecastCard[];
  const groups = t.raw("modules.groups") as Group[];
  const moduleCount = groups.reduce((n, g) => n + g.items.length, 0);
  const tabs = t.raw("tour.tabs") as { label: string; caption: string; alt: string }[];
  const values = t.raw("value.items") as Step[];
  const roles = t.raw("roles.items") as Step[];
  const trust = t.raw("trust.items") as Step[];
  const integrations = t.raw("integrations.items") as Integration[];
  const statusRows = t.raw("status.rows") as StatusRow[];
  const pilot = t.raw("pilot.steps") as Step[];
  const faq = t.raw("faq.items") as Faq[];

  const navLinks: [string, string][] = [
    ["how", t("nav.how")],
    ["modules", t("nav.modules")],
    ["tour", t("nav.tour")],
    ["trust", t("nav.trust")],
    ["pilot", t("nav.pilot")],
    ["faq", t("nav.faq")],
  ];

  const stateStyle: Record<StatusRow["state"], string> = {
    available: "bg-tint-green text-on-green",
    pilot: "bg-tint-lapis text-on-lapis",
    planned: "bg-tint-grey text-on-grey",
  };

  const tickerList = (hidden: boolean) => (
    <ul aria-hidden={hidden || undefined} className="flex gap-3 pe-3">
      {ticker.map((q) => (
        <li
          key={q}
          className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-4 py-2 text-sm whitespace-nowrap text-[#dbe6ea]"
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            className="size-4 text-[#ffb500]"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <path d="M4 5h16v11H9l-5 4z" />
          </svg>
          {q}
        </li>
      ))}
    </ul>
  );

  return (
    <div className="welcome bg-page text-text">
      <WelcomeEffects />
      <CraneScroll />
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:start-4 focus:top-4 focus:z-50 focus:rounded-[var(--radius-ctl)] focus:bg-surface focus:px-4 focus:py-2 focus:text-text focus:outline-2 focus:outline-lapis"
      >
        {t("nav.skip")}
      </a>

      {/* Header */}
      <header className="w-header sticky top-0 z-40 border-b border-line bg-surface/90 backdrop-blur transition-shadow">
        <div aria-hidden="true" className="w-hazard h-1.5" />
        <div className="relative mx-auto flex max-w-6xl items-center gap-3 px-4 py-3 sm:px-6">
          <a
            href="#top"
            aria-label="ProjectPulse 3D AI"
            className="flex shrink-0 items-center gap-2 rounded-[var(--radius-ctl)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
          >
            <Image
              src="/brand/projectpulse-mark.svg"
              alt=""
              width={40}
              height={40}
              className="brand-on-light"
            />
            <Image
              src="/brand/projectpulse-mark-dark.svg"
              alt=""
              width={40}
              height={40}
              className="brand-on-dark"
            />
            <span
              className="hidden font-display text-lg font-bold tracking-wide whitespace-nowrap min-[440px]:inline"
              dir="ltr"
            >
              ProjectPulse 3D <span className="text-[#FFB500]">AI</span>
            </span>
          </a>
          <nav aria-label={t("nav.label")} className="ms-4 hidden lg:block">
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
            <a href={`/${locale}`} className={buttonClass("ghost", "text-sm max-md:hidden")}>
              {t("nav.signIn")}
            </a>
            <a
              href={mailto}
              className={buttonClass(
                "brass",
                "w-cta w-shine text-sm whitespace-nowrap max-[380px]:hidden",
              )}
            >
              {t("nav.cta")}
            </a>
            <MobileMenu
              links={navLinks}
              label={t("nav.label")}
              open={t("nav.menu")}
              close={t("nav.close")}
            />
          </div>
        </div>
      </header>

      <main id="main">
        {/* Hero */}
        <section
          id="top"
          aria-labelledby="hero-title"
          className="relative isolate overflow-hidden bg-[#0e0e10] text-white"
        >
          {/* Background: construction footage (poster first, then the loop), a dark scrim that
              keeps the text readable, the gold glow and the grid. */}
          <div aria-hidden="true" className="w-hero-media absolute inset-0 -z-10">
            <Image src={HERO_POSTER} alt="" fill priority sizes="100vw" className="object-cover" />
            <HeroVideo />
          </div>
          <div aria-hidden="true" className="w-hero-scrim absolute inset-0 -z-10" />
          <div
            aria-hidden="true"
            className="absolute inset-0 -z-10 bg-[radial-gradient(60%_60%_at_80%_10%,rgb(255_196_0/0.2),transparent),radial-gradient(40%_50%_at_5%_95%,rgb(255_196_0/0.08),transparent)]"
          />
          <div aria-hidden="true" className="w-grid-bg absolute inset-0 -z-10" />
          <HeroDaypart t={daypart} locale={locale} />
          <div className="relative mx-auto grid max-w-6xl gap-12 px-4 pt-16 pb-14 sm:px-6 lg:grid-cols-[1.02fr_1fr] lg:items-center lg:pt-24 lg:pb-20">
            <div>
              <p className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-sm text-[#ffd54a] backdrop-blur">
                <span aria-hidden="true" className="size-2 rounded-full bg-[#ffb500]" />
                {t("hero.eyebrow")}
              </p>
              <h1
                id="hero-title"
                className="w-hero-title mt-5 font-display text-5xl font-medium tracking-tight sm:text-6xl lg:text-7xl"
              >
                {t("hero.title")}
              </h1>
              <p
                data-testid="hero-slogan"
                className="mt-4 font-display text-xl font-semibold tracking-tight text-[#FFB500] sm:text-2xl"
              >
                {t("hero.slogan")}
              </p>
              <p className="mt-6 max-w-xl text-lg leading-relaxed text-navfg">
                {t("hero.subtitle")}
              </p>
              <div className="mt-8 flex flex-wrap gap-3">
                <a href={mailto} className={buttonClass("brass", "w-cta w-shine")}>
                  {t("hero.cta")}
                </a>
                <a
                  href="#modules"
                  className="inline-flex min-h-11 items-center justify-center gap-2 rounded-[var(--radius-ctl)] border border-white/25 bg-white/5 px-4 text-white hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
                >
                  {t("hero.secondary")}
                  <svg
                    aria-hidden="true"
                    viewBox="0 0 24 24"
                    className="size-4 rtl:-scale-x-100"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                  >
                    <path d="M5 12h14M13 6l6 6-6 6" />
                  </svg>
                </a>
              </div>
              <ul className="mt-8 flex flex-wrap gap-2">
                {chips.map((c) => (
                  <li
                    key={c}
                    className="rounded-full border border-[#ffb500]/30 bg-[#ffb500]/10 px-3 py-1.5 text-sm text-[#ffe6a0]"
                  >
                    {c}
                  </li>
                ))}
              </ul>
            </div>
            <HeroChat t={chat} />
          </div>
        </section>

        {/* Question ticker */}
        <section
          aria-label={t("ticker.label")}
          className="w-ticker overflow-hidden border-y border-white/10 bg-[#0b1d25] py-4"
        >
          <div className="w-ticker-track">
            {tickerList(false)}
            {tickerList(true)}
          </div>
        </section>

        {/* Problem */}
        <section
          aria-labelledby="problem"
          className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24"
        >
          <div className="grid gap-12 lg:grid-cols-[1fr_1.05fr] lg:items-center">
            <div>
              <SectionHead
                id="problem"
                kicker={t("problem.kicker")}
                title={t("problem.title")}
                subtitle={t("problem.lead")}
              />
              <ul data-reveal className="mt-8 grid gap-3 sm:grid-cols-2">
                {problemQs.map((q) => (
                  <li
                    key={q}
                    className="flex gap-3 rounded-[var(--radius-card)] border border-line bg-surface p-4 text-sm"
                  >
                    <span
                      aria-hidden="true"
                      className="inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-tint-amber font-display font-semibold text-on-amber"
                    >
                      ?
                    </span>
                    {q}
                  </li>
                ))}
              </ul>
            </div>
            <div
              data-reveal
              className="rounded-[var(--radius-hero)] border border-line bg-surface p-5 sm:p-8"
            >
              <div className="grid items-center gap-4 sm:grid-cols-[1fr_96px_auto]">
                <ul className="grid gap-3">
                  {sources.map((s) => (
                    <li
                      key={s.name}
                      className="flex h-14 items-center justify-between gap-3 rounded-[var(--radius-ctl)] border border-line bg-surface-2 px-4"
                    >
                      <span className="font-medium" dir="auto">
                        {s.name}
                      </span>
                      <span className="text-xs text-muted">{s.what}</span>
                    </li>
                  ))}
                </ul>
                <svg
                  aria-hidden="true"
                  viewBox="0 0 96 328"
                  className="hidden h-[328px] w-24 rtl:-scale-x-100 sm:block"
                  fill="none"
                >
                  {[28, 96, 164, 232, 300].map((y) => (
                    <path
                      key={y}
                      className="w-flow-line"
                      d={`M0 ${y} C 48 ${y}, 48 164, 96 164`}
                      stroke="var(--color-lapis)"
                      strokeOpacity="0.55"
                      strokeWidth="2"
                    />
                  ))}
                </svg>
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 40"
                  className="mx-auto h-10 w-6 sm:hidden"
                  fill="none"
                >
                  <path
                    className="w-flow-line"
                    d="M12 0V40"
                    stroke="var(--color-lapis)"
                    strokeWidth="2"
                  />
                </svg>
                <div className="w-pulse mx-auto flex flex-col items-center gap-3 rounded-[var(--radius-card)] bg-nav px-5 py-6 text-center text-white">
                  <Image src="/brand/projectpulse-mark-dark.svg" alt="" width={56} height={56} />
                  <span className="font-display font-medium whitespace-nowrap" dir="ltr">
                    {t("problem.core")}
                  </span>
                </div>
              </div>
              <p className="mt-6 border-t border-line pt-5 text-muted">{t("problem.close")}</p>
            </div>
          </div>
        </section>

        {/* How it works */}
        <section aria-labelledby="how" className="bg-surface-2 py-20 lg:py-24">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead
              id="how"
              kicker={t("how.kicker")}
              title={t("how.title")}
              subtitle={t("how.subtitle")}
            />
            <ol className="relative mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <span
                aria-hidden="true"
                className="absolute inset-x-[12%] top-[2.2rem] hidden h-px bg-[linear-gradient(90deg,transparent,var(--color-lapis),transparent)] opacity-40 lg:block"
              />
              {steps.map((s, i) => (
                <li
                  key={s.title}
                  data-reveal
                  className="relative rounded-[var(--radius-card)] border border-line bg-surface p-6"
                  style={{ transitionDelay: `${i * 90}ms` }}
                >
                  <span className="relative inline-flex size-11 items-center justify-center rounded-full bg-lapis font-display text-lg font-medium text-white shadow-[0_0_0_6px_var(--color-tint-lapis)]">
                    {i + 1}
                  </span>
                  <h3 className="mt-5 font-display text-lg font-medium">{s.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* From drawing to site */}
        <section aria-labelledby="blueprint" className="bg-[#0e0e10] py-20 text-white lg:py-24">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead
              id="blueprint"
              kicker={t("blueprint.kicker")}
              title={t("blueprint.title")}
              subtitle={t("blueprint.lead")}
              dark
            />
            <BlueprintReveal items={blueprint} />
          </div>
        </section>

        {/* Forecast */}
        <section
          aria-labelledby="forecast"
          className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24"
        >
          <SectionHead
            id="forecast"
            kicker={t("forecast.kicker")}
            title={t("forecast.title")}
            subtitle={t("forecast.lead")}
          />
          <div className="mt-10 grid gap-6 lg:grid-cols-[1.4fr_1fr]">
            <figure
              data-reveal
              className="w-chart rounded-[var(--radius-hero)] border border-line bg-surface p-5 sm:p-6"
            >
              <svg
                viewBox="0 0 600 260"
                className="h-auto w-full rtl:-scale-x-100"
                aria-hidden="true"
                fill="none"
                strokeLinecap="round"
              >
                {[50, 110, 170, 230].map((y) => (
                  <line key={y} x1="10" x2="595" y1={y} y2={y} stroke="var(--color-line)" />
                ))}
                <polygon
                  points="330,124 380,96 430,66 480,46 540,28 592,20 592,42 540,62 480,86 430,102 380,116"
                  fill="var(--color-amber)"
                  fillOpacity="0.16"
                />
                <line
                  x1="330"
                  x2="330"
                  y1="16"
                  y2="240"
                  stroke="var(--color-muted)"
                  strokeDasharray="3 5"
                />
                <line
                  x1="520"
                  x2="520"
                  y1="16"
                  y2="240"
                  stroke="var(--color-brass)"
                  strokeWidth="2"
                  strokeDasharray="6 5"
                />
                <path
                  className="draw"
                  d="M20 232 C 140 228, 200 170, 280 120 S 440 36, 520 30"
                  stroke="var(--color-muted)"
                  strokeWidth="2.5"
                  strokeDasharray="1200"
                  opacity="0.7"
                />
                <path
                  className="draw"
                  d="M20 232 C 130 230, 190 196, 250 162 S 310 130, 330 124"
                  stroke="var(--color-lapis)"
                  strokeWidth="3.5"
                />
                <path
                  className="draw"
                  d="M330 124 C 380 104, 430 80, 480 62 S 560 36, 590 30"
                  stroke="var(--color-coral)"
                  strokeWidth="3"
                  strokeDasharray="1200"
                />
                <circle cx="590" cy="30" r="6" fill="var(--color-coral)" />
                <circle cx="330" cy="124" r="5" fill="var(--color-lapis)" />
              </svg>
              <figcaption className="mt-4">
                <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-1 w-5 rounded bg-muted/70" />
                    {t("forecast.chart.planned")}
                  </li>
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-1 w-5 rounded bg-lapis" />
                    {t("forecast.chart.actual")}
                  </li>
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-1 w-5 rounded bg-coral" />
                    {t("forecast.chart.forecast")}
                  </li>
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-3 w-5 rounded bg-amber/25" />
                    {t("forecast.chart.range")}
                  </li>
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-4 w-0.5 bg-muted" />
                    {t("forecast.chart.today")}
                  </li>
                  <li className="flex items-center gap-2">
                    <i aria-hidden="true" className="h-4 w-0.5 bg-brass" />
                    {t("forecast.chart.contract")}
                  </li>
                </ul>
                <p className="mt-3 text-xs text-muted">{t("forecast.chart.caption")}</p>
              </figcaption>
            </figure>
            <div
              data-reveal
              className="flex flex-col rounded-[var(--radius-hero)] bg-nav p-6 text-white sm:p-8"
            >
              <h3 className="font-display text-xl font-medium">{t("forecast.trustTitle")}</h3>
              <ul className="mt-5 space-y-4">
                {fTrust.map((x) => (
                  <li key={x} className="flex gap-3 text-navfg">
                    <Check />
                    <span>{x}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <ul className="mt-6 grid gap-4 md:grid-cols-3">
            {fCards.map((c, i) => (
              <li
                key={c.title}
                data-reveal
                className="rounded-[var(--radius-card)] border border-line bg-surface p-6"
                style={{ transitionDelay: `${i * 90}ms` }}
              >
                <h3 className="font-display text-lg font-medium">{c.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{c.body}</p>
                <p className="mt-4 inline-flex rounded-[10px] bg-tint-red px-3 py-1.5 text-sm font-medium text-on-red">
                  {c.example}
                </p>
              </li>
            ))}
          </ul>
        </section>

        {/* Drag the project through time */}
        <section aria-labelledby="timeline" className="pb-20 lg:pb-24">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead
              id="timeline"
              kicker={t("timeline.kicker")}
              title={t("timeline.title")}
              subtitle={t("timeline.lead")}
            />
            <ul data-reveal className="mt-10 grid gap-4 sm:grid-cols-3">
              {timeline.stats.map((label, i) => (
                <li
                  key={label}
                  className="rounded-[var(--radius-card)] border border-line bg-surface p-5"
                >
                  <span className="block font-display text-4xl font-medium w-tl-warn">
                    <CountUp value={demoStats[i] ?? 0} locale={locale} />
                  </span>
                  <span className="mt-2 block text-sm text-muted">{label}</span>
                </li>
              ))}
            </ul>
            <div className="mt-6">
              <TimelineDemo t={timeline} locale={locale} />
            </div>
          </div>
        </section>

        {/* Modules */}
        <section aria-labelledby="modules" className="bg-surface-2 py-20 lg:py-24">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <div className="flex flex-wrap items-end justify-between gap-6">
              <SectionHead
                id="modules"
                kicker={t("modules.kicker")}
                title={t("modules.title")}
                subtitle={t("modules.subtitle")}
              />
              <p data-reveal className="flex items-baseline gap-2 font-display text-lapis">
                <span className="text-5xl font-medium">{moduleCount}</span>
                <span className="text-lg text-muted">{t("modules.countLabel")}</span>
              </p>
            </div>
            <div data-reveal className="mt-10">
              <ModuleExplorer groups={groups} newLabel={t("modules.new")} />
            </div>
            <ul className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {groups.map((g) => (
                <li
                  key={g.key}
                  data-reveal
                  className="flex items-start gap-3 rounded-[var(--radius-card)] border border-line bg-surface p-4"
                >
                  <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-[10px] bg-tint-lapis text-on-lapis">
                    <GroupIcon k={g.key} className="size-5" />
                  </span>
                  <div>
                    <p className="font-medium">{g.title}</p>
                    <p className="mt-1 text-sm text-muted">
                      {g.items.map((it) => it.title).join(" · ")}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Tour */}
        <section
          aria-labelledby="tour"
          className="bg-[radial-gradient(50rem_26rem_at_50%_0%,rgb(255_196_0/0.12),transparent_70%)] py-20 lg:py-24"
        >
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead
              id="tour"
              kicker={t("tour.kicker")}
              title={t("tour.title")}
              subtitle={t("tour.subtitle")}
              center
            />
            <div data-reveal className="mt-10">
              <TourTabs
                tabs={tabs}
                badge={t("tour.badge")}
                play={t("tour.play")}
                pause={t("tour.pause")}
                zoom={t("tour.zoom")}
              />
            </div>
          </div>
        </section>

        {/* Value */}
        <section aria-labelledby="value" className="mx-auto max-w-6xl px-4 pb-20 sm:px-6 lg:pb-24">
          <SectionHead
            id="value"
            kicker={t("value.kicker")}
            title={t("value.title")}
            subtitle={t("value.lead")}
          />
          <ul className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {values.map((v, i) => (
              <li
                key={v.title}
                data-reveal
                className="group relative overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface p-6 transition-shadow hover:shadow-[var(--shadow-hover)]"
                style={{ transitionDelay: `${(i % 3) * 90}ms` }}
              >
                <span
                  aria-hidden="true"
                  className="absolute -end-2 -top-4 font-display text-7xl font-medium text-lapis/10"
                >
                  {String(i + 1).padStart(2, "0")}
                </span>
                <h3 className="relative font-display text-lg font-medium">{v.title}</h3>
                <p className="relative mt-2 text-sm leading-relaxed text-muted">{v.body}</p>
              </li>
            ))}
          </ul>
          <p className="mt-6 text-sm text-muted">{t("value.note")}</p>
        </section>

        {/* Roles */}
        <section aria-labelledby="roles" className="bg-surface-2 py-20 lg:py-24">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead id="roles" kicker={t("roles.kicker")} title={t("roles.title")} />
            <ul className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              {roles.map((r, i) => (
                <li
                  key={r.title}
                  data-reveal
                  className="rounded-[var(--radius-card)] border border-line bg-surface p-5"
                  style={{ transitionDelay: `${i * 70}ms` }}
                >
                  <span
                    aria-hidden="true"
                    className="block h-1 w-10 rounded-full bg-[linear-gradient(90deg,var(--color-lapis),var(--color-teal))]"
                  />
                  <h3 className="mt-4 font-display font-medium">{r.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted">{r.body}</p>
                </li>
              ))}
            </ul>
            <p className="mt-6 text-muted">{t("roles.contractors")}</p>
          </div>
        </section>

        {/* Trust */}
        <section
          aria-labelledby="trust"
          className="relative overflow-hidden bg-[#0e0e10] py-20 text-white lg:py-24"
        >
          <div aria-hidden="true" className="w-hazard absolute inset-x-0 top-0 h-2.5" />
          <div aria-hidden="true" className="w-grid-bg absolute inset-0" />
          <div className="relative mx-auto max-w-6xl px-4 sm:px-6">
            <SectionHead
              id="trust"
              kicker={t("trust.kicker")}
              title={t("trust.title")}
              subtitle={t("trust.subtitle")}
              dark
            />
            <ul className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {trust.map((item, i) => (
                <li
                  key={item.title}
                  data-reveal
                  className="rounded-[var(--radius-card)] border border-white/10 bg-white/[0.04] p-6"
                  style={{ transitionDelay: `${(i % 3) * 90}ms` }}
                >
                  <span
                    aria-hidden="true"
                    className="inline-flex size-10 items-center justify-center rounded-[10px] bg-teal/15 text-teal"
                  >
                    <Check className="m-0 text-teal" />
                  </span>
                  <h3 className="mt-4 font-display text-lg font-medium">{item.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-navfg">{item.body}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Integrations */}
        <section
          aria-labelledby="integrations"
          className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24"
        >
          <SectionHead
            id="integrations"
            kicker={t("integrations.kicker")}
            title={t("integrations.title")}
            subtitle={t("integrations.subtitle")}
          />
          <ul className="mt-10 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {integrations.map((it) => (
              <li
                key={it.name}
                data-reveal
                className="flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-line bg-surface px-5 py-4"
              >
                <div>
                  <p className="font-medium" dir="auto">
                    {it.name}
                  </p>
                  <p className="text-sm text-muted">{it.detail}</p>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-medium ${it.planned ? "bg-tint-grey text-on-grey" : "bg-tint-green text-on-green"}`}
                >
                  {it.planned ? t("integrations.planned") : t("integrations.today")}
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-xs text-muted">{t("integrations.disclaimer")}</p>
        </section>

        {/* Honest status */}
        <section aria-labelledby="status" className="bg-surface-2 py-20 lg:py-24">
          <div className="mx-auto max-w-4xl px-4 sm:px-6">
            <SectionHead
              id="status"
              kicker={t("status.kicker")}
              title={t("status.title")}
              subtitle={t("status.lead")}
            />
            <div
              data-reveal
              className="mt-10 overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface"
            >
              <table className="w-full text-start text-sm">
                <thead className="bg-surface-2 text-muted">
                  <tr>
                    <th scope="col" className="px-5 py-3 text-start font-medium">
                      {t("status.area")}
                    </th>
                    <th scope="col" className="px-5 py-3 text-start font-medium">
                      {t("status.state")}
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {statusRows.map((r) => (
                    <tr key={r.area}>
                      <td className="px-5 py-3.5">{r.area}</td>
                      <td className="px-5 py-3.5">
                        <span
                          className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap ${stateStyle[r.state]}`}
                        >
                          {t(`status.${r.state}`)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* Pilot */}
        <section aria-labelledby="pilot" className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:py-24">
          <SectionHead
            id="pilot"
            kicker={t("pilot.kicker")}
            title={t("pilot.title")}
            subtitle={t("pilot.subtitle")}
          />
          <ol className="relative mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <span
              aria-hidden="true"
              className="absolute inset-x-[8%] top-6 hidden h-1.5 rounded-full w-hazard opacity-80 lg:block"
            />
            {pilot.map((s, i) => (
              <li
                key={s.title}
                data-reveal
                className="relative"
                style={{ transitionDelay: `${i * 90}ms` }}
              >
                <span
                  className={`relative inline-flex size-12 items-center justify-center rounded-full font-display font-medium ${i === pilot.length - 1 ? "bg-brass text-[#111]" : "bg-lapis"}`}
                >
                  {i === pilot.length - 1 ? "✓" : i + 1}
                </span>
                <h3 className="mt-4 font-display text-lg font-medium">{s.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{s.body}</p>
              </li>
            ))}
          </ol>
          <a href={mailto} className={buttonClass("brass", "w-cta w-shine mt-10")}>
            {t("final.cta")}
          </a>
        </section>

        {/* FAQ */}
        <section aria-labelledby="faq" className="bg-surface-2 py-20 lg:py-24">
          <div className="mx-auto max-w-3xl px-4 sm:px-6">
            <SectionHead id="faq" title={t("faq.title")} />
            <div
              data-reveal
              className="mt-8 divide-y divide-line rounded-[var(--radius-card)] border border-line bg-surface"
            >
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
          </div>
        </section>

        {/* Final call to action */}
        <section aria-labelledby="final" className="px-4 py-20 sm:px-6">
          <div
            data-reveal
            className="relative mx-auto max-w-6xl overflow-hidden rounded-[var(--radius-hero)] bg-[#0e0e10] px-6 py-16 text-center text-white sm:px-12"
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 bg-[radial-gradient(50%_80%_at_50%_0%,rgb(255_196_0/0.18),transparent)]"
            />
            <div aria-hidden="true" className="w-hazard w-rail absolute inset-x-0 top-0 h-4" />
            <div aria-hidden="true" className="w-hazard w-rail absolute inset-x-0 bottom-0 h-4" />
            <div aria-hidden="true" className="w-grid-bg absolute inset-0" />
            <div className="relative">
              <h2
                id="final"
                className="font-display text-3xl font-medium tracking-tight sm:text-5xl"
              >
                {t("final.title")}
              </h2>
              <p className="mx-auto mt-4 max-w-xl text-lg text-navfg">{t("final.subtitle")}</p>
              <a href={mailto} className={buttonClass("brass", "w-cta w-shine mt-8")}>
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
          <p>
            {t("footer.rights")} ·{" "}
            <span className="font-medium text-text">{t("hero.slogan")}</span>
          </p>
          <p>{t("footer.note")}</p>
        </div>
      </footer>
    </div>
  );
}
