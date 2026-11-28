import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import HomeGate from "@/app/[locale]/(portal)/HomeGate";
import PlatformAiPage from "@/app/[locale]/(portal)/platform/ai/page";
import PlatformCompaniesPage from "@/app/[locale]/(portal)/platform/companies/page";
import ImportCheckPage from "@/app/[locale]/(portal)/platform/import-check/page";
import { activeKeyForPath, buildNavItems } from "@/lib/nav";
import {
  COMMANDS,
  platformApi,
  wipeCommand,
  type AiSettings,
  type CompanyRow,
  type ImportCheck,
} from "@/lib/platform-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

const replace = vi.fn();
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/platform/ai",
  useRouter: () => ({ replace }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";
// The owner's account: the Platform tenant, no licence, no company role.
const OWNER = entitlements({ status: "none", is_platform_owner: true, is_admin: false });

function wrap(ui: React.ReactElement, locale: Locale = "en", ent = OWNER) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui, ent)}
    </NextIntlClientProvider>,
  );
}

const KEY = "sk-ant-api03-a-new-key-that-is-long-enough-9999";

const settings = (over: Partial<AiSettings> = {}): AiSettings => ({
  provider: "anthropic",
  model: "claude-opus-5-5",
  models: ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
  key_set: true,
  key_masked: "sk-ant-…WXYZ",
  enabled: true,
  monthly_cap_usd: 50,
  month_spend_usd: 12.5,
  status: "ok",
  ...over,
});

afterEach(() => {
  vi.restoreAllMocks();
  replace.mockClear();
});

const navT = (key: string) => (en.nav as unknown as Record<string, string>)[key] ?? key;
const navKeys = (ent: Parameters<typeof buildNavItems>[2]) =>
  buildNavItems(navT, undefined, ent).map((i) => i.key);

describe("platform console", () => {
  it("platform menu only for owner", async () => {
    const platform = ["platformAi", "platformCompanies", "platformImportCheck"];
    // The owner sees the console and nothing that would answer 403.
    expect(navKeys(OWNER)).toEqual(platform);
    const items = buildNavItems(navT, "platformAi", OWNER);
    expect(items.map((i) => [i.href, i.icon])).toEqual([
      ["/platform/ai", "settings"],
      ["/platform/companies", "settings"],
      ["/platform/import-check", "settings"],
    ]);
    // A company admin never sees it.
    for (const ent of [entitlements({ is_admin: true }), entitlements(), null]) {
      expect(navKeys(ent).filter((k) => platform.includes(k))).toEqual([]);
    }
    expect(activeKeyForPath("/platform/import-check")).toBe("platformImportCheck");

    // The owner's home is the AI settings page, not a Core landing.
    wrap(<HomeGate />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/platform/ai"));
    expect(screen.queryByRole("link", { name: en.nav.contracts })).toBeNull();
  });

  it("platform pages say they are for the owner and call nothing for anyone else", () => {
    const getAi = vi.spyOn(platformApi, "getAi");
    wrap(<PlatformAiPage />, "en", entitlements({ is_admin: true }));
    expect(screen.getByText(en.platform.ownerOnly)).toBeInTheDocument();
    expect(getAi).not.toHaveBeenCalled();
  });

  it("each console page has exactly one h1", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
    vi.spyOn(platformApi, "listCompanies").mockResolvedValue([
      {
        name: "Al Noor",
        tenant_id: "t-noor",
        users: 3,
        projects: 2,
        licence_ends_on: null,
        label: "",
      },
    ]);
    vi.spyOn(platformApi, "listProfiles").mockResolvedValue([]);
    for (const page of [
      <PlatformAiPage key="a" />,
      <PlatformCompaniesPage key="c" />,
      <ImportCheckPage key="i" />,
    ]) {
      const { unmount } = wrap(page);
      await screen.findAllByRole("heading", { level: 1 });
      await waitFor(() => expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1));
      unmount();
    }
  });

  it("the companies table carries a caption", async () => {
    vi.spyOn(platformApi, "listCompanies").mockResolvedValue([
      {
        name: "Al Noor",
        tenant_id: "t-noor",
        users: 3,
        projects: 2,
        licence_ends_on: null,
        label: "",
      },
    ]);
    wrap(<PlatformCompaniesPage />);
    const table = await screen.findByRole("table", { name: en.platform.companies.tableCaption });
    expect(table.querySelector("caption")).not.toBeNull();
  });

  it("key field never shows saved key", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
    const put = vi
      .spyOn(platformApi, "putAi")
      .mockResolvedValue(settings({ key_masked: "sk-ant-…9999" }));
    const user = userEvent.setup();
    wrap(<PlatformAiPage />);

    expect(await screen.findByText(/sk-ant-…WXYZ/)).toBeInTheDocument();
    expect(screen.getByText(en.platform.ai.statuses.ok)).toBeInTheDocument();
    expect(screen.getByText(en.platform.ai.demoNote)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.platform.ai.replaceKey }));
    const input = screen.getByLabelText(en.platform.ai.newKey);
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveValue("");

    await user.type(input, KEY);
    await user.click(screen.getByRole("button", { name: en.platform.ai.saveKey }));

    await waitFor(() => expect(put).toHaveBeenCalledWith({ api_key: KEY }));
    expect(await screen.findByText(/sk-ant-…9999/)).toBeInTheDocument();
    expect(screen.queryByLabelText(en.platform.ai.newKey)).toBeNull(); // the field is gone
    expect(document.body.innerHTML).not.toContain(KEY);
  });

  it("removes the key only after a second click", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
    const put = vi
      .spyOn(platformApi, "putAi")
      .mockResolvedValue(settings({ key_set: false, key_masked: null, status: "no_key" }));
    const user = userEvent.setup();
    wrap(<PlatformAiPage />);

    await user.click(await screen.findByRole("button", { name: en.platform.ai.removeKey }));
    expect(put).not.toHaveBeenCalled();
    expect(screen.getByText(en.platform.ai.removeConfirm)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.platform.ai.removeKeyConfirm }));

    await waitFor(() => expect(put).toHaveBeenCalledWith({ api_key: "-" }));
    expect(await screen.findByText(en.platform.ai.statuses.no_key)).toBeInTheDocument();
  });

  it("saves model, on/off and cap without touching the key", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
    const put = vi.spyOn(platformApi, "putAi").mockResolvedValue(settings({ monthly_cap_usd: 80 }));
    const user = userEvent.setup();
    wrap(<PlatformAiPage />);

    await user.selectOptions(
      await screen.findByLabelText(en.platform.ai.model),
      "claude-haiku-5-5",
    );
    const cap = screen.getByLabelText(en.platform.ai.cap);
    await user.clear(cap);
    await user.type(cap, "80");
    await user.click(screen.getByLabelText(en.platform.ai.enabled));
    await user.click(screen.getByRole("button", { name: en.platform.ai.save }));

    await waitFor(() =>
      expect(put).toHaveBeenCalledWith({
        model: "claude-haiku-5-5",
        enabled: false,
        monthly_cap_usd: "80",
      }),
    );
  });

  it("test connection shows result", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings());
    const test = vi
      .spyOn(platformApi, "testAi")
      .mockResolvedValueOnce({ ok: false, code: "authentication_error" })
      .mockResolvedValueOnce({ ok: true, code: null });
    const user = userEvent.setup();
    wrap(<PlatformAiPage />);

    const button = await screen.findByRole("button", { name: en.platform.ai.test });
    await user.click(button);
    expect(
      await screen.findByText(en.platform.ai.codes.authentication_error, { exact: false }),
    ).toBeInTheDocument();
    await user.click(button);
    expect(await screen.findByText(en.platform.ai.testOk)).toBeInTheDocument();
    expect(test).toHaveBeenCalledTimes(2);
  });

  it("the AI page reads in Arabic, demo note included", async () => {
    vi.spyOn(platformApi, "getAi").mockResolvedValue(settings({ status: "cap_reached" }));
    wrap(<PlatformAiPage />, "ar");
    expect(await screen.findByText(ar.platform.ai.statuses.cap_reached)).toBeInTheDocument();
    expect(screen.getByText(ar.platform.ai.demoNote)).toBeInTheDocument();
  });

  it("companies list shows cli commands", async () => {
    const rows: CompanyRow[] = [
      {
        name: "Platform",
        tenant_id: "t-platform",
        users: 1,
        projects: 0,
        licence_ends_on: null,
        label: "platform",
      },
      {
        name: "Al Noor's Contracting",
        tenant_id: "t-noor",
        users: 3,
        projects: 2,
        licence_ends_on: "2027-11-26",
        label: "",
      },
      {
        name: "Demo Company",
        tenant_id: "t-demo",
        users: null,
        projects: 2,
        licence_ends_on: "2027-11-26",
        label: "demo",
      },
    ];
    vi.spyOn(platformApi, "listCompanies").mockResolvedValue(rows);
    wrap(<PlatformCompaniesPage />);

    const table = await screen.findByRole("table");
    const noor = within(table).getByText("Al Noor's Contracting").closest("tr")!;
    expect(noor).toHaveTextContent("t-noor");
    expect(noor).toHaveTextContent("3");
    expect(within(table).getByText(en.platform.companies.labels.demo)).toBeInTheDocument();

    expect(screen.getByText(COMMANDS.create)).toBeInTheDocument();
    expect(screen.getByText(COMMANDS.addUser)).toBeInTheDocument();
    expect(screen.getByText(COMMANDS.wipe)).toBeInTheDocument();
    // A wipe ready to copy for a customer company, never for the Platform or demo company.
    const wipe = wipeCommand("Al Noor's Contracting");
    expect(wipe).toBe(
      ".\\manara.ps1 company wipe --name 'Al Noor''s Contracting' --confirm 'Al Noor''s Contracting'",
    );
    expect(within(noor).getByText(wipe)).toBeInTheDocument();
    expect(screen.queryByText(wipeCommand("Platform"))).toBeNull();
    expect(screen.queryByText(wipeCommand("Demo Company"))).toBeNull();
    expect(screen.queryByRole("button", { name: /create|delete/i })).toBeNull(); // read-only
  });

  it("import check renders mapping and skips", async () => {
    vi.spyOn(platformApi, "listProfiles").mockResolvedValue([
      {
        key: "sap_cji3_actuals",
        system: "sap",
        record: "cost_actual",
        status: "draft",
        source_report: "SAP CJI3",
      },
    ]);
    const result: ImportCheck = {
      header_row: 4,
      mapping: { document_number: "Document Number", posting_date: "Posting Date", vendor: null },
      required: ["document_number", "posting_date"],
      missing_required: [],
      skips: [
        { row: 5, reason: "bad_amount", detail: null },
        { row: 6, reason: "bad_date", detail: null },
      ],
      refused: null,
      warnings: [],
      rows_read: 60,
      rows_skipped: 50,
      passed: false,
    };
    const check = vi.spyOn(platformApi, "checkImport").mockResolvedValue(result);
    const user = userEvent.setup();
    wrap(<ImportCheckPage />);

    await user.selectOptions(
      await screen.findByLabelText(en.platform.importCheck.profile),
      "sap_cji3_actuals",
    );
    const file = new File(["a,b\n1,2\n"], "cji3.csv", { type: "text/csv" });
    await user.upload(screen.getByLabelText(en.platform.importCheck.file), file);
    await user.click(screen.getByRole("button", { name: en.platform.importCheck.run }));

    await waitFor(() => expect(check).toHaveBeenCalledWith("sap_cji3_actuals", file, ""));
    const mapping = await screen.findByRole("table", { name: en.platform.importCheck.mapping });
    const docRow = within(mapping).getByText("Document Number").closest("tr")!;
    expect(docRow).toHaveTextContent(en.pmo.fields.document_number);
    expect(docRow).toHaveTextContent(en.platform.importCheck.required);
    expect(within(mapping).getByText(en.platform.importCheck.noColumn)).toBeInTheDocument();

    const skips = screen.getByRole("table", { name: en.platform.importCheck.skips });
    expect(within(skips).getAllByRole("row")).toHaveLength(3); // header + 2
    expect(skips).toHaveTextContent(en.pmo.codes.bad_amount);
    expect(screen.getByText(/60/)).toHaveTextContent("50");
  });

  it("new platform strings exist in both languages and carry no verdict words", () => {
    const flat = (obj: unknown, prefix = ""): Record<string, string> =>
      Object.entries(obj as Record<string, unknown>).reduce<Record<string, string>>(
        (acc, [k, v]) =>
          typeof v === "string"
            ? { ...acc, [prefix + k]: v }
            : { ...acc, ...flat(v, `${prefix}${k}.`) },
        {},
      );
    const enKeys = flat(en.platform);
    const arKeys = flat(ar.platform);
    expect(Object.keys(arKeys).sort()).toEqual(Object.keys(enKeys).sort());
    for (const [lang, strings] of [
      ["en", enKeys],
      ["ar", arKeys],
    ] as const) {
      for (const [key, text] of Object.entries(strings)) {
        expect(text, `${lang} ${key}`).not.toMatch(/time-barred|invalid|سقط|باطل/i);
        // The product is Manara; identifiers such as BINA_SECRETS_KEY keep their name.
        expect(text, `${lang} ${key}`).not.toMatch(/Bina|بناء|Murshed|مرشد/);
      }
    }
    for (const key of ["platformAi", "platformCompanies", "platformImportCheck"] as const) {
      expect(ar.nav[key]).toBeTruthy();
      expect(en.nav[key]).toBeTruthy();
    }
  });
});
