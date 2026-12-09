import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import AiLayout from "@/app/[locale]/(portal)/platform/ai/layout";
import RoutingPage from "@/app/[locale]/(portal)/platform/ai/routing/page";
import { ApiError } from "@/lib/api";
import {
  platformApi,
  type AiSettings,
  type Provider,
  type Routing,
  type RoutingJob,
} from "@/lib/platform-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/platform/ai/routing",
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";
const OWNER = entitlements({ status: "none", is_platform_owner: true, is_admin: false });
const P = en.platform.ai;
const R = P.routing;

function wrap(locale: Locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(
        <AiLayout>
          <RoutingPage />
        </AiLayout>,
        OWNER,
      )}
    </NextIntlClientProvider>,
  );
}

const settings: AiSettings = {
  enabled: true,
  monthly_cap_usd: 50,
  month_spend_usd: 1,
  status: "ok",
  mode: "settings",
};

const base = (over: Partial<Provider>): Provider => ({
  id: "x",
  name: "x",
  kind: "openai_compatible",
  base_url: "https://example.test/v1",
  model: "m",
  key_set: true,
  key_masked: "…abcd",
  price_in_usd: "0.000000",
  price_out_usd: "0.000000",
  context_tokens: 128000,
  confirmed_by: "owner@manara.test",
  confirmed_at: "2026-11-20T10:00:00Z",
  enabled: true,
  in_use: false,
  results: [],
  ...over,
});

const result = (job: string, passed: boolean, current = true) => ({
  job,
  passed,
  score: passed ? "0.9700" : "0.6000",
  ran_at: "2026-11-26T09:00:00Z",
  prompt_version: "1",
  current,
});

const CLAUDE = base({
  id: "p-claude",
  name: "Claude",
  kind: "claude",
  base_url: null,
  in_use: true,
});
const CLAUDE2 = base({ id: "p-claude2", name: "Claude backup", kind: "claude", base_url: null });
// Not passed: listed, but disabled for the cited jobs; allowed for Link suggestions.
const FREE = base({ id: "p-free", name: "OpenRouter free", results: [result("questions", false)] });
// Passed questions, reading and the tools check: allowed everywhere, and for a pin.
const GOOD = base({
  id: "p-good",
  name: "Groq passed",
  results: [result("questions", true), result("reading", true), result("tools", true)],
});
// Passed the accuracy tests but not the tools check: fine for the cited jobs, not for the agent.
const NO_TOOLS = base({
  id: "p-notools",
  name: "Mistral no tools",
  results: [result("questions", true), result("reading", true)],
});
// Switched off: disabled everywhere.
const OFF = base({ id: "p-off", name: "Mistral off", enabled: false });
const PROVIDERS = [CLAUDE, CLAUDE2, FREE, GOOD, OFF];

const job = (over: Partial<RoutingJob> = {}): RoutingJob => ({
  primary_id: "p-claude",
  fallback_id: null,
  cited: true,
  tools: false,
  primary_ok: true,
  fallback_ok: null,
  ...over,
});

const routing = (over: Partial<Routing> = {}): Routing => ({
  jobs: {
    questions: job({ fallback_id: "p-claude2", fallback_ok: true }),
    reading: job(),
    drafting: job(),
    links: job({ cited: false, primary_id: "p-free" }),
    analysis: job(),
    agent: job({ tools: true }),
    agent_fast: job({ cited: false }),
    agent_quick: job({ cited: false, tools: true }),
    agent_review: job(),
  },
  pins: [
    { tenant_id: "t-1", tenant_name: "Al-Bayt Contracting", provider_id: "p-claude", ok: true },
  ],
  companies: [
    { tenant_id: "t-1", name: "Al-Bayt Contracting" },
    { tenant_id: "t-2", name: "Najd Developers" },
  ],
  ...over,
});

const FULL_JOBS = {
  questions: { primary_id: "p-claude", fallback_id: "p-claude2" },
  reading: { primary_id: "p-claude", fallback_id: null },
  drafting: { primary_id: "p-claude", fallback_id: null },
  links: { primary_id: "p-free", fallback_id: null },
  analysis: { primary_id: "p-claude", fallback_id: null },
  agent: { primary_id: "p-claude", fallback_id: null },
  agent_fast: { primary_id: "p-claude", fallback_id: null },
  agent_quick: { primary_id: "p-claude", fallback_id: null },
  agent_review: { primary_id: "p-claude", fallback_id: null },
};

function mockApi(r: Routing = routing(), providers: Provider[] = PROVIDERS) {
  vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
  vi.spyOn(platformApi, "listProviders").mockResolvedValue(providers);
  return vi.spyOn(platformApi, "getRouting").mockResolvedValue(r);
}

const group = async (name: string) => screen.findByRole("group", { name });
const primary = (g: HTMLElement) => within(g).getByLabelText(R.primary) as HTMLSelectElement;
const fallback = (g: HTMLElement) => within(g).getByLabelText(R.fallback) as HTMLSelectElement;
const option = (select: HTMLSelectElement, id: string) =>
  Array.from(select.options).find((o) => o.value === id) as HTMLOptionElement;

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AI console: routing", () => {
  it("every job renders with its current choices", async () => {
    mockApi();
    wrap();
    const q = await group(P.jobs.questions);
    expect(primary(q).value).toBe("p-claude");
    expect(fallback(q).value).toBe("p-claude2");
    for (const key of ["reading", "drafting"] as const) {
      const g = await group(P.jobs[key]);
      expect(primary(g).value).toBe("p-claude");
      expect(fallback(g).value).toBe("");
      expect(within(g).getByText(R.cited)).toBeInTheDocument();
    }
    const links = await group(P.jobs.links);
    expect(primary(links).value).toBe("p-free");
    expect(within(links).queryByText(R.cited)).toBeNull();
    expect(within(links).getByText(R.descriptions.links)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: R.save }).className).toMatch(/linear-gradient/);
  });

  it("a not-passed provider is disabled in the cited jobs' selects and enabled for Link suggestions", async () => {
    mockApi();
    wrap();
    for (const key of ["questions", "reading", "drafting"] as const) {
      const g = await group(P.jobs[key]);
      for (const select of [primary(g), fallback(g)]) {
        const free = option(select, "p-free");
        expect(free.disabled).toBe(true);
        expect(free.textContent).toContain(R.reasons.notPassed);
        expect(option(select, "p-good").disabled).toBe(false);
        expect(option(select, "p-off").disabled).toBe(true);
        expect(option(select, "p-off").textContent).toContain(R.reasons.off);
      }
    }
    const links = await group(P.jobs.links);
    expect(option(primary(links), "p-free").disabled).toBe(false);
    expect(option(fallback(links), "p-free").disabled).toBe(false);
    // Switched off is disabled everywhere.
    expect(option(primary(links), "p-off").disabled).toBe(true);
  });

  it("a stored choice that is no longer allowed shows a warning in words", async () => {
    const r = routing();
    r.jobs.reading = job({ primary_id: "p-free", primary_ok: false });
    mockApi(r);
    wrap();
    const g = await group(P.jobs.reading);
    expect(within(g).getByText(R.notAllowedPill)).toBeInTheDocument();
    expect(within(g).getByText(R.notAllowed.notPassed)).toBeInTheDocument();
  });

  it("choosing the same provider as primary and fallback shows a validation sentence and does not save", async () => {
    mockApi();
    const put = vi.spyOn(platformApi, "putRouting");
    const user = userEvent.setup();
    wrap();
    const g = await group(P.jobs.reading);
    await user.selectOptions(fallback(g), "p-claude");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(within(g).getByRole("alert")).toHaveTextContent(R.sameProvider);
    expect(fallback(g)).toHaveAttribute("aria-invalid", "true");
    expect(put).not.toHaveBeenCalled();
  });

  it("saving sends the changed job only with the full routing", async () => {
    mockApi();
    const after = routing();
    after.jobs.links = job({ cited: false, primary_id: "p-good" });
    const put = vi.spyOn(platformApi, "putRouting").mockResolvedValue(after);
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put).toHaveBeenCalledWith({
      jobs: { ...FULL_JOBS, links: { primary_id: "p-good", fallback_id: null } },
    });
    expect(await screen.findByText(R.saved)).toBeInTheDocument();
    expect(primary(links).value).toBe("p-good");
  });

  it("a provider_not_passed answer shows its sentence and the stored routing again", async () => {
    const get = mockApi();
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "provider_not_passed"),
    );
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(P.codes.provider_not_passed)).toBeInTheDocument();
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
    expect(primary(links).value).toBe("p-free");
  });
});

describe("AI console: routing the agent jobs", () => {
  const WITH_NO_TOOLS = [...PROVIDERS, NO_TOOLS];

  it("shows the three agent rows with their labels and help text", async () => {
    mockApi(routing(), WITH_NO_TOOLS);
    wrap();
    const labels = {
      agent: "Agent — reasoning",
      agent_fast: "Agent — quick steps",
      agent_review: "Agent — second opinion",
    } as const;
    for (const key of ["agent", "agent_fast", "agent_review"] as const) {
      expect(P.jobs[key]).toBe(labels[key]);
      const g = await group(P.jobs[key]);
      expect(primary(g).value).toBe("p-claude");
      expect(within(g).getByText(R.descriptions[key])).toBeInTheDocument();
    }
    const fast = await group(P.jobs.agent_fast);
    expect(within(fast).queryByText(R.toolsJob)).toBeNull();
    expect(within(fast).queryByText(R.cited)).toBeNull();
    const agent = await group(P.jobs.agent);
    expect(within(agent).getByText(R.toolsJob)).toBeInTheDocument();
    expect(within(agent).getByText(R.cited)).toBeInTheDocument();
    expect(within(agent).getByText(R.toolsRule)).toBeInTheDocument();
    // The second opinion calls no tools: cited, but no tools check.
    const review = await group(P.jobs.agent_review);
    expect(within(review).getByText(R.cited)).toBeInTheDocument();
    expect(within(review).queryByText(R.toolsJob)).toBeNull();
    expect(within(review).queryByText(R.toolsRule)).toBeNull();
  });

  it("a provider without a tools pass is disabled for the agent only", async () => {
    mockApi(routing(), WITH_NO_TOOLS);
    wrap();
    const g = await group(P.jobs.agent);
    for (const select of [primary(g), fallback(g)]) {
      const o = option(select, "p-notools");
      expect(o.disabled).toBe(true);
      expect(o.textContent).toContain(R.reasons.toolsRequired);
      expect(option(select, "p-good").disabled).toBe(false);
    }
    // The summaries and the second opinion call no tools, and Questions is cited only.
    for (const key of ["agent_fast", "agent_review", "questions"] as const) {
      const g = await group(P.jobs[key]);
      expect(option(primary(g), "p-notools").disabled).toBe(false);
    }
    // Claude needs no tools pass.
    const agent = await group(P.jobs.agent);
    expect(option(primary(agent), "p-claude").disabled).toBe(false);
  });

  it("a stored agent choice without a tools pass is marked in words", async () => {
    const r = routing();
    r.jobs.agent = job({ tools: true, primary_id: "p-notools", primary_ok: false });
    mockApi(r, WITH_NO_TOOLS);
    wrap();
    const g = await group(P.jobs.agent);
    expect(within(g).getByText(R.notAllowedPill)).toBeInTheDocument();
    expect(within(g).getByText(R.notAllowed.toolsRequired)).toBeInTheDocument();
  });

  it("warns on a row whose chosen provider has no tools pass, with a link to run it", async () => {
    // The server calls it ok (say, a stale read), but the provider list shows no tools pass.
    const r = routing();
    r.jobs.agent = job({
      tools: true,
      primary_id: "p-claude",
      fallback_id: "p-notools",
      fallback_ok: true,
    });
    mockApi(r, WITH_NO_TOOLS);
    wrap();
    const g = await group(P.jobs.agent);
    const warning = within(g).getByRole("alert");
    expect(warning).toHaveTextContent(R.toolsWarning.replace("{name}", NO_TOOLS.name));
    expect(within(warning).getByRole("link", { name: R.toolsLink })).toHaveAttribute(
      "href",
      "/platform/ai",
    );
    // No such warning on the other agent rows.
    expect(within(await group(P.jobs.agent_review)).queryByRole("alert")).toBeNull();
  });

  it("a tools_check_required answer shows its sentence and the stored routing again", async () => {
    const get = mockApi(routing(), WITH_NO_TOOLS);
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "tools_check_required"),
    );
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(P.codes.tools_check_required)).toBeInTheDocument();
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
  });

  it("a pin to a provider without a tools pass is disabled", async () => {
    mockApi(routing(), WITH_NO_TOOLS);
    wrap();
    const form = await screen.findByRole("form", { name: R.pins.addTitle });
    const select = within(form).getByLabelText(R.pins.provider) as HTMLSelectElement;
    expect(option(select, "p-notools").disabled).toBe(true);
    expect(option(select, "p-notools").textContent).toContain(R.reasons.toolsRequired);
    expect(option(select, "p-good").disabled).toBe(false);
  });

  it("reads the agent rows in Arabic", async () => {
    mockApi(routing(), WITH_NO_TOOLS);
    wrap("ar");
    const A = ar.platform.ai;
    for (const key of ["agent", "agent_fast", "agent_review"] as const) {
      const g = await group(A.jobs[key]);
      expect(within(g).getByText(A.routing.descriptions[key])).toBeInTheDocument();
    }
  });
});

describe("AI console: routing saved over newer changes", () => {
  it("another job's newer server value is kept (two tabs)", async () => {
    const fresh = routing();
    fresh.jobs.questions = job({ primary_id: "p-good", fallback_id: null });
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue(PROVIDERS);
    vi.spyOn(platformApi, "getRouting").mockResolvedValue(fresh).mockResolvedValueOnce(routing());
    const put = vi.spyOn(platformApi, "putRouting").mockResolvedValue(fresh);
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put).toHaveBeenCalledWith({
      jobs: {
        ...FULL_JOBS,
        questions: { primary_id: "p-good", fallback_id: null },
        links: { primary_id: "p-good", fallback_id: null },
      },
    });
  });

  it("editing only a primary keeps the server's current fallback", async () => {
    const fresh = routing();
    fresh.jobs.reading = job({ fallback_id: "p-claude2", fallback_ok: true });
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue(PROVIDERS);
    vi.spyOn(platformApi, "getRouting").mockResolvedValue(fresh).mockResolvedValueOnce(routing());
    const put = vi.spyOn(platformApi, "putRouting").mockResolvedValue(fresh);
    const user = userEvent.setup();
    wrap();
    const reading = await group(P.jobs.reading);
    await user.selectOptions(primary(reading), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][0].jobs?.reading).toEqual({
      primary_id: "p-good",
      fallback_id: "p-claude2",
    });
  });

  it("an edit to a choice changed elsewhere is not saved", async () => {
    const fresh = routing();
    fresh.jobs.links = job({ cited: false, primary_id: "p-claude" });
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue(PROVIDERS);
    vi.spyOn(platformApi, "getRouting").mockResolvedValue(fresh).mockResolvedValueOnce(routing());
    const put = vi.spyOn(platformApi, "putRouting");
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(R.changedElsewhere)).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
    await waitFor(() => expect(primary(links).value).toBe("p-claude"));
  });

  it("a stored choice the API would refuse is marked on its select and nothing is sent", async () => {
    const r = routing();
    r.jobs.reading = job({ primary_id: "p-free", primary_ok: false });
    mockApi(r);
    const put = vi.spyOn(platformApi, "putRouting");
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    const reading = await group(P.jobs.reading);
    const sentence = R.chooseOtherFirst.replace("{job}", P.jobs.reading);
    expect(await within(reading).findByRole("alert")).toHaveTextContent(sentence);
    expect(primary(reading)).toHaveAttribute("aria-invalid", "true");
    expect(primary(reading)).toHaveFocus();
    expect(put).not.toHaveBeenCalled();
  });

  it("both forms are blocked while a save is in flight", async () => {
    mockApi();
    let finish: (r: Routing) => void = () => {};
    vi.spyOn(platformApi, "putRouting").mockReturnValue(
      new Promise<Routing>((resolve) => {
        finish = resolve;
      }),
    );
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    const form = screen.getByRole("form", { name: R.pins.addTitle });
    await waitFor(() =>
      expect(within(form).getByRole("button", { name: R.pins.pin })).toBeDisabled(),
    );
    finish(routing());
    await waitFor(() =>
      expect(within(form).getByRole("button", { name: R.pins.pin })).toBeEnabled(),
    );
  });

  it("with no provider at all, points to the Providers tab", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue([]);
    vi.spyOn(platformApi, "getRouting").mockResolvedValue(routing({ pins: [] }));
    wrap();
    expect(await screen.findByText(R.noProviders)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: R.noProvidersLink })).toHaveAttribute(
      "href",
      "/platform/ai",
    );
    expect(screen.queryByRole("button", { name: R.save })).toBeNull();
  });
});

describe("AI console: company pins", () => {
  it("says a pin has no fallback, and offers only the companies the API lists", async () => {
    mockApi();
    wrap();
    expect(await screen.findByText(R.pins.intro)).toBeInTheDocument();
    const form = screen.getByRole("form", { name: R.pins.addTitle });
    const company = within(form).getByLabelText(R.pins.company) as HTMLSelectElement;
    expect(Array.from(company.options).map((o) => o.textContent)).toEqual([
      R.pins.chooseCompany,
      R.pins.companyPinned.replace("{name}", "Al-Bayt Contracting").replace("{provider}", "Claude"),
      "Najd Developers",
    ]);
    const prov = within(form).getByLabelText(R.pins.provider) as HTMLSelectElement;
    expect(option(prov, "p-free").disabled).toBe(true);
    expect(option(prov, "p-off").disabled).toBe(true);
    expect(option(prov, "p-good").disabled).toBe(false);
  });

  it("pin and unpin call the API and update the table", async () => {
    mockApi();
    const pinned = routing({
      pins: [
        ...routing().pins,
        { tenant_id: "t-2", tenant_name: "Najd Developers", provider_id: "p-good", ok: true },
      ],
    });
    const unpinned = routing({ pins: [pinned.pins[1]] });
    const put = vi
      .spyOn(platformApi, "putRouting")
      .mockResolvedValueOnce(pinned)
      .mockResolvedValueOnce(unpinned);
    const user = userEvent.setup();
    wrap();
    const form = await screen.findByRole("form", { name: R.pins.addTitle });
    await user.selectOptions(within(form).getByLabelText(R.pins.company), "t-2");
    await user.selectOptions(within(form).getByLabelText(R.pins.provider), "p-good");
    await user.click(within(form).getByRole("button", { name: R.pins.pin }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith({ pins: [{ tenant_id: "t-2", provider_id: "p-good" }] }),
    );
    const table = screen.getByRole("table", { name: R.pins.tableCaption });
    expect(await within(table).findByText("Najd Developers")).toBeInTheDocument();
    expect(within(table).getByText("Groq passed")).toBeInTheDocument();

    await user.click(
      within(table).getByRole("button", {
        name: R.pins.unpinNamed.replace("{name}", "Al-Bayt Contracting"),
      }),
    );
    const yes = within(table).getByRole("button", { name: R.pins.unpinYes });
    expect(yes.className).toMatch(/bg-nav/);
    expect(yes).toHaveFocus();
    await user.click(yes);
    await waitFor(() =>
      expect(put).toHaveBeenLastCalledWith({ pins: [{ tenant_id: "t-1", provider_id: null }] }),
    );
    await waitFor(() => expect(within(table).queryByText("Al-Bayt Contracting")).toBeNull());
    expect(
      screen.getByText(R.pins.unpinned.replace("{name}", "Al-Bayt Contracting")),
    ).toHaveFocus();
  });

  it("cancelling an unpin puts the focus back on its button", async () => {
    mockApi();
    const put = vi.spyOn(platformApi, "putRouting");
    const user = userEvent.setup();
    wrap();
    const table = await screen.findByRole("table", { name: R.pins.tableCaption });
    const unpin = within(table).getByRole("button", {
      name: R.pins.unpinNamed.replace("{name}", "Al-Bayt Contracting"),
    });
    await user.click(unpin);
    await user.click(within(table).getByRole("button", { name: R.pins.cancel }));
    expect(
      within(table).getByRole("button", {
        name: R.pins.unpinNamed.replace("{name}", "Al-Bayt Contracting"),
      }),
    ).toHaveFocus();
    expect(put).not.toHaveBeenCalled();
  });

  it("a refused pin shows its sentence and the stored pins again", async () => {
    const get = mockApi();
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "provider_off"),
    );
    const user = userEvent.setup();
    wrap();
    const form = await screen.findByRole("form", { name: R.pins.addTitle });
    await user.selectOptions(within(form).getByLabelText(R.pins.company), "t-2");
    await user.selectOptions(within(form).getByLabelText(R.pins.provider), "p-good");
    await user.click(within(form).getByRole("button", { name: R.pins.pin }));
    expect(await screen.findByText(P.codes.provider_off)).toBeInTheDocument();
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it("a pin no longer allowed shows a warning in words", async () => {
    mockApi(
      routing({
        pins: [
          { tenant_id: "t-1", tenant_name: "Al-Bayt Contracting", provider_id: "p-off", ok: false },
        ],
      }),
    );
    wrap();
    const table = await screen.findByRole("table", { name: R.pins.tableCaption });
    expect(within(table).getByText(R.notAllowedPill)).toBeInTheDocument();
    expect(within(table).getByText(R.notAllowed.off)).toBeInTheDocument();
  });

  it("says so when no company is pinned", async () => {
    mockApi(routing({ pins: [] }));
    wrap();
    expect(await screen.findByText(R.pins.empty)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: R.pins.tableCaption })).toBeNull();
  });

  it("a pin whose company no longer exists renders and can be unpinned", async () => {
    mockApi(
      routing({
        pins: [{ tenant_id: "t-gone", tenant_name: null, provider_id: "p-claude", ok: true }],
      }),
    );
    const put = vi.spyOn(platformApi, "putRouting").mockResolvedValue(routing({ pins: [] }));
    const user = userEvent.setup();
    wrap();
    const table = await screen.findByRole("table", { name: R.pins.tableCaption });
    expect(within(table).getByText(R.pins.goneCompany)).toBeInTheDocument();
    await user.click(
      within(table).getByRole("button", {
        name: R.pins.unpinNamed.replace("{name}", R.pins.goneCompany),
      }),
    );
    await user.click(within(table).getByRole("button", { name: R.pins.unpinYes }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith({ pins: [{ tenant_id: "t-gone", provider_id: null }] }),
    );
    expect(await screen.findByText(R.pins.empty)).toBeInTheDocument();
  });

  it("a pinning answer for the demo company shows its sentence", async () => {
    mockApi();
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "demo_company"),
    );
    const user = userEvent.setup();
    wrap();
    const form = await screen.findByRole("form", { name: R.pins.addTitle });
    await user.selectOptions(within(form).getByLabelText(R.pins.company), "t-2");
    await user.selectOptions(within(form).getByLabelText(R.pins.provider), "p-claude");
    await user.click(within(form).getByRole("button", { name: R.pins.pin }));
    expect(await screen.findByText(P.codes.demo_company)).toBeInTheDocument();
  });
});

describe("AI console: routing in Arabic", () => {
  it("renders the jobs and the pins in Arabic", async () => {
    mockApi();
    wrap("ar");
    const A = ar.platform.ai;
    expect(await screen.findByRole("group", { name: A.jobs.questions })).toBeInTheDocument();
    expect(screen.getByText(A.routing.pins.intro)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: A.routing.save })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});

describe("AI console: routing shown as saved only after a real reload", () => {
  it("a failed re-read before the save says nothing about the screen showing the saved routing", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue(PROVIDERS);
    vi.spyOn(platformApi, "getRouting")
      .mockResolvedValueOnce(routing())
      .mockRejectedValue(new ApiError(503, "down", "connection_error"));
    const put = vi.spyOn(platformApi, "putRouting");
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(P.codes.connection_error)).toBeInTheDocument();
    expect(screen.queryByText(R.reloaded)).not.toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
  });

  it("a refused save whose reload fails does not say the screen shows the saved routing", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings);
    vi.spyOn(platformApi, "listProviders").mockResolvedValue(PROVIDERS);
    const get = vi
      .spyOn(platformApi, "getRouting")
      .mockResolvedValueOnce(routing())
      .mockResolvedValueOnce(routing())
      .mockRejectedValue(new ApiError(503, "down", "connection_error"));
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "provider_not_passed"),
    );
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(P.codes.provider_not_passed)).toBeInTheDocument();
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
    expect(screen.queryByText(R.reloaded)).not.toBeInTheDocument();
  });

  it("a refused save that reloads says so", async () => {
    mockApi();
    vi.spyOn(platformApi, "putRouting").mockRejectedValue(
      new ApiError(422, "refused", "provider_not_passed"),
    );
    const user = userEvent.setup();
    wrap();
    const links = await group(P.jobs.links);
    await user.selectOptions(primary(links), "p-good");
    await user.click(screen.getByRole("button", { name: R.save }));
    expect(await screen.findByText(R.reloaded)).toBeInTheDocument();
  });
});
