import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AiLayout from "@/app/[locale]/(portal)/platform/ai/layout";
import ProvidersPage from "@/app/[locale]/(portal)/platform/ai/page";
import RoutingPage from "@/app/[locale]/(portal)/platform/ai/routing/page";
import {
  platformApi,
  type AiSettings,
  type Provider,
  type Routing,
  type RoutingJob,
  type Usage,
} from "@/lib/platform-api";
import { filterProviders, isFailing, summariseProviders } from "@/lib/summaries/providers";
import { summariseRouting } from "@/lib/summaries/routing";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/platform/ai",
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const OWNER = entitlements({ status: "none", is_platform_owner: true, is_admin: false });
const S = en.summary;
const P = en.platform.ai;

const result = (passed: boolean, current: boolean) => ({
  job: "questions",
  passed,
  score: "0.5000",
  ran_at: "2026-11-26T09:00:00Z",
  prompt_version: "1",
  current,
});

const provider = (over: Partial<Provider> = {}): Provider => ({
  id: "p",
  name: "P",
  kind: "openai_compatible",
  base_url: "https://x.test/v1",
  model: "m",
  key_set: true,
  key_masked: "…abcd",
  price_in_usd: "0.000000",
  price_out_usd: "0.000000",
  context_tokens: 1000,
  confirmed_by: null,
  confirmed_at: null,
  enabled: true,
  in_use: false,
  results: [],
  ...over,
});

// Claude: on, fine. Groq: on, a current failing result. Mistral: off, only an old failure.
const CLAUDE = provider({ id: "p-claude", name: "Claude", kind: "claude", model: "opus" });
const GROQ = provider({
  id: "p-groq",
  name: "Groq fast",
  model: "llama",
  results: [result(false, true)],
});
const MISTRAL = provider({
  id: "p-mi",
  name: "Mistral off",
  model: "mixtral",
  enabled: false,
  results: [result(false, false)],
});
const ROWS = [CLAUDE, GROQ, MISTRAL];

const settings: AiSettings = {
  enabled: true,
  monthly_cap_usd: 50,
  month_spend_usd: 1,
  status: "ok",
  mode: "settings",
};

const usage = (usd: string): Usage => ({
  month: "2026-11",
  totals: { calls: 3, input_tokens: 1, output_tokens: 1, total_tokens: 2, usd_estimate: usd },
  rows: [],
});

function renderAt(ui: React.ReactElement, query = "", locale: "en" | "ar" = "en") {
  window.history.replaceState(null, "", `/platform/ai${query}`);
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<AiLayout>{ui}</AiLayout>, OWNER)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

function mockProviders() {
  vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
  vi.spyOn(platformApi, "listProviders").mockResolvedValue(ROWS);
  return vi.spyOn(platformApi, "getUsage").mockResolvedValue(usage("12.345678"));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-28T10:00:00Z") });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const tableNames = () =>
  within(screen.getByRole("table", { name: P.providers.tableCaption }))
    .getAllByRole("row")
    .slice(1)
    .map((r) => r.querySelector("td")?.textContent ?? "");

describe("provider summaries", () => {
  it("a current failing result fails a provider; an old one does not", () => {
    expect(isFailing(GROQ)).toBe(true);
    expect(isFailing(MISTRAL)).toBe(false);
    expect(isFailing(CLAUDE)).toBe(false);
    expect(summariseProviders(ROWS)).toEqual({ enabled: 2, failing: 1 });
  });

  it("filters by status and by name or model, and a card can skip its own filter", () => {
    expect(filterProviders(ROWS, { status: "disabled" }).map((p) => p.id)).toEqual(["p-mi"]);
    expect(filterProviders(ROWS, { status: "failing" }).map((p) => p.id)).toEqual(["p-groq"]);
    expect(filterProviders(ROWS, { q: "LLAMA" }).map((p) => p.id)).toEqual(["p-groq"]);
    expect(filterProviders(ROWS, { status: "failing", q: "opus" })).toEqual([]);
    expect(filterProviders(ROWS, { status: "failing" }, "status")).toHaveLength(3);
  });

  it("counts jobs routed and pinned companies", () => {
    const job = (primary: string | null): RoutingJob => ({
      primary_id: primary,
      fallback_id: null,
      cited: true,
      tools: false,
      primary_ok: true,
      fallback_ok: null,
    });
    const jobs = {
      questions: job("a"),
      reading: job("a"),
      drafting: job(null),
      links: job("b"),
      analysis: job("a"),
      agent: job("a"),
      agent_fast: job("a"),
      agent_quick: job("a"),
      agent_review: job("a"),
    };
    const pins = [
      { tenant_id: "t1", tenant_name: "One", provider_id: "a", ok: true },
      { tenant_id: "t2", tenant_name: null, provider_id: "b", ok: false },
    ];
    expect(summariseRouting(jobs, pins)).toEqual({ routedJobs: 8, pinnedCompanies: 2 });
    expect(summariseRouting(jobs, [])).toEqual({ routedJobs: 8, pinnedCompanies: 0 });
  });
});

describe("providers screen", () => {
  it("shows enabled, failing and cost cards; the cost asks for this month", async () => {
    const getUsage = mockProviders();
    renderAt(<ProvidersPage />);
    const cards = await screen.findByRole("region", { name: P.providers.summaryLabel });
    expect(within(cards).getByText(S.providers.enabled)).toBeInTheDocument();
    await waitFor(() => expect(within(cards).getByText("12.3457")).toBeInTheDocument());
    expect(getUsage).toHaveBeenCalledWith({ month: "2026-11" }, "day");
    // the cost card is display-only
    expect(within(cards).queryByRole("button", { name: new RegExp(S.providers.cost) })).toBeNull();
  });

  it("a failed usage call hides only the cost card", async () => {
    mockProviders();
    vi.spyOn(platformApi, "getUsage").mockRejectedValue(new Error("down"));
    renderAt(<ProvidersPage />);
    const cards = await screen.findByRole("region", { name: P.providers.summaryLabel });
    expect(within(cards).getByText(S.providers.failing)).toBeInTheDocument();
    await waitFor(() => expect(platformApi.getUsage).toHaveBeenCalled());
    expect(within(cards).queryByText(S.providers.cost)).toBeNull();
    expect(tableNames()).toHaveLength(3);
  });

  it("clicking Failing filters the list to the card's value and sets the address", async () => {
    mockProviders();
    const user = userEvent.setup();
    renderAt(<ProvidersPage />);
    const cards = await screen.findByRole("region", { name: P.providers.summaryLabel });
    const failing = within(cards).getByRole("button", { name: new RegExp(S.providers.failing) });
    expect(failing).toHaveTextContent("1");
    await user.click(failing);
    expect(failing).toHaveAttribute("aria-pressed", "true");
    expect(tableNames()).toHaveLength(1);
    expect(tableNames()[0]).toContain("Groq fast");
    expect(window.location.search).toBe("?status=failing");
  });

  it("opens fresh on ?status=failing with the same list and the card pressed", async () => {
    mockProviders();
    renderAt(<ProvidersPage />, "?status=failing");
    const cards = await screen.findByRole("region", { name: P.providers.summaryLabel });
    expect(
      within(cards).getByRole("button", { name: new RegExp(S.providers.failing) }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(tableNames()).toHaveLength(1);
  });

  it("?status=disabled filters without a card, search narrows, junk is ignored", async () => {
    mockProviders();
    const { unmount } = renderAt(<ProvidersPage />, "?status=disabled");
    await screen.findByRole("region", { name: P.providers.summaryLabel });
    expect(tableNames()).toHaveLength(1);
    expect(tableNames()[0]).toContain("Mistral off");
    unmount();

    renderAt(<ProvidersPage />, "?status=nonsense&q=mixtral");
    await screen.findByRole("region", { name: P.providers.summaryLabel });
    expect(tableNames()).toHaveLength(1);
  });

  it("with no providers the cards show 0, in Arabic with Latin digits", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue([]);
    vi.spyOn(platformApi, "getUsage").mockResolvedValue(usage("0"));
    renderAt(<ProvidersPage />, "", "ar");
    const cards = await screen.findByRole("region", {
      name: ar.platform.ai.providers.summaryLabel,
    });
    expect(within(cards).getAllByText("0").length).toBeGreaterThanOrEqual(2);
    expect(cards.textContent).not.toMatch(/[٠-٩]/);
  });
});

describe("routing screen", () => {
  const job = (primary: string | null): RoutingJob => ({
    primary_id: primary,
    fallback_id: null,
    cited: true,
    tools: false,
    primary_ok: true,
    fallback_ok: null,
  });
  const routing: Routing = {
    jobs: {
      questions: job("p-claude"),
      reading: job("p-claude"),
      drafting: job("p-claude"),
      links: job("p-claude"),
      analysis: job("p-claude"),
      agent: job("p-claude"),
      agent_fast: job("p-claude"),
      agent_quick: job("p-claude"),
      agent_review: job("p-claude"),
    },
    pins: [{ tenant_id: "t1", tenant_name: "Al Noor", provider_id: "p-claude", ok: true }],
    companies: [{ tenant_id: "t1", name: "Al Noor" }],
  };

  it("shows jobs routed and pinned companies, display-only", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "getRouting").mockResolvedValue(routing);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue([CLAUDE]);
    renderAt(<RoutingPage />);
    const cards = await screen.findByRole("region", { name: P.routing.summaryLabel });
    expect(within(cards).getByText(S.routing.jobs).parentElement).toHaveTextContent("9");
    expect(within(cards).getByText(S.routing.pins).parentElement).toHaveTextContent("1");
    expect(within(cards).queryAllByRole("button")).toHaveLength(0);
  });
});
