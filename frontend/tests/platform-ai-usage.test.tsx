import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { useEffect, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import UsagePage from "@/app/[locale]/(portal)/platform/ai/usage/page";
import { roundDecimal } from "@/components/platform/ai/usageFormat";
import { ApiError } from "@/lib/api";
import {
  platformApi,
  type Provider,
  type Routing,
  type Usage,
  type UsageCall,
  type UsageCalls,
  type UsageRow,
} from "@/lib/platform-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/platform/ai/usage",
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";
const P = en.platform.ai;
const U = P.usage;
const UA = ar.platform.ai.usage;

const T1 = "11111111-1111-4111-8111-111111111111";
const T2 = "22222222-2222-4222-8222-222222222222";
const GONE = "99999999-9999-4999-8999-999999999999";

/**
 * Stands in for Next's router: the address's search params, updated after
 * `history.replaceState` (as Next does) and on back and forward.
 */
function AddressHarness({ children }: { children: React.ReactNode }) {
  const read = () => new URLSearchParams(window.location.search);
  const [params, setParams] = useState(read);
  useEffect(() => {
    const sync = () => setParams(read());
    window.addEventListener("popstate", sync);
    const original = window.history.replaceState.bind(window.history);
    window.history.replaceState = (...args: Parameters<History["replaceState"]>) => {
      original(...args);
      sync();
    };
    return () => {
      window.removeEventListener("popstate", sync);
      window.history.replaceState = original;
    };
  }, []);
  return (
    <SearchParamsContext.Provider value={params as never}>{children}</SearchParamsContext.Provider>
  );
}

function wrap(locale: Locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <AddressHarness>
        <UsagePage />
      </AddressHarness>
    </NextIntlClientProvider>,
  );
}

/** The current UTC month, as the screen defaults to it. */
function thisMonth(): string {
  const now = new Date();
  return `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, "0")}`;
}

const row = (key: string, label: string, over: Partial<UsageRow> = {}): UsageRow => ({
  key,
  label,
  calls: 1,
  input_tokens: 100,
  output_tokens: 10,
  total_tokens: 110,
  usd_estimate: "0.001000",
  ...over,
});

const TOTALS = {
  calls: 1234,
  input_tokens: 1234567,
  output_tokens: 89012,
  total_tokens: 1323579,
  usd_estimate: "12.345678",
};

const ROWS: Record<string, UsageRow[]> = {
  day: [
    row("2026-11-02", "2026-11-02", {
      calls: 1000,
      input_tokens: 1000000,
      output_tokens: 80000,
      total_tokens: 1080000,
      usd_estimate: "10.000000",
    }),
    row("2026-11-03", "2026-11-03", {
      calls: 234,
      input_tokens: 234567,
      output_tokens: 9012,
      total_tokens: 243579,
      usd_estimate: "2.345678",
    }),
  ],
  company: [
    row(T1, "Al-Bayt Contracting", { usd_estimate: "9.000000" }),
    row(GONE, GONE, { usd_estimate: "3.345678" }),
  ],
  job: [row("reading", "reading"), row("links", "links")],
  provider: [
    row("Claude|claude-sonnet-4-5", "Claude · claude-sonnet-4-5"),
    row("Groq|llama", "Groq · llama"),
  ],
};

function usage(group: string, over: Partial<Usage> = {}): Usage {
  return { month: thisMonth(), totals: TOTALS, rows: ROWS[group] ?? ROWS.day, ...over };
}

const call = (over: Partial<UsageCall> = {}): UsageCall => ({
  at: "2026-11-03T09:15:00Z",
  tenant_id: T1,
  tenant_name: "Al-Bayt Contracting",
  job: "questions",
  task: "ask",
  provider: "Claude",
  model: "claude-sonnet-4-5",
  input_tokens: 1500,
  output_tokens: 300,
  usd_estimate: "0.009000",
  outcome: "answered",
  ...over,
});

const provider = (name: string): Provider => ({
  id: `p-${name}`,
  name,
  kind: "openai_compatible",
  base_url: "https://example.test/v1",
  model: "m",
  key_set: true,
  key_masked: "…abcd",
  price_in_usd: "0.000000",
  price_out_usd: "0.000000",
  context_tokens: 128000,
  confirmed_by: null,
  confirmed_at: null,
  enabled: true,
  in_use: false,
  results: [],
});

const ROUTING: Routing = {
  jobs: {} as Routing["jobs"],
  pins: [],
  companies: [
    { tenant_id: T1, name: "Al-Bayt Contracting" },
    { tenant_id: T2, name: "Najd Developers" },
  ],
};

function mockApi({
  usageFor = (group: string) => usage(group),
  calls = {
    total: 2,
    items: [call(), call({ outcome: "not_verified", tenant_name: null, tenant_id: GONE })],
  },
}: {
  usageFor?: (group: string) => Usage;
  calls?: UsageCalls;
} = {}) {
  vi.spyOn(platformApi, "getRouting").mockResolvedValue(ROUTING);
  vi.spyOn(platformApi, "listProviders").mockResolvedValue([provider("Claude"), provider("Groq")]);
  const getUsage = vi
    .spyOn(platformApi, "getUsage")
    .mockImplementation(async (_filter, group) => usageFor(group));
  const getCalls = vi.spyOn(platformApi, "getUsageCalls").mockResolvedValue(calls);
  return { getUsage, getCalls };
}

/** The value shown on the KPI card of this label. */
const kpi = (label: string) => screen.getByText(label, { selector: "div" }).nextElementSibling;
const foot = () => document.querySelector("tfoot") as HTMLElement;
const view = (name: string) => screen.getByRole("tab", { name });

beforeEach(() => {
  window.history.replaceState(null, "", "/platform/ai/usage");
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AI console: token use", () => {
  it("the totals cards show the API totals for the current UTC month", async () => {
    const { getUsage } = mockApi();
    wrap();
    await waitFor(() => expect(kpi(U.kpi.calls)).toHaveTextContent("1,234"));
    expect(kpi(U.kpi.tokensIn)).toHaveTextContent("1,234,567");
    expect(kpi(U.kpi.tokensOut)).toHaveTextContent("89,012");
    expect(kpi(U.kpi.cost)).toHaveTextContent("12.3457");
    expect(U.kpi.cost.toLowerCase()).toContain("estimate");
    expect(kpi(U.kpi.calls)?.className).toMatch(/tabular-nums/);
    expect(getUsage).toHaveBeenCalledWith({ month: thisMonth() }, "day");
  });

  it("each view requests its group and renders its rows", async () => {
    const { getUsage } = mockApi();
    const user = userEvent.setup();
    wrap();
    expect(await screen.findByText("Nov 2, 2026")).toBeInTheDocument();
    expect(view(U.views.day)).toHaveAttribute("aria-selected", "true");

    await user.click(view(U.views.company));
    expect(
      await screen.findByText("Al-Bayt Contracting", { selector: "td *, td" }),
    ).toBeInTheDocument();
    expect(getUsage).toHaveBeenLastCalledWith({ month: thisMonth() }, "company");
    // A removed company shows its id, and says it was removed.
    const gone = screen.getByText(GONE, { selector: "td *, td" }).closest("tr") as HTMLElement;
    expect(within(gone).getByText(U.companyRemoved)).toBeInTheDocument();

    await user.click(view(U.views.job));
    expect(await screen.findByText(P.jobs.reading, { selector: "td *, td" })).toBeInTheDocument();
    expect(screen.getByText(P.jobs.links, { selector: "td *, td" })).toBeInTheDocument();
    expect(getUsage).toHaveBeenLastCalledWith({ month: thisMonth() }, "job");

    await user.click(view(U.views.provider));
    expect(await screen.findByText("Groq · llama")).toBeInTheDocument();
    expect(getUsage).toHaveBeenLastCalledWith({ month: thisMonth() }, "provider");
    expect(screen.getByRole("columnheader", { name: U.columns.cost })).toBeInTheDocument();
    expect(U.columns.cost).toContain("estimate");
    expect(window.location.search).toBe("?view=provider");
  });

  it("the footer equals the API totals", async () => {
    // Totals that are not the float sum of the rows (0.1 + 0.2): the footer is the API's own.
    mockApi({
      usageFor: () => ({
        month: thisMonth(),
        totals: {
          calls: 2,
          input_tokens: 3000,
          output_tokens: 30,
          total_tokens: 3030,
          usd_estimate: "0.300000",
        },
        rows: [
          row("2026-11-01", "2026-11-01", {
            input_tokens: 1000,
            output_tokens: 10,
            total_tokens: 1010,
            usd_estimate: "0.100000",
          }),
          row("2026-11-02", "2026-11-02", {
            input_tokens: 2000,
            output_tokens: 20,
            total_tokens: 2020,
            usd_estimate: "0.200000",
          }),
        ],
      }),
    });
    wrap();
    await waitFor(() => expect(foot()).not.toBeNull());
    const cells = Array.from(foot().querySelectorAll("td, th")).map((c) => c.textContent);
    expect(cells).toEqual([U.total, "2", "3,000", "30", "3,030", "0.3000"]);
  });

  it("changing a filter updates the address and the request, and goes back to the first page", async () => {
    window.history.replaceState(null, "", "/platform/ai/usage?view=calls&page=2");
    const { getUsage, getCalls } = mockApi({ calls: { total: 120, items: [call()] } });
    const user = userEvent.setup();
    wrap();
    await waitFor(() => expect(getCalls).toHaveBeenCalledWith({ month: thisMonth() }, 50, 50));

    await user.selectOptions(await screen.findByLabelText(U.filters.job), "reading");
    await waitFor(() =>
      expect(getCalls).toHaveBeenLastCalledWith({ month: thisMonth(), job: "reading" }, 50, 0),
    );
    expect(getUsage).toHaveBeenLastCalledWith({ month: thisMonth(), job: "reading" }, "day");
    const params = new URLSearchParams(window.location.search);
    expect(params.get("job")).toBe("reading");
    expect(params.get("view")).toBe("calls");
    expect(params.get("page")).toBeNull();

    await user.selectOptions(screen.getByLabelText(U.filters.company), T2);
    await waitFor(() =>
      expect(getCalls).toHaveBeenLastCalledWith(
        { month: thisMonth(), job: "reading", tenant_id: T2 },
        50,
        0,
      ),
    );
    expect(new URLSearchParams(window.location.search).get("company")).toBe(T2);

    await user.selectOptions(screen.getByLabelText(U.filters.provider), "Groq");
    await waitFor(() =>
      expect(getCalls).toHaveBeenLastCalledWith(
        { month: thisMonth(), job: "reading", tenant_id: T2, provider: "Groq" },
        50,
        0,
      ),
    );
  });

  it("a calls page past the end goes to the last page and puts it in the address", async () => {
    window.history.replaceState(null, "", "/platform/ai/usage?view=calls&page=99");
    const { getCalls } = mockApi({ calls: { total: 120, items: [call()] } });
    wrap();
    await waitFor(() => expect(getCalls).toHaveBeenLastCalledWith({ month: thisMonth() }, 50, 100));
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("page")).toBe("3"));
    expect(await screen.findByText(/101–120/)).toBeInTheDocument();
    expect(screen.queryByText(/4901/)).not.toBeInTheDocument();
  });

  it("a calls page past the end of a single page drops the page from the address", async () => {
    window.history.replaceState(null, "", "/platform/ai/usage?view=calls&page=4");
    const { getCalls } = mockApi({ calls: { total: 2, items: [call()] } });
    wrap();
    await waitFor(() => expect(getCalls).toHaveBeenLastCalledWith({ month: thisMonth() }, 50, 0));
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("page")).toBeNull());
    expect(new URLSearchParams(window.location.search).get("view")).toBe("calls");
  });

  it("the month picker offers only valid months, and a chosen month is requested", async () => {
    const { getUsage } = mockApi();
    const user = userEvent.setup();
    wrap();
    const month = (await screen.findByLabelText(U.filters.month)) as HTMLSelectElement;
    const year = screen.getByLabelText(U.filters.year) as HTMLSelectElement;
    expect(Array.from(month.options).map((o) => o.value)).toEqual([
      "01",
      "02",
      "03",
      "04",
      "05",
      "06",
      "07",
      "08",
      "09",
      "10",
      "11",
      "12",
    ]);
    const years = Array.from(year.options).map((o) => Number(o.value));
    expect(years[0]).toBeGreaterThanOrEqual(2000);
    expect(years).toContain(new Date().getUTCFullYear());
    expect(years.every((y) => y >= 2000 && y <= 9998)).toBe(true);

    await user.selectOptions(year, "2025");
    await user.selectOptions(month, "03");
    await waitFor(() => expect(getUsage).toHaveBeenLastCalledWith({ month: "2025-03" }, "day"));
    expect(new URLSearchParams(window.location.search).get("month")).toBe("2025-03");
  });

  it("the address restores the whole view", async () => {
    window.history.replaceState(
      null,
      "",
      `/platform/ai/usage?view=provider&month=2026-10&company=${T1}&job=links&provider=Groq`,
    );
    const { getUsage } = mockApi();
    wrap();
    await waitFor(() =>
      expect(getUsage).toHaveBeenCalledWith(
        { month: "2026-10", tenant_id: T1, job: "links", provider: "Groq" },
        "provider",
      ),
    );
    expect(view(U.views.provider)).toHaveAttribute("aria-selected", "true");
    expect((screen.getByLabelText(U.filters.month) as HTMLSelectElement).value).toBe("10");
    expect((screen.getByLabelText(U.filters.year) as HTMLSelectElement).value).toBe("2026");
    await waitFor(() =>
      expect((screen.getByLabelText(U.filters.company) as HTMLSelectElement).value).toBe(T1),
    );
    expect((screen.getByLabelText(U.filters.job) as HTMLSelectElement).value).toBe("links");
    expect((screen.getByLabelText(U.filters.provider) as HTMLSelectElement).value).toBe("Groq");
  });

  it("values the API would refuse are not sent from the address", async () => {
    window.history.replaceState(
      null,
      "",
      "/platform/ai/usage?view=nope&month=1999-13&company=not-a-uuid&job=cooking&page=-3",
    );
    const { getUsage } = mockApi();
    wrap();
    await waitFor(() => expect(getUsage).toHaveBeenCalledWith({ month: thisMonth() }, "day"));
    expect(view(U.views.day)).toHaveAttribute("aria-selected", "true");
  });

  it("the Calls view pages with the pager, 50 at a time", async () => {
    const { getCalls } = mockApi({ calls: { total: 120, items: [call()] } });
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("tab", { name: U.views.calls }));
    await waitFor(() => expect(getCalls).toHaveBeenCalledWith({ month: thisMonth() }, 50, 0));
    expect(await screen.findByText("1–50 of 120")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(getCalls).toHaveBeenLastCalledWith({ month: thisMonth() }, 50, 50));
    expect(new URLSearchParams(window.location.search).get("page")).toBe("2");
    expect(await screen.findByText("51–100 of 120")).toBeInTheDocument();
    // The footer is the month's totals, from the API, on every page.
    const cells = Array.from(foot().querySelectorAll("td, th")).map((c) => c.textContent);
    expect(cells).toContain("1,234,567");
    expect(cells).toContain("12.3457");
  });

  it("an outcome of not_verified reads Not verified, and a removed company shows its id", async () => {
    window.history.replaceState(null, "", "/platform/ai/usage?view=calls");
    mockApi();
    wrap();
    const rows = await screen.findAllByTestId("usage-call");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText(U.outcomes.answered)).toBeInTheDocument();
    expect(within(rows[0]).getByText(P.jobs.questions)).toBeInTheDocument();
    expect(within(rows[0]).getByText("1,500")).toBeInTheDocument();
    expect(within(rows[0]).getByText("0.0090")).toBeInTheDocument();
    expect(within(rows[1]).getByText(U.outcomes.not_verified)).toBeInTheDocument();
    expect(within(rows[1]).queryByText("not_verified")).toBeNull();
    expect(within(rows[1]).getByText(GONE)).toBeInTheDocument();
  });

  it("an empty month shows the empty state", async () => {
    mockApi({
      usageFor: () => ({
        month: thisMonth(),
        totals: {
          calls: 0,
          input_tokens: 0,
          output_tokens: 0,
          total_tokens: 0,
          usd_estimate: "0.000000",
        },
        rows: [],
      }),
    });
    wrap();
    expect(await screen.findByText(U.emptyBody)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("a failed call is said in words", async () => {
    mockApi();
    vi.spyOn(platformApi, "getUsage").mockRejectedValue(
      new ApiError(422, "refused", "invalid_request"),
    );
    wrap();
    expect(await screen.findByRole("alert")).toHaveTextContent(P.codes.invalid_request);
  });

  it("Arabic renders with the same figures", async () => {
    mockApi();
    wrap("ar");
    await waitFor(() =>
      expect(
        screen.getByText(UA.kpi.calls, { selector: "div" }).nextElementSibling,
      ).toHaveTextContent(new Intl.NumberFormat("ar-u-nu-latn").format(1234)),
    );
    const fmt = new Intl.NumberFormat("ar-u-nu-latn");
    expect(
      screen.getByText(UA.kpi.tokensIn, { selector: "div" }).nextElementSibling,
    ).toHaveTextContent(fmt.format(1234567));
    const cost = new Intl.NumberFormat("ar-u-nu-latn", {
      minimumFractionDigits: 4,
      maximumFractionDigits: 4,
    }).format(12.3457);
    expect(screen.getByText(UA.kpi.cost, { selector: "div" }).nextElementSibling).toHaveTextContent(
      cost,
    );
    expect(screen.getByRole("tab", { name: UA.views.day })).toBeInTheDocument();
    const cells = Array.from(foot().querySelectorAll("td, th")).map((c) => c.textContent);
    expect(cells).toEqual([
      UA.total,
      fmt.format(1234),
      fmt.format(1234567),
      fmt.format(89012),
      fmt.format(1323579),
      cost,
    ]);
  });

  it("adds no page heading of its own", async () => {
    mockApi();
    wrap();
    await waitFor(() => expect(foot()).not.toBeNull());
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });
});

describe("cost rounding", () => {
  it.each([
    ["12.345678", "12.3457"],
    ["12.345649", "12.3456"],
    ["0.000050", "0.0001"],
    ["0.000049", "0.0000"],
    ["0.000000", "0.0000"],
    ["3", "3.0000"],
    ["99999999999999999.999950", "100000000000000000.0000"],
  ])("rounds %s to %s with no float", (value, expected) => {
    expect(roundDecimal(value)).toBe(expected);
  });
});
