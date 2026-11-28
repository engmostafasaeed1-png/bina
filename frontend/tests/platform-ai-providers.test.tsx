import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import AiLayout from "@/app/[locale]/(portal)/platform/ai/layout";
import ProvidersPage from "@/app/[locale]/(portal)/platform/ai/page";
import { ApiError } from "@/lib/api";
import {
  platformApi,
  PROVIDER_PRESETS,
  REMOVE_KEY,
  type AiSettings,
  type Provider,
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
  price_in_usd: 5,
  price_out_usd: 25,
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
    price_in_usd: 0,
    price_out_usd: 0,
    context_tokens: 128000,
    confirmed_by: null,
    confirmed_at: null,
    enabled: false,
    in_use: false,
    results: [
      {
        job: "questions",
        passed: false,
        score: 0.8,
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

afterEach(() => {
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
            score: 0.8,
            ran_at: "2026-11-26T09:00:00Z",
            prompt_version: "qv-1",
            current: true,
          },
          {
            job: "reading",
            passed: true,
            score: 0.96,
            ran_at: "2026-11-26T09:00:00Z",
            prompt_version: "qv-1",
            current: true,
          },
          {
            job: "links",
            passed: true,
            score: 0.9,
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
      price_in_usd: 0.59,
      price_out_usd: 0,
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
    // The form now edits the saved provider; its key field is empty and never prefilled.
    const edit = await screen.findByRole("form", {
      name: P.form.editTitle.replace("{name}", "Groq fast"),
    });
    expect(within(edit).getByLabelText(P.form.key)).toHaveValue("");
    expect(within(edit).getByText(P.form.saved)).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(OTHER_KEY);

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

  it("switching off a provider in use asks, then sends force", async () => {
    mockApi([provider()]);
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
    await user.click(within(form).getByRole("button", { name: P.form.switchOffAnyway }));
    await waitFor(() =>
      expect(update).toHaveBeenLastCalledWith("p-claude", { enabled: false, force: true }),
    );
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
