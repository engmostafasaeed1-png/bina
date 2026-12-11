import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import AiLayout from "@/app/[locale]/(portal)/platform/ai/layout";
import ProvidersPage from "@/app/[locale]/(portal)/platform/ai/page";
import { ApiError } from "@/lib/api";
import {
  platformApi,
  PROVIDER_PRESETS,
  REMOVE_KEY,
  type AiSettings,
  type Provider,
  type Routing,
  type ToolsCheckEstimate,
  type ToolsCheckRun,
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
  usePathname: () => "/platform/ai",
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";
const OWNER = entitlements({ status: "none", is_platform_owner: true, is_admin: false });
const P = en.platform.ai;

function wrap(locale: Locale = "en", ent = OWNER) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(
        <AiLayout>
          <ProvidersPage />
        </AiLayout>,
        ent,
      )}
    </NextIntlClientProvider>,
  );
}

const settings = (over: Partial<AiSettings> = {}): AiSettings => ({
  enabled: true,
  monthly_cap_usd: 50,
  month_spend_usd: 12.5,
  status: "ok",
  mode: "settings",
  ...over,
});

const provider = (over: Partial<Provider> = {}): Provider => ({
  id: "p-claude",
  name: "Claude",
  kind: "claude",
  base_url: null,
  model: "claude-opus-5-5",
  key_set: true,
  key_masked: "sk-ant-…WXYZ",
  price_in_usd: "5.000000",
  price_out_usd: "25.000000",
  context_tokens: 200000,
  confirmed_by: "owner@manara.test",
  confirmed_at: "2026-11-20T10:00:00Z",
  enabled: true,
  in_use: true,
  results: [],
  ...over,
});

const openrouter = (over: Partial<Provider> = {}): Provider =>
  provider({
    id: "p-or",
    name: "OpenRouter free",
    kind: "openai_compatible",
    base_url: "https://openrouter.ai/api/v1",
    model: "meta/llama-free",
    key_masked: "…abcd",
    price_in_usd: "0.000000",
    price_out_usd: "0.000000",
    context_tokens: 128000,
    confirmed_by: null,
    confirmed_at: null,
    enabled: false,
    in_use: false,
    results: [
      {
        job: "questions",
        passed: false,
        score: "0.8000",
        ran_at: "2026-11-26T09:00:00Z",
        prompt_version: "qv-1",
        current: true,
      },
    ],
    ...over,
  });

const OTHER_KEY = "gsk_a-typed-key-that-must-never-be-shown-1234";

function mockApi(rows: Provider[] = [provider(), openrouter()]) {
  vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
  return vi.spyOn(platformApi, "listProviders").mockResolvedValue(rows);
}

async function openAdd(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: P.providers.add }));
  return screen.getByRole("form", { name: P.form.addTitle });
}

async function fillOpenAi(user: ReturnType<typeof userEvent.setup>, form: HTMLElement) {
  const f = within(form);
  await user.type(f.getByLabelText(P.form.name), "Groq fast");
  await user.selectOptions(f.getByLabelText(P.form.kind), "openai_compatible");
  await user.selectOptions(f.getByLabelText(P.form.preset), "groq");
  await user.type(f.getByLabelText(P.form.model), "llama-3.3-70b");
  await user.type(f.getByLabelText(P.form.priceIn), "0.59");
  await user.type(f.getByLabelText(P.form.priceOut), "0");
  await user.type(f.getByLabelText(P.form.context), "128000");
}

// This month's cost is read beside the list: answered here, never left to a real request.
let getUsage: MockInstance<typeof platformApi.getUsage>;
let network: MockInstance<typeof fetch>;
beforeEach(() => {
  getUsage = vi.spyOn(platformApi, "getUsage").mockResolvedValue({
    month: "2026-11",
    totals: { calls: 0, input_tokens: 0, output_tokens: 0, total_tokens: 0, usd_estimate: "0" },
    rows: [],
  });
  network = vi.fn<typeof fetch>(async () => {
    throw new Error("a test reached the network");
  });
  vi.stubGlobal("fetch", network);
});

afterEach(() => {
  // Every call of these tests is mocked: none goes out as a request.
  expect(network).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AI console: layout", () => {
  it("a non-owner sees the gate and nothing is called", () => {
    const getAi = vi.spyOn(platformApi, "getAi");
    const list = vi.spyOn(platformApi, "listProviders");
    wrap("en", entitlements({ is_admin: true }));
    expect(screen.getByText(en.platform.ownerOnly)).toBeInTheDocument();
    expect(getAi).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();
  });

  it("has one h1, the three link tabs and the switch card", async () => {
    mockApi();
    wrap();
    await waitFor(() => expect(getUsage).toHaveBeenCalledWith({ month: expect.any(String) }, "day"));
    await screen.findByRole("table", { name: P.providers.tableCaption });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(P.title);

    const tabs = screen.getByRole("navigation", { name: P.tabsLabel });
    const link = (name: string) => within(tabs).getByRole("link", { name });
    expect(link(P.tabs.providers)).toHaveAttribute("href", "/platform/ai");
    expect(link(P.tabs.providers)).toHaveAttribute("aria-current", "page");
    expect(link(P.tabs.routing)).toHaveAttribute("href", "/platform/ai/routing");
    expect(link(P.tabs.usage)).toHaveAttribute("href", "/platform/ai/usage");

    expect(await screen.findByText(P.statuses.ok)).toBeInTheDocument();
    expect(screen.getByText(P.spend)).toBeInTheDocument();
    expect(P.spend.toLowerCase()).toContain("estimate");
    expect(screen.getByText("$12.50 of $50.00")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: P.spendLink })).toHaveAttribute(
      "href",
      "/platform/ai/usage",
    );
  });

  it("saves the master switch and the cap", async () => {
    mockApi();
    const put = vi
      .spyOn(platformApi, "putAi")
      .mockResolvedValue(settings({ enabled: false, monthly_cap_usd: 80, status: "off" }));
    const user = userEvent.setup();
    wrap();

    const cap = await screen.findByLabelText(P.cap);
    await user.clear(cap);
    await user.type(cap, "80");
    await user.click(screen.getByLabelText(P.enabled));
    await user.click(screen.getByRole("button", { name: P.save }));

    await waitFor(() =>
      expect(put).toHaveBeenCalledWith({ enabled: false, monthly_cap_usd: "80" }),
    );
    await waitFor(() => expect(screen.getByTestId("ai-status")).toHaveTextContent(P.statuses.off));
  });

  it("an empty or invalid cap shows a field error, not Saved", async () => {
    mockApi();
    const put = vi.spyOn(platformApi, "putAi");
    const user = userEvent.setup();
    wrap();
    const cap = await screen.findByLabelText(P.cap);
    await user.clear(cap);
    await user.click(screen.getByRole("button", { name: P.save }));
    expect(cap).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(P.capRequired)).toBeInTheDocument();
    expect(screen.queryByText(P.saved)).toBeNull();

    await user.type(cap, "12.345");
    await user.click(screen.getByRole("button", { name: P.save }));
    expect(screen.getByText(P.capInvalid)).toBeInTheDocument();
    expect(screen.queryByText(P.saved)).toBeNull();
    expect(put).not.toHaveBeenCalled();
  });

  it("reads in Arabic", async () => {
    mockApi();
    wrap("ar");
    expect(
      await screen.findByRole("table", { name: ar.platform.ai.providers.tableCaption }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(ar.platform.ai.title);
    expect(screen.getByText(ar.platform.ai.accuracy.notPassed)).toBeInTheDocument();
  });
});

describe("AI console: providers", () => {
  it("lists providers with masked keys only", async () => {
    mockApi();
    wrap();
    const table = await screen.findByRole("table", { name: P.providers.tableCaption });
    for (const col of ["name", "kind", "model", "key", "prices", "accuracy", "on"] as const) {
      expect(
        within(table).getByRole("columnheader", { name: P.providers.cols[col] }),
      ).toBeInTheDocument();
    }
    const claude = within(table).getByText("Claude").closest("tr")!;
    expect(claude).toHaveTextContent("sk-ant-…WXYZ");
    expect(claude).toHaveTextContent(P.providers.kinds.claude);
    expect(claude).toHaveTextContent(P.providers.on);
    const or = within(table).getByText("OpenRouter free").closest("tr")!;
    expect(or).toHaveTextContent("…abcd");
    expect(or).toHaveTextContent(P.providers.off);
    expect(within(or).getByRole("button", { name: `${P.providers.edit} OpenRouter free` }));
    expect(within(or).getByRole("button", { name: `${P.providers.test} OpenRouter free` }));
    expect(within(or).getByRole("button", { name: `${P.providers.delete} OpenRouter free` }));
  });

  it("shows an empty state when there is no provider", async () => {
    mockApi([]);
    wrap();
    expect(await screen.findByText(P.providers.empty)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: P.providers.add })).toBeInTheDocument();
  });

  it("shows a failed result as the words 'Not passed', with its date and the note", async () => {
    mockApi([
      openrouter({
        results: [
          {
            job: "questions",
            passed: false,
            score: "0.8000",
            ran_at: "2026-11-26T09:00:00Z",
            prompt_version: "qv-1",
            current: true,
          },
          {
            job: "reading",
            passed: true,
            score: "0.9600",
            ran_at: "2026-11-26T09:00:00Z",
            prompt_version: "qv-1",
            current: true,
          },
          {
            job: "links",
            passed: true,
            score: "0.9000",
            ran_at: "2026-11-01T09:00:00Z",
            prompt_version: "qv-0",
            current: false,
          },
        ],
      }),
    ]);
    wrap();
    const results = await screen.findByRole("list", {
      name: P.accuracy.listLabel.replace("{name}", "OpenRouter free"),
    });
    const items = within(results).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent(P.jobs.questions);
    expect(items[0]).toHaveTextContent(P.accuracy.notPassed);
    expect(items[0]).toHaveTextContent("80%");
    expect(items[0]).toHaveTextContent("26 Nov 2026");
    expect(items[1]).toHaveTextContent(P.accuracy.passed);
    expect(items[2]).toHaveTextContent(P.accuracy.outdated);
    expect(screen.getByText(P.accuracy.note)).toBeInTheDocument();
    expect(P.accuracy.note).toBe("Small synthetic test: a minimum, not proof on real contracts.");
  });

  it("the Groq preset fills the address", async () => {
    mockApi();
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    const f = within(form);
    await user.selectOptions(f.getByLabelText(P.form.kind), "openai_compatible");
    const groq = PROVIDER_PRESETS.find((p) => p.key === "groq")!;
    expect(groq.base_url).toBe("https://api.groq.com/openai/v1");
    await user.selectOptions(f.getByLabelText(P.form.preset), "groq");
    expect(f.getByLabelText(P.form.address)).toHaveValue("https://api.groq.com/openai/v1");
  });

  it("a Claude provider has no address and sends none", async () => {
    mockApi();
    const create = vi.spyOn(platformApi, "createProvider").mockResolvedValue(provider());
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    const f = within(form);
    expect(f.getByLabelText(P.form.kind)).toHaveValue("claude");
    expect(f.queryByLabelText(P.form.address)).toBeNull();
    expect(f.queryByLabelText(P.form.preset)).toBeNull();
    await user.type(f.getByLabelText(P.form.name), "Claude 2");
    await user.type(f.getByLabelText(P.form.model), "claude-sonnet-5-5");
    await user.type(f.getByLabelText(P.form.priceIn), "3");
    await user.type(f.getByLabelText(P.form.priceOut), "15");
    await user.type(f.getByLabelText(P.form.context), "200000");
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const body = create.mock.calls[0][0];
    expect(body).not.toHaveProperty("base_url");
    expect(body).toMatchObject({ kind: "claude", price_in_usd: "3", context_tokens: 200000 });
  });

  it("sends the typed key once, then the key field is empty", async () => {
    mockApi();
    const saved = openrouter({
      id: "p-groq",
      name: "Groq fast",
      base_url: "https://api.groq.com/openai/v1",
      model: "llama-3.3-70b",
      key_masked: "…1234",
      price_in_usd: "0.590000",
      price_out_usd: "0.000000",
      results: [],
    });
    const create = vi.spyOn(platformApi, "createProvider").mockResolvedValue(saved);
    const update = vi.spyOn(platformApi, "updateProvider").mockResolvedValue(saved);
    const log = vi.spyOn(console, "log");
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    await fillOpenAi(user, form);
    const key = within(form).getByLabelText(P.form.key);
    expect(key).toHaveAttribute("type", "password");
    expect(key).toHaveAttribute("autocomplete", "off");
    expect(key).toHaveValue("");
    await user.type(key, OTHER_KEY);
    await user.click(within(form).getByRole("button", { name: P.form.save }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toEqual({
      name: "Groq fast",
      kind: "openai_compatible",
      base_url: "https://api.groq.com/openai/v1",
      model: "llama-3.3-70b",
      api_key: OTHER_KEY,
      price_in_usd: "0.59",
      price_out_usd: "0",
      context_tokens: 128000,
      confirmed: false,
      enabled: false,
    });
    // The form closes; focus goes to the new row's Edit button; the key is nowhere.
    const editButton = await screen.findByRole("button", {
      name: `${P.providers.edit} Groq fast`,
    });
    expect(screen.queryByRole("form", { name: P.form.addTitle })).toBeNull();
    await waitFor(() => expect(editButton).toHaveFocus());
    expect(screen.getByText(P.providers.saved.replace("{name}", "Groq fast"))).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(OTHER_KEY);

    // Opened again, its key field is empty and never prefilled.
    await user.click(editButton);
    const edit = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "Groq fast"),
    });
    expect(within(edit).getByLabelText(P.form.key)).toHaveValue("");

    // Saving again does not send the key a second time.
    await user.type(within(edit).getByLabelText(P.form.model), "-x");
    await user.click(within(edit).getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
    expect(update.mock.calls[0][1]).toEqual({ model: "llama-3.3-70b-x" });
    expect(JSON.stringify(log.mock.calls)).not.toContain(OTHER_KEY);
    expect(JSON.stringify(window.localStorage)).not.toContain(OTHER_KEY);
  });

  it("'On' cannot be ticked until the confirmation is ticked", async () => {
    mockApi();
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    const f = within(form);
    const on = f.getByLabelText(P.form.enabled);
    expect(on).toBeDisabled();
    expect(on).not.toBeChecked();
    expect(P.form.confirm).toBe(
      "This provider's terms allow confidential customer documents and it does not train on them.",
    );
    const confirm = f.getByLabelText(P.form.confirm);
    await user.click(confirm);
    expect(on).toBeEnabled();
    await user.click(on);
    expect(on).toBeChecked();
    // Unticking the confirmation switches the provider off again.
    await user.click(confirm);
    expect(on).toBeDisabled();
    expect(on).not.toBeChecked();
  });

  it("shows an invalid_provider_address answer beside the address field", async () => {
    mockApi();
    vi.spyOn(platformApi, "createProvider").mockRejectedValue(
      new ApiError(422, "The address must be https…", "invalid_provider_address"),
    );
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    await fillOpenAi(user, form);
    await user.click(within(form).getByRole("button", { name: P.form.save }));

    const address = await within(form).findByLabelText(P.form.address);
    await waitFor(() => expect(address).toHaveAttribute("aria-invalid", "true"));
    const alert = within(form).getByRole("alert");
    expect(alert).toHaveTextContent(P.codes.invalid_provider_address);
    expect(address.getAttribute("aria-describedby")).toContain(alert.id);
  });

  it("checks required fields before calling the API", async () => {
    mockApi();
    const create = vi.spyOn(platformApi, "createProvider");
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    expect(within(form).getByLabelText(P.form.name)).toHaveAttribute("aria-invalid", "true");
    expect(within(form).getByLabelText(P.form.priceIn)).toHaveAttribute("aria-invalid", "true");
    expect(create).not.toHaveBeenCalled();
  });

  it("removes a saved key with the API's remove signal", async () => {
    mockApi();
    const update = vi
      .spyOn(platformApi, "updateProvider")
      .mockResolvedValue(openrouter({ key_set: false, key_masked: null }));
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    const f = within(form);
    expect(f.getByLabelText(P.form.key)).toHaveValue("");
    await user.click(f.getByRole("button", { name: P.form.removeKey }));
    expect(f.getByText(P.form.keyWillGo)).toBeInTheDocument();
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(update).toHaveBeenCalledWith("p-or", { api_key: REMOVE_KEY }));
  });

  it("Delete on an in-use provider shows the provider_in_use sentence", async () => {
    mockApi();
    const del = vi.spyOn(platformApi, "deleteProvider");
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: `${P.providers.delete} Claude` }));
    expect(await screen.findByText(P.codes.provider_in_use)).toBeInTheDocument();
    expect(del).not.toHaveBeenCalled();
  });

  it("Delete asks first, with a dark confirm, and shows an API refusal in words", async () => {
    mockApi();
    const del = vi
      .spyOn(platformApi, "deleteProvider")
      .mockRejectedValueOnce(new ApiError(409, "in use", "provider_in_use"))
      .mockResolvedValueOnce(undefined);
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.delete} OpenRouter free` }),
    );
    expect(del).not.toHaveBeenCalled();
    expect(
      screen.getByText(P.providers.deleteConfirm.replace("{name}", "OpenRouter free")),
    ).toBeInTheDocument();
    const yes = screen.getByRole("button", { name: P.providers.deleteYes });
    expect(yes.className).toContain("bg-nav");
    await user.click(yes);
    expect(await screen.findByText(P.codes.provider_in_use)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: `${P.providers.delete} OpenRouter free` }));
    await user.click(screen.getByRole("button", { name: P.providers.deleteYes }));
    await waitFor(() => expect(del).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("OpenRouter free")).toBeNull());
  });

  it("Run tools check asks with the estimate first, then runs and shows the result", async () => {
    mockApi();
    const estimate: ToolsCheckEstimate = {
      needed: true,
      cases: 2,
      input_tokens: 2400,
      output_tokens: 600,
      usd_estimate: "0.01",
    };
    const run: ToolsCheckRun = {
      result: {
        job: "tools",
        passed: true,
        score: "1.0000",
        ran_at: "2026-12-01T09:00:00Z",
        prompt_version: "1",
        current: true,
      },
      cases: 2,
      passed_cases: 2,
      usd_estimate: "0.008100",
    };
    const ask = vi.spyOn(platformApi, "getToolsCheck").mockResolvedValue(estimate);
    const go = vi.spyOn(platformApi, "runToolsCheck").mockResolvedValue(run);
    const user = userEvent.setup();
    wrap();
    const button = await screen.findByRole("button", {
      name: P.providers.toolsCheckNamed.replace("{name}", "OpenRouter free"),
    });
    // Claude needs none: no button on its row.
    expect(
      screen.queryByRole("button", {
        name: P.providers.toolsCheckNamed.replace("{name}", "Claude"),
      }),
    ).toBeNull();
    await user.click(button);
    expect(ask).toHaveBeenCalledWith("p-or");
    // The warning says what it sends and costs; nothing was run yet.
    const group = await screen.findByRole("group", {
      name: P.providers.toolsCheckNamed.replace("{name}", "OpenRouter free"),
    });
    expect(group).toHaveTextContent("2 short test conversations");
    expect(group).toHaveTextContent("3,000 tokens");
    expect(group).toHaveTextContent("$0.01");
    expect(go).not.toHaveBeenCalled();

    // Cancel runs nothing.
    await user.click(within(group).getByRole("button", { name: P.providers.cancel }));
    expect(go).not.toHaveBeenCalled();
    expect(screen.queryByRole("group", { name: /tools check/i })).toBeNull();

    await user.click(button);
    await user.click(await screen.findByRole("button", { name: P.providers.toolsYes }));
    await waitFor(() => expect(go).toHaveBeenCalledWith("p-or"));
    expect(go).toHaveBeenCalledTimes(1);
    expect(
      await screen.findByText(
        P.providers.toolsPassed
          .replace("{name}", "OpenRouter free")
          .replace("{passed}", "2")
          .replace("{cases}", "2")
          .replace("{cost}", "$0.0081"),
      ),
    ).toBeInTheDocument();
    // The accuracy column shows the new result beside the others.
    const results = screen.getByRole("list", {
      name: P.accuracy.listLabel.replace("{name}", "OpenRouter free"),
    });
    const tools = within(results)
      .getAllByRole("listitem")
      .find((li) => li.textContent?.includes(P.accuracy.toolsJob));
    expect(tools).toHaveTextContent(P.accuracy.passed);
    expect(tools).toHaveTextContent("100%");
  });

  it("a failed tools check is said as not passed, and a refusal in words", async () => {
    mockApi();
    vi.spyOn(platformApi, "getToolsCheck").mockResolvedValue({
      needed: true,
      cases: 2,
      input_tokens: 2400,
      output_tokens: 600,
      usd_estimate: "0.01",
    });
    const go = vi
      .spyOn(platformApi, "runToolsCheck")
      .mockRejectedValueOnce(new ApiError(409, "running", "tools_check_running"))
      .mockResolvedValueOnce({
        result: {
          job: "tools",
          passed: false,
          score: "0.5000",
          ran_at: "2026-12-01T09:00:00Z",
          prompt_version: "1",
          current: true,
        },
        cases: 2,
        passed_cases: 1,
        usd_estimate: "0.004000",
      });
    const user = userEvent.setup();
    wrap();
    const button = await screen.findByRole("button", {
      name: P.providers.toolsCheckNamed.replace("{name}", "OpenRouter free"),
    });
    await user.click(button);
    await user.click(await screen.findByRole("button", { name: P.providers.toolsYes }));
    expect(await screen.findByText(P.codes.tools_check_running)).toBeInTheDocument();
    await user.click(button);
    await user.click(await screen.findByRole("button", { name: P.providers.toolsYes }));
    expect(
      await screen.findByText(
        P.providers.toolsFailed
          .replace("{name}", "OpenRouter free")
          .replace("{passed}", "1")
          .replace("{cases}", "2")
          .replace("{cost}", "$0.004"),
      ),
    ).toBeInTheDocument();
    expect(go).toHaveBeenCalledTimes(2);
  });

  it("the tools check reads in Arabic", async () => {
    mockApi();
    wrap("ar");
    expect(
      await screen.findByRole("button", {
        name: ar.platform.ai.providers.toolsCheckNamed.replace("{name}", "OpenRouter free"),
      }),
    ).toBeInTheDocument();
  });

  it("Test shows ok or the error type's sentence", async () => {
    mockApi();
    const test = vi
      .spyOn(platformApi, "testProvider")
      .mockResolvedValueOnce({ ok: false, code: "rate_limit_error" })
      .mockResolvedValueOnce({ ok: true, code: null });
    const user = userEvent.setup();
    wrap();
    const button = await screen.findByRole("button", {
      name: `${P.providers.test} OpenRouter free`,
    });
    await user.click(button);
    expect(await screen.findByText(P.codes.rate_limit_error, { exact: false })).toBeInTheDocument();
    expect(test).toHaveBeenCalledWith({ id: "p-or" });
    await user.click(button);
    expect(await screen.findByText(P.providers.testOk)).toBeInTheDocument();
  });

  it("tests a draft from the form with the typed key", async () => {
    mockApi();
    const test = vi
      .spyOn(platformApi, "testProvider")
      .mockResolvedValue({ ok: false, code: "authentication_error" });
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    await fillOpenAi(user, form);
    await user.type(within(form).getByLabelText(P.form.key), OTHER_KEY);
    await user.click(within(form).getByRole("button", { name: P.form.test }));
    await waitFor(() =>
      expect(test).toHaveBeenCalledWith({
        kind: "openai_compatible",
        base_url: "https://api.groq.com/openai/v1",
        model: "llama-3.3-70b",
        api_key: OTHER_KEY,
      }),
    );
    expect(
      await within(form).findByText(P.codes.authentication_error, { exact: false }),
    ).toBeInTheDocument();
  });

  it("switching off a provider in use lists what stops, then sends force", async () => {
    mockApi([provider(), openrouter()]);
    const routing: Routing = {
      jobs: {
        questions: {
          primary_id: "p-claude",
          fallback_id: null,
          cited: true,
          tools: false,
          primary_ok: true,
          fallback_ok: null,
        },
        reading: {
          primary_id: "p-or",
          fallback_id: "p-claude",
          cited: true,
          tools: false,
          primary_ok: false,
          fallback_ok: true,
        },
        drafting: {
          primary_id: "p-or",
          fallback_id: null,
          cited: true,
          tools: false,
          primary_ok: false,
          fallback_ok: null,
        },
        links: {
          primary_id: "p-or",
          fallback_id: null,
          cited: false,
          tools: false,
          primary_ok: true,
          fallback_ok: null,
        },
        agent: {
          primary_id: "p-spare",
          fallback_id: null,
          cited: true,
          tools: true,
          primary_ok: true,
          fallback_ok: null,
        },
        agent_fast: {
          primary_id: "p-spare",
          fallback_id: null,
          cited: false,
          tools: false,
          primary_ok: true,
          fallback_ok: null,
        },
        agent_quick: {
          primary_id: "p-spare",
          fallback_id: null,
          cited: true,
          tools: true,
          primary_ok: true,
          fallback_ok: null,
        },
        agent_review: {
          primary_id: "p-spare",
          fallback_id: null,
          cited: true,
          tools: false,
          primary_ok: true,
          fallback_ok: null,
        },
        analysis: {
          primary_id: "p-or",
          fallback_id: null,
          cited: true,
          tools: false,
          primary_ok: false,
          fallback_ok: null,
        },
      },
      pins: [
        { tenant_id: "t-noor", tenant_name: "Al Noor", provider_id: "p-claude", ok: true },
        { tenant_id: "t-gone", tenant_name: null, provider_id: "p-claude", ok: true },
        { tenant_id: "t-other", tenant_name: "Other Co", provider_id: "p-or", ok: false },
      ],
      companies: [],
    };
    const getRouting = vi.spyOn(platformApi, "getRouting").mockResolvedValue(routing);
    const update = vi
      .spyOn(platformApi, "updateProvider")
      .mockRejectedValueOnce(new ApiError(409, "in use", "provider_in_use"))
      .mockResolvedValueOnce(provider({ enabled: false }));
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: `${P.providers.edit} Claude` }));
    const form = screen.getByRole("form", { name: P.form.editTitle.replace("{name}", "Claude") });
    await user.click(within(form).getByLabelText(P.form.enabled));
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    expect(await within(form).findByText(P.form.switchOffWarn)).toBeInTheDocument();
    const stops = await within(form).findByRole("list", { name: P.form.switchOffStops });
    expect(getRouting).toHaveBeenCalledTimes(1);
    const items = within(stops)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(items).toEqual([
      P.form.stopsPrimary.replace("{job}", P.jobs.questions),
      P.form.stopsFallback.replace("{job}", P.jobs.reading),
      P.form.stopsPin.replace("{company}", "Al Noor"),
      P.form.stopsPin.replace("{company}", P.form.removedCompany),
    ]);
    await user.click(within(form).getByRole("button", { name: P.form.switchOffAnyway }));
    await waitFor(() =>
      expect(update).toHaveBeenLastCalledWith("p-claude", { enabled: false, force: true }),
    );
  });

  it("focuses the form's heading when it opens and Add provider again on Close", async () => {
    mockApi();
    const user = userEvent.setup();
    wrap();
    const add = await screen.findByRole("button", { name: P.providers.add });
    await user.click(add);
    expect(screen.getByRole("heading", { name: P.form.addTitle })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: P.form.close }));
    const again = screen.getByRole("button", { name: P.providers.add });
    await waitFor(() => expect(again).toHaveFocus());
  });

  it("returns focus to the row's Edit button on Close and after saving an edit", async () => {
    mockApi();
    vi.spyOn(platformApi, "updateProvider").mockResolvedValue(openrouter({ model: "m-2" }));
    const user = userEvent.setup();
    wrap();
    const edit = () => screen.getByRole("button", { name: `${P.providers.edit} OpenRouter free` });
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    expect(
      screen.getByRole("heading", {
        name: P.form.editTitle.replace("{name}", "OpenRouter free"),
      }),
    ).toHaveFocus();
    await user.click(screen.getByRole("button", { name: P.form.close }));
    await waitFor(() => expect(edit()).toHaveFocus());

    await user.click(edit());
    const model = screen.getByLabelText(P.form.model);
    await user.clear(model);
    await user.type(model, "m-2");
    await user.click(screen.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(edit()).toHaveFocus());
  });

  it("focuses the status notice after a delete", async () => {
    mockApi();
    vi.spyOn(platformApi, "deleteProvider").mockResolvedValue(undefined);
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.delete} OpenRouter free` }),
    );
    await user.click(screen.getByRole("button", { name: P.providers.deleteYes }));
    const done = await screen.findByText(P.providers.deleted.replace("{name}", "OpenRouter free"));
    await waitFor(() => expect(done).toHaveFocus());
  });

  it("asks before discarding unsaved changes when another row's Edit is pressed", async () => {
    mockApi();
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: `${P.providers.edit} Claude` }));
    // No change yet: switching rows needs no question.
    await user.click(screen.getByRole("button", { name: `${P.providers.edit} OpenRouter free` }));
    expect(screen.queryByText(P.providers.discardAsk)).toBeNull();
    const orForm = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    await user.type(within(orForm).getByLabelText(P.form.model), "-changed");

    await user.click(screen.getByRole("button", { name: `${P.providers.edit} Claude` }));
    expect(screen.getByText(P.providers.discardAsk)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: P.providers.discardNo }));
    expect(screen.queryByText(P.providers.discardAsk)).toBeNull();
    expect(within(orForm).getByLabelText(P.form.model)).toHaveValue("meta/llama-free-changed");

    await user.click(screen.getByRole("button", { name: `${P.providers.edit} Claude` }));
    const yes = screen.getByRole("button", { name: P.providers.discardYes });
    expect(yes.className).toContain("bg-nav");
    await user.click(yes);
    expect(
      screen.getByRole("form", { name: P.form.editTitle.replace("{name}", "Claude") }),
    ).toBeInTheDocument();
  });

  it("reads prices with Arabic-Indic digits and a comma, and refuses too many digits", async () => {
    mockApi();
    const create = vi.spyOn(platformApi, "createProvider").mockResolvedValue(openrouter());
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    const f = within(form);
    await user.type(f.getByLabelText(P.form.name), "Local");
    await user.selectOptions(f.getByLabelText(P.form.kind), "openai_compatible");
    await user.selectOptions(f.getByLabelText(P.form.preset), "ollama");
    await user.type(f.getByLabelText(P.form.model), "qwen");
    const priceIn = f.getByLabelText(P.form.priceIn);
    const priceOut = f.getByLabelText(P.form.priceOut);
    expect(priceIn).toHaveAttribute("type", "text");
    expect(priceIn).toHaveAttribute("inputmode", "decimal");
    await user.type(priceIn, "٠٫٥٩");
    await user.type(priceOut, "1,1234567");
    await user.type(f.getByLabelText(P.form.context), "١٢٨٠٠٠");
    await user.click(f.getByRole("button", { name: P.form.save }));
    expect(priceOut).toHaveAttribute("aria-invalid", "true");
    expect(f.getByText(P.form.priceInvalid)).toBeInTheDocument();
    expect(priceIn).not.toHaveAttribute("aria-invalid");
    expect(create).not.toHaveBeenCalled();

    await user.clear(priceOut);
    await user.type(priceOut, "1234567");
    await user.click(f.getByRole("button", { name: P.form.save }));
    expect(priceOut).toHaveAttribute("aria-invalid", "true");
    expect(create).not.toHaveBeenCalled();

    await user.clear(priceOut);
    await user.type(priceOut, "15,5");
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toMatchObject({
      price_in_usd: "0.59",
      price_out_usd: "15.5",
      context_tokens: 128000,
    });
  });

  it("refuses a context size above the backend's maximum", async () => {
    mockApi();
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    const context = within(form).getByLabelText(P.form.context);
    await user.type(context, "100000001");
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    expect(context).toHaveAttribute("aria-invalid", "true");
    expect(within(form).getByText(P.form.contextInvalid)).toBeInTheDocument();
  });

  it("asks to save or type the key before testing a changed saved provider", async () => {
    mockApi();
    const test = vi.spyOn(platformApi, "testProvider");
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    await user.type(within(form).getByLabelText(P.form.model), "-2");
    await user.click(within(form).getByRole("button", { name: P.form.test }));
    expect(within(form).getByText(P.form.testNeedsSave)).toBeInTheDocument();
    expect(test).not.toHaveBeenCalled();
  });
});

describe("AI console: words", () => {
  const NEW_CODES = [
    "answer_not_verified",
    "scanned_needs_claude",
    "provider_not_passed",
    "provider_off",
    "provider_in_use",
    "invalid_provider_address",
    "authentication_error",
    "permission_error",
    "not_found_error",
    "rate_limit_error",
    "invalid_request_error",
    "api_error",
    "connection_error",
    "unexpected_response",
  ] as const;

  it.each(NEW_CODES)("%s has a sentence in English and Arabic", (code) => {
    expect((en.platform.ai.codes as Record<string, string>)[code]).toBeTruthy();
    expect((ar.platform.ai.codes as Record<string, string>)[code]).toMatch(/[؀-ۿ]/);
  });

  it("uses the design's sentences", () => {
    expect(en.platform.ai.codes.answer_not_verified).toContain(
      "could not be verified against the document",
    );
    expect(en.platform.ai.codes.scanned_needs_claude).toMatch(
      /this document is scanned and needs Claude/i,
    );
  });
});

describe("AI console: final review", () => {
  it.each([
    ["claude", "en"],
    ["fake", "en"],
    ["claude", "ar"],
    ["fake", "ar"],
  ] as const)(
    "in the %s mode a notice above the tabs says routing is not used (%s)",
    async (mode, locale) => {
      mockApi();
      vi.spyOn(platformApi, "getAi").mockResolvedValue(settings({ mode }));
      wrap(locale);
      const messages = locale === "en" ? en : ar;
      const notice = await screen.findByTestId("ai-mode-notice");
      expect(notice).toHaveTextContent(messages.platform.ai.modeNotice[mode]);
      const tabs = screen.getByRole("navigation", { name: messages.platform.ai.tabsLabel });
      expect(notice.compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    },
  );

  it("in the settings mode there is no mode notice", async () => {
    mockApi();
    wrap();
    await screen.findByText(P.statuses.ok);
    expect(screen.queryByTestId("ai-mode-notice")).toBeNull();
  });

  it("with the master switch on and no provider on, the switch card says so", async () => {
    mockApi([provider({ enabled: false }), openrouter()]);
    wrap();
    expect(await screen.findByTestId("no-provider-on")).toHaveTextContent(P.noProviderOn);
  });

  it("says nothing of it when a provider is on, or the master switch is off", async () => {
    mockApi();
    const { unmount } = wrap();
    await screen.findByRole("table", { name: P.providers.tableCaption });
    expect(screen.queryByTestId("no-provider-on")).toBeNull();
    unmount();

    mockApi([provider({ enabled: false })]);
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings({ enabled: false, status: "off" }));
    wrap("ar");
    await screen.findByRole("table", { name: ar.platform.ai.providers.tableCaption });
    expect(screen.queryByTestId("no-provider-on")).toBeNull();
  });

  it("the sentence goes once a provider is switched on in Providers", async () => {
    mockApi([provider({ enabled: false })]);
    vi.spyOn(platformApi, "updateProvider").mockResolvedValue(provider({ enabled: true }));
    const user = userEvent.setup();
    wrap();
    expect(await screen.findByTestId("no-provider-on")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: `${P.providers.edit} Claude` }));
    const form = screen.getByRole("form", { name: P.form.editTitle.replace("{name}", "Claude") });
    await user.click(within(form).getByLabelText(P.form.enabled));
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(screen.queryByTestId("no-provider-on")).toBeNull());
  });

  it("a new address on a provider with a saved key needs a new key and the confirmation", async () => {
    mockApi();
    const update = vi.spyOn(platformApi, "updateProvider").mockResolvedValue(openrouter());
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    const f = within(form);
    const address = f.getByLabelText(P.form.address);
    await user.clear(address);
    await user.type(address, "https://api.groq.com/openai/v1");
    await user.click(f.getByRole("button", { name: P.form.save }));
    expect(f.getByLabelText(P.form.key)).toHaveAttribute("aria-invalid", "true");
    expect(f.getByText(P.form.keyRequiredForNewAddress)).toBeInTheDocument();
    expect(f.getByText(P.form.confirmRequiredForNewAddress)).toBeInTheDocument();
    expect(f.getByLabelText(P.form.confirm)).toHaveAttribute("aria-invalid", "true");
    expect(update).not.toHaveBeenCalled();

    await user.type(f.getByLabelText(P.form.key), OTHER_KEY);
    await user.click(f.getByLabelText(P.form.confirm));
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
    expect(update).toHaveBeenCalledWith("p-or", {
      base_url: "https://api.groq.com/openai/v1",
      api_key: OTHER_KEY,
      confirmed: true,
    });
  });

  it("a new address with the key removed, on a provider already confirmed, confirms it again", async () => {
    mockApi([
      provider(),
      openrouter({ confirmed_by: "owner@manara.test", confirmed_at: "2026-11-20T10:00:00Z" }),
    ]);
    const update = vi.spyOn(platformApi, "updateProvider").mockResolvedValue(openrouter());
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    const f = within(form);
    const address = f.getByLabelText(P.form.address);
    await user.clear(address);
    await user.type(address, "http://localhost:11434/v1");
    expect(f.getByText(P.form.confirmAgain)).toBeInTheDocument();
    await user.click(f.getByRole("button", { name: P.form.removeKey }));
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith("p-or", {
        base_url: "http://localhost:11434/v1",
        api_key: REMOVE_KEY,
        confirmed: true,
      }),
    );
  });

  it("the key_required_for_new_address refusal is said beside the key field", async () => {
    mockApi([provider(), openrouter({ key_set: false, key_masked: null })]);
    vi.spyOn(platformApi, "updateProvider").mockRejectedValue(
      new ApiError(422, "refused", "key_required_for_new_address"),
    );
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    const f = within(form);
    const address = f.getByLabelText(P.form.address);
    await user.clear(address);
    await user.type(address, "http://localhost:11434/v1");
    await user.click(f.getByRole("button", { name: P.form.save }));
    expect(await f.findByText(P.codes.key_required_for_new_address)).toBeInTheDocument();
    expect(f.getByLabelText(P.form.key)).toHaveAttribute("aria-invalid", "true");
  });

  it("routing_not_active is said in words when switching a provider on", async () => {
    mockApi([
      provider(),
      openrouter({ confirmed_by: "owner@manara.test", confirmed_at: "2026-11-20T10:00:00Z" }),
    ]);
    vi.spyOn(platformApi, "updateProvider").mockRejectedValue(
      new ApiError(409, "refused", "routing_not_active"),
    );
    const user = userEvent.setup();
    wrap();
    await user.click(
      await screen.findByRole("button", { name: `${P.providers.edit} OpenRouter free` }),
    );
    const form = screen.getByRole("form", {
      name: P.form.editTitle.replace("{name}", "OpenRouter free"),
    });
    await user.click(within(form).getByLabelText(P.form.enabled));
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    expect(await within(form).findByText(P.codes.routing_not_active)).toBeInTheDocument();
  });

  it.each(["1,000", "12,500", "١,٠٠٠", "1,000,000"])(
    "a price typed as %s is refused as thousands grouping",
    async (typed) => {
      mockApi();
      const create = vi.spyOn(platformApi, "createProvider");
      const user = userEvent.setup();
      wrap();
      const form = await openAdd(user);
      await fillOpenAi(user, form);
      const priceIn = within(form).getByLabelText(P.form.priceIn);
      await user.clear(priceIn);
      await user.type(priceIn, typed);
      await user.click(within(form).getByRole("button", { name: P.form.save }));
      expect(priceIn).toHaveAttribute("aria-invalid", "true");
      expect(within(form).getByText(P.groupingInvalid)).toBeInTheDocument();
      expect(create).not.toHaveBeenCalled();
    },
  );

  it("a price with a decimal comma is still read (0,125 and 1,5)", async () => {
    mockApi();
    const create = vi.spyOn(platformApi, "createProvider").mockResolvedValue(openrouter());
    const user = userEvent.setup();
    wrap();
    const form = await openAdd(user);
    await fillOpenAi(user, form);
    const f = within(form);
    await user.clear(f.getByLabelText(P.form.priceIn));
    await user.type(f.getByLabelText(P.form.priceIn), "0,125");
    await user.clear(f.getByLabelText(P.form.priceOut));
    await user.type(f.getByLabelText(P.form.priceOut), "1,5");
    await user.click(f.getByRole("button", { name: P.form.save }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toMatchObject({ price_in_usd: "0.125", price_out_usd: "1.5" });
  });

  it("a cap typed as 1,000 is refused as thousands grouping, in Arabic too", async () => {
    mockApi();
    const put = vi.spyOn(platformApi, "putAi");
    const user = userEvent.setup();
    wrap("ar");
    const cap = await screen.findByLabelText(ar.platform.ai.cap);
    await user.clear(cap);
    await user.type(cap, "1,000");
    await user.click(screen.getByRole("button", { name: ar.platform.ai.save }));
    expect(cap).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(ar.platform.ai.groupingInvalid)).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
  });

  it("prices and scores are decimal strings: shown exactly, and an untouched price is not sent", async () => {
    mockApi([provider({ price_in_usd: "0.590000", price_out_usd: "15.500000" }), openrouter()]);
    const update = vi.spyOn(platformApi, "updateProvider").mockResolvedValue(provider());
    const user = userEvent.setup();
    wrap();
    const table = await screen.findByRole("table", { name: P.providers.tableCaption });
    expect(table).toHaveTextContent("$0.59");
    expect(table).toHaveTextContent("$15.50");
    expect(within(table).getByText("80%")).toBeInTheDocument(); // score "0.8000"
    expect(within(table).getAllByText(P.accuracy.notInUsage).length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: `${P.providers.edit} Claude` }));
    const form = screen.getByRole("form", { name: P.form.editTitle.replace("{name}", "Claude") });
    expect(within(form).getByLabelText(P.form.priceIn)).toHaveValue("0.59");
    await user.clear(within(form).getByLabelText(P.form.model));
    await user.type(within(form).getByLabelText(P.form.model), "claude-sonnet-5-5");
    await user.click(within(form).getByRole("button", { name: P.form.save }));
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith("p-claude", { model: "claude-sonnet-5-5" }),
    );
  });
});
