import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense, useContext } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import PmoImportPage from "@/app/[locale]/(portal)/projects/[id]/imports/[importId]/page";
import PmoImportsPage from "@/app/[locale]/(portal)/projects/[id]/imports/page";
import PmoProjectLayout from "@/app/[locale]/(portal)/projects/[id]/layout";
import PmoSettingsPage from "@/app/[locale]/(portal)/projects/[id]/settings/page";
import { ImportReport } from "@/components/pmo/ImportReport";
import { MappingEditor } from "@/components/pmo/MappingEditor";
import { Money } from "@/components/pmo/Money";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { DualDate } from "@/components/pmo/DualDate";
import { ago, systemSync } from "@/components/pmo/SyncStatus";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import type { Entitlements } from "@/lib/entitlements";
import { escrowApi } from "@/lib/escrow-api";
import { noticesApi } from "@/lib/notices-api";
import {
  pmoApi,
  POLL_LIMIT_MS,
  type ImportReport as Report,
  type ImportView,
  type MappingProposal,
  type PmoProjectView,
  type PmoSettings,
  type ProfileView,
  PMO_SOURCE_KINDS,
  SOURCE_KINDS,
} from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/imports",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";

function wrap(ui: React.ReactElement, locale: Locale = "en", ent?: Entitlements) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui, ent)}
    </NextIntlClientProvider>,
  );
}

/** An unsigned JWT carrying Keycloak realm roles; the UI only reads the payload. */
function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}

const signedInAs = (...roles: string[]) =>
  vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles(...roles));

/** Waits until the role lookup has settled, so an absent control is absent because of it. */
async function rolesSettled() {
  await waitFor(() => expect(getAccessToken).toHaveBeenCalled());
  await vi.mocked(getAccessToken).mock.results[0]?.value;
  await act(async () => new Promise((r) => setTimeout(r, 0)));
}

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const project = (over: Partial<PmoProjectView> = {}): PmoProjectView => ({
  id: "p1",
  name: "Riyadh Metro Package 3",
  code: "RM3",
  contract_role: "contractor",
  created_at: "2026-11-01T08:00:00Z",
  ...over,
});

const settings = (over: Partial<PmoSettings> = {}): PmoSettings => ({
  currency: "SAR",
  own_organisation: "Acme Contracting",
  erp_system: "sap_s4hana",
  erp_project_ref: "P-100",
  p6_project_code: null,
  ...over,
});

const ESCROW_PROFILES: ProfileView[] = [
  {
    key: "escrow_units",
    system: "escrow",
    record: "offplan_unit",
    status: "draft",
    source_report: "Off-plan unit list (CSV or XLSX)",
    line_identity_mode: null,
    fields: [
      { name: "unit_ref", required: true, type: "text" },
      { name: "price", required: true, type: "amount" },
      { name: "status", required: false, type: "enum" },
    ],
  },
  {
    key: "escrow_payments",
    system: "escrow",
    record: "offplan_payment",
    status: "draft",
    source_report: "Off-plan payments (CSV or XLSX)",
    line_identity_mode: null,
    fields: [{ name: "unit_ref", required: true, type: "text" }],
  },
];

const PROFILES: ProfileView[] = [
  {
    key: "sap_cji3_actuals",
    system: "sap_s4hana",
    record: "actual_cost",
    status: "draft",
    source_report: "CJI3 Display Actual Cost Line Items (ALV, export to XLSX)",
    line_identity_mode: "key",
    fields: [
      { name: "cost_element", required: true, type: "text" },
      { name: "posting_date", required: true, type: "date" },
      { name: "amount_project", required: false, type: "amount" },
    ],
  },
  {
    key: "sap_budget",
    system: "sap_s4hana",
    record: "budget",
    status: "verified",
    source_report: "Project budget per WBS element",
    line_identity_mode: "snapshot",
    fields: [{ name: "cost_element", required: true, type: "text" }],
  },
  {
    key: "fusion_actuals",
    system: "oracle_fusion",
    record: "actual_cost",
    status: "draft",
    source_report: "Oracle Fusion Project Costing: expenditure items",
    line_identity_mode: "key",
    fields: [],
  },
  // Line records read by period, whatever the record: the period follows the mode.
  {
    key: "sap_receipts_by_period",
    system: "sap_s4hana",
    record: "receipt",
    status: "verified",
    source_report: "Goods receipts per period",
    line_identity_mode: "period",
    fields: [{ name: "cost_element", required: true, type: "text" }],
  },
  {
    key: "sap_invoices_any_way",
    system: "sap_s4hana",
    record: "supplier_invoice",
    status: "verified",
    source_report: "Supplier invoices, with or without ids",
    line_identity_mode: "key_or_period",
    fields: [{ name: "cost_element", required: true, type: "text" }],
  },
];

const report = (over: Partial<Report> = {}): Report => ({
  counts: { imported: 120, updated: 3, unchanged: 7, skipped: 4, unmapped: 2 },
  skipped_by_reason: { bad_date: 3, cell_too_long: 1 },
  skipped_rows: [
    { row: 14, code: "bad_date", detail: null },
    { row: 15, code: "bad_date", detail: null },
    { row: 31, code: "bad_date", detail: null },
    { row: 40, code: "cell_too_long", detail: null },
  ],
  unmapped: [{ field: "mail_type", value: "Memo", count: 2 }],
  warnings: ["decoded_cp1256", "period_ignored"],
  flags: { currency_mismatch: 5 },
  extra: { attachments_linked: 9 },
  ...over,
});

const importView = (over: Partial<ImportView> = {}): ImportView => ({
  id: "imp-1",
  project_id: "p1",
  source_kind: "erp",
  profile_key: "sap_cji3_actuals",
  status: "queued",
  error_code: null,
  counts: null,
  created_by: "u1",
  created_at: "2026-11-20T10:00:00Z",
  finished_at: null,
  filenames: ["cji3.xlsx"],
  options: {},
  report: null,
  mapping_proposal: null,
  result_ref: null,
  files: [],
  ...over,
});

const proposal = (over: Partial<MappingProposal> = {}): MappingProposal => ({
  profile_key: "sap_cji3_actuals",
  headers: ["WBS Element", "Posting Date", "Val/COArea Crcy"],
  mapping: { cost_element: null, posting_date: "Posting Date", amount_project: null },
  missing_required: ["cost_element"],
  sample_rows: [
    { "WBS Element": "P-100.01", "Posting Date": "01.10.2026", "Val/COArea Crcy": "1.234,56-" },
  ],
  ...over,
});

function mockImportsScreen(s: PmoSettings = settings()) {
  vi.spyOn(pmoApi, "listImports").mockResolvedValue([]);
  vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
    last: null,
    failed: 0,
    links_proposed: 0,
  });
  vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(s);
  vi.spyOn(pmoApi, "listProfiles").mockResolvedValue(PROFILES);
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
}

function renderImports(locale: Locale = "en", ent?: Entitlements) {
  return wrap(
    <Suspense fallback={null}>
      <PmoImportsPage params={params({ id: "p1" })} />
    </Suspense>,
    locale,
    ent,
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("page furniture", () => {
  const tables = () => screen.queryAllByRole("table");
  const everyTableHasACaption = () => {
    for (const table of tables()) expect(table.querySelector("caption")?.textContent).toBeTruthy();
  };

  it("Imports: one h1, Imports | Links as a nav of links, the history table has a caption", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(pmoApi, "listImports").mockResolvedValue([
      importView({ status: "done", counts: report().counts }),
    ]);
    renderImports();
    await screen.findAllByTestId("import-row");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const nav = screen.getByRole("navigation", { name: en.pmo.importsTabs.label });
    const links = within(nav).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual([en.pmo.tabs.imports, en.pmo.tabs.links]);
    expect(links.map((l) => l.getAttribute("aria-current"))).toEqual(["page", null]);
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/projects/p1/imports?tab=imports",
      "/projects/p1/imports?tab=links",
    ]);
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.getByRole("table", { name: en.pmo.history.tableCaption })).toBeInTheDocument();
    everyTableHasACaption();
  });

  it("Links tab: the Links link is current and the link table has a caption", async () => {
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listLinks").mockResolvedValue({
      items: [
        {
          id: "l1",
          kind: "activity_cost",
          status: "proposed",
          basis: "code_match",
          confidence: "high",
          reason: "same code",
          left: { type: "activity", id: "a1", label: "A1010" },
          right: { type: "cost_element", id: "c1", label: "C-100" },
        },
      ] as never,
      total: 1,
      proposing: false,
      ai_unavailable: false,
      ai_error: null,
      ai_warning: null,
      ai_pairs_not_sent: null,
    });
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams("tab=links") as never}>
        <Suspense fallback={null}>
          <PmoImportsPage params={params({ id: "p1" })} />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
    await screen.findAllByTestId("link-row");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("link", { name: en.pmo.tabs.links })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("table", { name: en.pmo.links.tableCaption })).toBeInTheDocument();
    everyTableHasACaption();
  });

  it("Import: one h1; the report's unmapped table and the mapping tables have captions", async () => {
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue(PROFILES);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({ status: "needs_mapping", report: report(), mapping_proposal: proposal() }),
    );
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
    );
    await screen.findByTestId("mapping-editor");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(tables()).toHaveLength(3);
    everyTableHasACaption();
    expect(screen.getByRole("table", { name: en.pmo.report.unmappedCaption })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: en.pmo.mapping.tableCaption })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: en.pmo.mapping.samples })).toBeInTheDocument();
  });

  it("Settings: one h1", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(settings());
    wrap(
      <Suspense fallback={null}>
        <PmoSettingsPage params={params({ id: "p1" })} />
      </Suspense>,
    );
    await screen.findByRole("radio", { name: "Contractor" });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});

describe("PMO settings and contract role", () => {
  it("contract role shown and saved en and ar", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(settings());
    const save = vi
      .spyOn(pmoApi, "setContractRole")
      .mockResolvedValue(project({ contract_role: "employer" }));
    const user = userEvent.setup();
    const { unmount } = wrap(
      <Suspense fallback={null}>
        <PmoSettingsPage params={params({ id: "p1" })} />
      </Suspense>,
    );
    expect(await screen.findByText("Our role on this contract")).toBeInTheDocument();
    expect(await screen.findByRole("radio", { name: "Contractor" })).toBeChecked();
    await user.click(screen.getByRole("radio", { name: "Developer (employer)" }));
    await user.click(screen.getByRole("button", { name: en.pmo.settings.role.save }));
    expect(save).toHaveBeenCalledWith("p1", "employer");
    expect(await screen.findByText(en.pmo.settings.role.saved)).toBeInTheDocument();
    unmount();

    wrap(
      <Suspense fallback={null}>
        <PmoSettingsPage params={params({ id: "p1" })} />
      </Suspense>,
      "ar",
    );
    expect(await screen.findByText("دورنا في هذا العقد")).toBeInTheDocument();
    expect(await screen.findByRole("radio", { name: "المقاول" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "المطور (صاحب العمل)" })).toBeInTheDocument();
    expect(
      screen.getByRole("radio", { name: "استشاري إدارة المشروع أو المهندس عن المطوّر" }),
    ).toBeInTheDocument();
  });

  /** Prints the contract role of the project in the layout's shared context. */
  function RoleProbe() {
    const role = useContext(PmoProjectContext)?.project?.contract_role;
    return <output data-testid="shared-role">{role ?? ""}</output>;
  }

  async function saveAgentRole(save: () => Promise<PmoProjectView>) {
    signedInAs("contracts_manager");
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(settings());
    vi.spyOn(pmoApi, "setContractRole").mockImplementation(save);
    const user = userEvent.setup();
    const p = params({ id: "p1" });
    wrap(
      <Suspense fallback={null}>
        <PmoProjectLayout params={p}>
          <RoleProbe />
          <PmoSettingsPage params={p} />
        </PmoProjectLayout>
      </Suspense>,
      "ar",
    );
    expect(await screen.findByRole("radio", { name: "المقاول" })).toBeChecked();
    expect(screen.getByTestId("shared-role")).toHaveTextContent("contractor");
    // the page's title is the tool's name, with the project's name under it
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(ar.nav.tools.settings);
    await user.click(
      screen.getByRole("radio", { name: "استشاري إدارة المشروع أو المهندس عن المطوّر" }),
    );
    await user.click(screen.getByRole("button", { name: ar.pmo.settings.role.save }));
    await waitFor(() =>
      expect(pmoApi.setContractRole).toHaveBeenCalledWith("p1", "employer_agent"),
    );
  }

  it("a saved role updates the project the layout shares", async () => {
    await saveAgentRole(async () => project({ contract_role: "employer_agent" }));
    await waitFor(() =>
      expect(screen.getByTestId("shared-role")).toHaveTextContent("employer_agent"),
    );
    expect(pmoApi.listProjects).toHaveBeenCalledTimes(1); // the page uses the layout's project
  });

  it("a failed save leaves the shared project as it was", async () => {
    await saveAgentRole(async () => {
      throw new ApiError(403, "forbidden");
    });
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByTestId("shared-role")).toHaveTextContent("contractor");
  });

  it("a project user sees the settings and role read-only", async () => {
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project({ contract_role: "employer" })]);
    vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(settings());
    wrap(
      <Suspense fallback={null}>
        <PmoSettingsPage params={params({ id: "p1" })} />
      </Suspense>,
    );
    expect(await screen.findByTestId("contract-role")).toHaveTextContent("Developer (employer)");
    await rolesSettled();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.pmo.settings.save })).not.toBeInTheDocument();
    expect(screen.getByLabelText(en.pmo.settings.currency, { exact: false })).toBeDisabled();
    expect(screen.getByText(en.pmo.settings.readOnly)).toBeInTheDocument();
  });

  it("settings save sends blank as cleared and says a refused currency in words", async () => {
    signedInAs("admin");
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    vi.spyOn(pmoApi, "getPmoSettings").mockResolvedValue(settings({ erp_project_ref: null }));
    const put = vi
      .spyOn(pmoApi, "putPmoSettings")
      .mockRejectedValue(new ApiError(422, "The currency must be...", "invalid_currency"));
    const user = userEvent.setup();
    wrap(
      <Suspense fallback={null}>
        <PmoSettingsPage params={params({ id: "p1" })} />
      </Suspense>,
      "ar",
    );
    const currency = await screen.findByLabelText(ar.pmo.settings.currency, { exact: false });
    await waitFor(() => expect(currency).toBeEnabled()); // the role lookup has settled
    await user.clear(currency);
    await user.type(currency, "sa");
    await user.click(screen.getByRole("button", { name: ar.pmo.settings.save }));
    expect(put).toHaveBeenCalledWith("p1", {
      currency: "SA",
      own_organisation: "Acme Contracting",
      erp_system: "sap_s4hana",
      erp_project_ref: null,
    });
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.pmo.codes.invalid_currency);
  });
});

describe("imports screen", () => {
  it("upload sends source kind and options", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const send = vi.spyOn(pmoApi, "uploadImport").mockResolvedValue({ import_id: "imp-9" });
    const user = userEvent.setup();
    renderImports();
    const source = await screen.findByLabelText(en.pmo.upload.source);
    await user.selectOptions(source, "p6_xer");
    const file = new File(["ERMHDR"], "update-07.xer");
    await user.upload(screen.getByLabelText(en.pmo.upload.p6File), file);
    await user.click(screen.getByLabelText(en.pmo.upload.baseline));
    await user.type(screen.getByLabelText(en.pmo.upload.dataDate), "2026-10-31");
    await user.type(screen.getByLabelText(en.pmo.upload.p6ProjectCode), "RM3-P6");
    await user.click(screen.getByRole("button", { name: en.pmo.upload.submit }));
    expect(send).toHaveBeenCalledWith("p1", "p6_xer", file, null, {
      is_baseline: true,
      data_date: "2026-10-31",
      p6_project_code: "RM3-P6",
    });
    expect(await screen.findByRole("link", { name: en.pmo.upload.openImport })).toHaveAttribute(
      "href",
      "/projects/p1/imports/imp-9",
    );
  });

  it("unifier upload needs the business process type and sends the category", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const send = vi.spyOn(pmoApi, "uploadImport").mockResolvedValue({ import_id: "imp-9" });
    const user = userEvent.setup();
    renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "unifier");
    const file = new File(["a,b"], "co.csv");
    await user.upload(screen.getByLabelText(en.pmo.upload.unifierFile), file);
    const submit = screen.getByRole("button", { name: en.pmo.upload.submit });
    expect(submit).toBeDisabled();
    await user.type(screen.getByLabelText(en.pmo.upload.bpType, { exact: false }), "Change Order");
    await user.selectOptions(screen.getByLabelText(en.pmo.upload.bpCategory), "change_order");
    await user.click(submit);
    expect(send).toHaveBeenCalledWith("p1", "unifier", file, null, {
      bp_type: "Change Order",
      bp_category: "change_order",
    });
  });

  it("a table upload can say whether dates are day first or month first", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const send = vi.spyOn(pmoApi, "uploadImport").mockResolvedValue({ import_id: "imp-9" });
    const user = userEvent.setup();
    renderImports();
    const source = await screen.findByLabelText(en.pmo.upload.source);
    expect(screen.queryByLabelText(en.pmo.upload.dateOrder)).not.toBeInTheDocument(); // P6
    await user.selectOptions(source, "aconex");
    const order = screen.getByLabelText(en.pmo.upload.dateOrder);
    expect(order).toHaveValue("");
    expect(screen.getByRole("option", { name: en.pmo.upload.dateOrderUsual })).toBeInTheDocument();
    await user.selectOptions(order, "dmy");
    const file = new File(["a,b"], "register.csv");
    await user.upload(screen.getByLabelText(en.pmo.upload.register), file);
    await user.click(screen.getByRole("button", { name: en.pmo.upload.submit }));
    expect(send).toHaveBeenCalledWith("p1", "aconex", file, null, { date_order: "dmy" });
  });

  it("uploadImport posts the form with the source kind, files and only the given options", async () => {
    const fetchMock = vi.fn(
      async () => new Response(JSON.stringify({ import_id: "i" }), { status: 202 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    try {
      const register = new File(["x"], "register.xlsx");
      const zip = new File(["z"], "pdfs.zip");
      await pmoApi.uploadImport("p1", "aconex", register, zip, {
        is_baseline: false,
        data_date: "",
        bp_type: undefined,
        as_of_date: "2026-11-01",
      });
      const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
      expect(url).toBe("/api/projects/p1/pmo/imports");
      expect(init.method).toBe("POST");
      const form = init.body as FormData;
      expect(form.get("source_kind")).toBe("aconex");
      expect((form.get("file") as File).name).toBe("register.xlsx");
      expect((form.get("attachments") as File).name).toBe("pdfs.zip");
      expect(form.get("as_of_date")).toBe("2026-11-01");
      expect(form.has("is_baseline")).toBe(false);
      expect(form.has("data_date")).toBe(false);
      expect(form.has("bp_type")).toBe(false);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("draft profile shows verify badge en and ar", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const user = userEvent.setup();
    const { unmount } = renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "erp");
    const profile = await screen.findByLabelText(en.pmo.upload.profile);
    // Only the profiles of the project's ERP system (SAP S/4HANA) are offered.
    expect(within(profile).queryByText(/Oracle Fusion/)).not.toBeInTheDocument();
    await user.selectOptions(profile, "sap_cji3_actuals");
    expect(screen.getByTestId("profile-draft")).toHaveTextContent(
      "Draft — verify with a real file",
    );
    await user.selectOptions(profile, "sap_budget");
    expect(screen.queryByTestId("profile-draft")).not.toBeInTheDocument();
    expect(screen.getByLabelText(en.pmo.upload.asOfDate)).toBeInTheDocument();
    unmount();

    renderImports("ar");
    await user.selectOptions(await screen.findByLabelText(ar.pmo.upload.source), "erp");
    await user.selectOptions(
      await screen.findByLabelText(ar.pmo.upload.profile),
      "sap_cji3_actuals",
    );
    expect(screen.getByTestId("profile-draft")).toHaveTextContent("مسودة — تحقق بملف حقيقي");
  });

  it("period fields follow the line identity mode, not the record", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const send = vi.spyOn(pmoApi, "uploadImport").mockResolvedValue({ import_id: "imp-9" });
    const user = userEvent.setup();
    renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "erp");
    const profile = await screen.findByLabelText(en.pmo.upload.profile);

    // mode "key": no period, no as-of date
    await user.selectOptions(profile, "sap_cji3_actuals");
    expect(screen.queryByLabelText(en.pmo.upload.periodStart)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(en.pmo.upload.asOfDate)).not.toBeInTheDocument();

    // mode "key_or_period" on a supplier-invoice record: the period is offered, not required
    await user.selectOptions(profile, "sap_invoices_any_way");
    expect(screen.getByLabelText(en.pmo.upload.periodStart)).toBeInTheDocument();
    expect(screen.getByText(en.pmo.upload.periodOptional)).toBeInTheDocument();
    await user.upload(screen.getByLabelText(en.pmo.upload.erpFile), new File(["a"], "inv.csv"));
    expect(screen.getByRole("button", { name: en.pmo.upload.submit })).toBeEnabled();

    // mode "period" on a receipt record: the period is required before upload
    await user.selectOptions(profile, "sap_receipts_by_period");
    expect(screen.queryByText(en.pmo.upload.periodOptional)).not.toBeInTheDocument();
    const file = new File(["a"], "gr.csv");
    await user.upload(screen.getByLabelText(en.pmo.upload.erpFile), file);
    const submit = screen.getByRole("button", { name: en.pmo.upload.submit });
    expect(submit).toBeDisabled();
    await user.type(screen.getByLabelText(en.pmo.upload.periodStart), "2026-10-01");
    await user.type(screen.getByLabelText(en.pmo.upload.periodEnd), "2026-10-31");
    await user.click(submit);
    expect(send).toHaveBeenCalledWith("p1", "erp", file, null, {
      profile_key: "sap_receipts_by_period",
      record_kind: undefined,
      as_of_date: undefined,
      period_start: "2026-10-01",
      period_end: "2026-10-31",
    });
  });

  it("the ERP check names the system, not its code, en and ar", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    const user = userEvent.setup();
    const { unmount } = renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "erp");
    expect(
      await screen.findByText(`ERP system: ${en.pmo.erpSystems.sap_s4hana}`),
    ).toBeInTheDocument();
    expect(screen.queryByText(/sap_s4hana/)).not.toBeInTheDocument();
    unmount();

    renderImports("ar");
    await user.selectOptions(await screen.findByLabelText(ar.pmo.upload.source), "erp");
    expect(await screen.findByText(new RegExp(ar.pmo.erpSystems.sap_s4hana))).toBeInTheDocument();
    expect(screen.queryByText(/sap_s4hana/)).not.toBeInTheDocument();
  });

  it("erp upload blocked until settings complete", async () => {
    signedInAs("project_user");
    mockImportsScreen(settings({ currency: null }));
    const user = userEvent.setup();
    renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "erp");
    const link = await screen.findByRole("link", { name: "Set project currency and ERP first" });
    expect(link).toHaveAttribute("href", "/projects/p1/settings");
    expect(screen.queryByLabelText(en.pmo.upload.profile)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.pmo.upload.submit })).not.toBeInTheDocument();
  });

  it("already_imported links to earlier import", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    vi.spyOn(pmoApi, "uploadImport").mockRejectedValue(
      new ApiError(409, "This file was already imported.", "already_imported", "imp-0"),
    );
    const user = userEvent.setup();
    renderImports("ar");
    await user.selectOptions(await screen.findByLabelText(ar.pmo.upload.source), "p6_xml");
    await user.upload(screen.getByLabelText(ar.pmo.upload.p6File), new File(["<x/>"], "u.xml"));
    await user.click(screen.getByRole("button", { name: ar.pmo.upload.submit }));
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.pmo.codes.already_imported);
    expect(screen.getByRole("link", { name: ar.pmo.upload.openEarlier })).toHaveAttribute(
      "href",
      "/projects/p1/imports/imp-0",
    );
  });

  it("reads the earlier import's id from a 409 body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              detail: "This file was already imported into this project.",
              code: "already_imported",
              existing_import_id: "imp-0",
            }),
            { status: 409 },
          ),
      ),
    );
    try {
      const err = await pmoApi
        .uploadImport("p1", "p6_xer", new File(["x"], "a.xer"), null, {})
        .catch((e) => e);
      expect(err).toBeInstanceOf(ApiError);
      expect((err as ApiError).code).toBe("already_imported");
      expect((err as ApiError).existingId).toBe("imp-0");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("history shows source, file, status in words, counts and who imported", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([
      { user_id: "u1", name: "Sara Al-Harbi", email: "s@example.com", roles: [] },
    ]);
    vi.spyOn(pmoApi, "listImports").mockResolvedValue([
      importView({
        status: "done",
        counts: report().counts,
      }),
      importView({
        id: "imp-2",
        source_kind: "aconex",
        status: "failed",
        error_code: "module_not_licensed",
      }),
    ]);
    renderImports();
    const rows = await screen.findAllByTestId("import-row");
    expect(rows[0]).toHaveTextContent("ERP cost");
    expect(rows[0]).toHaveTextContent("cji3.xlsx");
    expect(rows[0]).toHaveTextContent("Done");
    expect(rows[0]).toHaveTextContent(
      "120 imported, 3 updated, 7 unchanged, 4 skipped, 2 unmapped",
    );
    expect(rows[0]).toHaveTextContent("20 Nov 2026");
    await waitFor(() => expect(rows[0]).toHaveTextContent("Sara Al-Harbi"));
    expect(rows[1]).toHaveTextContent("Failed");
    // A licence code from the worker is said with the licence sentence (ruling F17).
    expect(rows[1]).toHaveTextContent(en.documents.errors.codes.module_not_licensed);
    expect(within(rows[1]).getByRole("link", { name: en.pmo.history.open })).toHaveAttribute(
      "href",
      "/projects/p1/imports/imp-2",
    );
  });

  it.each([
    ["viewer", ["viewer"], entitlements()],
    [
      "unseated project user (per-module seats)",
      ["project_user"],
      entitlements(
        { seat_mode: "per_module" },
        {
          pmo: { seated: false, needs_seat: true },
          offplan_escrow: { seated: false, needs_seat: true },
        },
      ),
    ],
    [
      "project user on a read-only licence",
      ["project_user"],
      entitlements({ read_only: true, status: "read_only" }),
    ],
  ])("viewer sees no upload (%s)", async (_name, roles, ent) => {
    signedInAs(...roles);
    mockImportsScreen();
    renderImports("en", ent);
    await screen.findByText(en.pmo.history.empty);
    await rolesSettled();
    expect(screen.queryByText(en.pmo.upload.title)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.pmo.upload.submit })).not.toBeInTheDocument();
  });

  it("a seated project user sees the upload panel", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    renderImports();
    expect(await screen.findByText(en.pmo.upload.title)).toBeInTheDocument();
  });
});

describe("imports summary and filters", () => {
  const at = (query: string) =>
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        <Suspense fallback={null}>
          <PmoImportsPage params={params({ id: "p1" })} />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
  const card = (name: string) => screen.getByRole("button", { name: new RegExp(name) });

  afterEach(() => window.history.replaceState(null, "", "/"));

  it("shows the cards; Links to review opens the links tab on proposed", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last: importView({ status: "done" }),
      failed: 2,
      links_proposed: 3,
    });
    renderImports();
    const strip = await screen.findByRole("region", { name: en.pmo.history.summaryLabel });
    await within(strip).findByText("2");
    expect(within(strip).getByText(en.pmo.statuses.done)).toBeInTheDocument();
    const link = within(strip).getByRole("link", {
      name: new RegExp(en.summary.imports.linksToReview),
    });
    expect(link).toHaveAttribute("href", "/projects/p1/imports?tab=links&status=proposed");
    expect(link).toHaveTextContent("3");
  });

  it("an empty project shows None yet and zeros", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    renderImports();
    const strip = await screen.findByRole("region", { name: en.pmo.history.summaryLabel });
    await within(strip).findByText(en.summary.imports.none);
    expect(within(strip).getAllByText("0")).toHaveLength(2);
  });

  it("a link with ?status=failed opens filtered, the card pressed, rows equal to the card", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    const failed = [
      importView({ id: "i1", status: "failed" }),
      importView({ id: "i2", status: "failed" }),
    ];
    const list = vi.spyOn(pmoApi, "listImports").mockResolvedValue(failed);
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last: failed[0],
      failed: 2,
      links_proposed: 0,
    });
    window.history.replaceState(null, "", "/projects/p1/imports?status=failed");
    at("status=failed");
    await waitFor(() => expect(screen.getAllByTestId("import-row")).toHaveLength(2));
    expect(list).toHaveBeenCalledWith("p1", { status: "failed" });
    const failedCard = await waitFor(() => card(en.summary.imports.failed));
    expect(failedCard).toHaveAttribute("aria-pressed", "true");
    expect(failedCard).toHaveTextContent("2");
  });

  it("clicking the Failed card filters the list and clicking it again clears it", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last: null,
      failed: 1,
      links_proposed: 0,
    });
    const list = vi.spyOn(pmoApi, "listImports").mockResolvedValue([]);
    window.history.replaceState(null, "", "/projects/p1/imports");
    const user = userEvent.setup();
    at("");
    await user.click(await waitFor(() => card(en.summary.imports.failed)));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { status: "failed" }));
    expect(window.location.search).toBe("?status=failed");
    await user.click(card(en.summary.imports.failed));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}));
  });

  it("an empty filtered list says nothing matches, an empty project says there are no imports", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(pmoApi, "listImports").mockResolvedValue([]);
    window.history.replaceState(null, "", "/projects/p1/imports?status=failed");
    at("status=failed");
    await screen.findByText(en.pmo.history.emptyFiltered);
    expect(screen.queryByText(en.pmo.history.empty)).toBeNull();
  });

  it("the Last import card says the day, in Latin digits in Arabic", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    const last = importView({ id: "i1", status: "done", created_at: "2026-11-24T12:00:00Z" });
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last,
      failed: 0,
      links_proposed: 0,
    });
    at("");
    const card1 = await waitFor(() => screen.getByText(en.summary.imports.last).closest("div")!);
    await waitFor(() => expect(card1.parentElement).toHaveTextContent(/24 Nov 2026/));
  });

  it("the Last import card says the company's day, not the browser's", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    // 02:00 UTC on the 25th is still the 24th for a company in a zone behind UTC, whatever
    // zone the browser (here, the 25th in UTC or Riyadh) is in.
    const last = importView({ id: "i1", status: "done", created_at: "2026-11-25T02:00:00Z" });
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last,
      last_day: "2026-11-24",
      failed: 0,
      links_proposed: 0,
    });
    at("");
    const card1 = await waitFor(() => screen.getByText(en.summary.imports.last).closest("div")!);
    await waitFor(() => expect(card1.parentElement).toHaveTextContent(/24 Nov 2026/));
  });

  it("the date range and bad values: a bad status is ignored, from after to is ignored", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    const list = vi.spyOn(pmoApi, "listImports").mockResolvedValue([]);
    const sum = vi.spyOn(pmoApi, "getImportsSummary");
    at("status=nonsense&from=2026-11-10&to=2026-11-01");
    await waitFor(() => expect(list).toHaveBeenCalledWith("p1", {}));
    at("from=2026-11-01&to=2026-11-10");
    await waitFor(() =>
      expect(list).toHaveBeenCalledWith("p1", { from: "2026-11-01", to: "2026-11-10" }),
    );
    await waitFor(() =>
      expect(sum).toHaveBeenCalledWith("p1", { from: "2026-11-01", to: "2026-11-10" }),
    );
  });

  it("the Arabic strip shows Latin digits", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue({
      last: null,
      failed: 12,
      links_proposed: 7,
    });
    renderImports("ar");
    const strip = await screen.findByRole("region", { name: ar.pmo.history.summaryLabel });
    await within(strip).findByText("12");
    expect(within(strip).getByText("7")).toBeInTheDocument();
  });
});

describe("import report", () => {
  it("report shows counts and skipped reasons in words", () => {
    const { unmount } = wrap(<ImportReport report={report()} errorCode={null} />);
    const counts = screen.getByTestId("report-counts");
    expect(within(counts).getByText("Imported").nextSibling).toHaveTextContent("120");
    expect(within(counts).getByText("Skipped").nextSibling).toHaveTextContent("4");
    const badDate = screen.getByTestId("skipped-bad_date");
    expect(badDate).toHaveTextContent("3 — A date could not be read.");
    expect(badDate).toHaveTextContent("Rows 14, 15, 31");
    expect(screen.getByTestId("skipped-cell_too_long")).toHaveTextContent(
      "A cell is longer than the 32,767 characters a spreadsheet cell can hold.",
    );
    expect(screen.getByText("Memo")).toBeInTheDocument();
    expect(screen.getByText("Mail type")).toBeInTheDocument();
    expect(screen.getByText(en.pmo.codes.decoded_cp1256)).toBeInTheDocument();
    expect(screen.getByText(en.pmo.codes.period_ignored)).toBeInTheDocument();
    expect(screen.getByText(/Currency differs from the project currency/)).toHaveTextContent("5");
    expect(screen.getByText(/Attachments linked/)).toHaveTextContent("9");
    unmount();

    wrap(<ImportReport report={report()} errorCode={null} />, "ar");
    expect(screen.getByTestId("skipped-bad_date")).toHaveTextContent(ar.pmo.codes.bad_date);
    expect(screen.getByTestId("skipped-bad_date")).toHaveTextContent("الصفوف 14، 15، 31");
  });

  it("a warning names the columns it is about", () => {
    const { unmount } = wrap(
      <ImportReport
        report={report({
          warnings: ["date_order_assumed"],
          warning_details: { date_order_assumed: ["Posting Date", "Due Date"] },
        })}
        errorCode={null}
      />,
    );
    const warning = screen.getByTestId("warning-date_order_assumed");
    expect(warning).toHaveTextContent(en.pmo.codes.date_order_assumed);
    expect(warning).toHaveTextContent("Columns: Posting Date, Due Date");
    unmount();

    wrap(
      <ImportReport
        report={report({
          warnings: ["date_order_assumed"],
          warning_details: { date_order_assumed: ["Posting Date"] },
        })}
        errorCode={null}
      />,
      "ar",
    );
    expect(screen.getByTestId("warning-date_order_assumed")).toHaveTextContent(
      "الأعمدة: Posting Date",
    );
  });

  it("a report from before warning details still lists its warnings", () => {
    wrap(<ImportReport report={report()} errorCode={null} />);
    expect(screen.getByTestId("warning-decoded_cp1256")).toHaveTextContent(
      en.pmo.codes.decoded_cp1256,
    );
  });

  it("a failed import says why, with the P6 projects to choose from", () => {
    wrap(
      <ImportReport
        report={report({ error_detail: { codes: ["RM3-A", "RM3-B"] } })}
        errorCode="choose_p6_project"
      />,
    );
    expect(screen.getByTestId("import-error")).toHaveTextContent(en.pmo.codes.choose_p6_project);
    expect(screen.getByText("P6 projects in the file: RM3-A, RM3-B")).toBeInTheDocument();
  });

  it("a licence code as the import's error is said with the licence sentence", () => {
    wrap(<ImportReport report={null} errorCode="licence_expired_read_only" />, "ar");
    expect(screen.getByTestId("import-error")).toHaveTextContent(
      ar.documents.errors.codes.licence_expired_read_only,
    );
  });
});

describe("import detail", () => {
  function renderDetail() {
    return wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
    );
  }

  it("polling stops on needs_mapping", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue(PROFILES);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const get = vi
      .spyOn(pmoApi, "getImport")
      .mockResolvedValueOnce(importView({ status: "queued" }))
      .mockResolvedValueOnce(importView({ status: "parsing" }))
      .mockResolvedValue(importView({ status: "needs_mapping", mapping_proposal: proposal() }));
    renderDetail();
    expect(await screen.findByTestId("import-status")).toHaveTextContent("Waiting to start");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByTestId("import-status")).toHaveTextContent("Reading the file");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByTestId("import-status")).toHaveTextContent("Waiting for the column mapping");
    expect(get).toHaveBeenCalledTimes(3);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(get).toHaveBeenCalledTimes(3);
    expect(await screen.findByTestId("mapping-editor")).toBeInTheDocument();
  });

  it.each([
    ["done", importView({ status: "done", report: report() })],
    ["failed", importView({ status: "failed", error_code: "interrupted" })],
  ])("polling stops on %s", async (_status, ended) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const get = vi
      .spyOn(pmoApi, "getImport")
      .mockResolvedValueOnce(importView({ status: "parsing" }))
      .mockResolvedValue(ended);
    renderDetail();
    expect(await screen.findByTestId("import-status")).toHaveTextContent("Reading the file");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(get).toHaveBeenCalledTimes(2);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(en.pmo.detail.running)).not.toBeInTheDocument();
  });

  it("polling stops on a failed request and says the status is not updated", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const get = vi
      .spyOn(pmoApi, "getImport")
      .mockResolvedValueOnce(importView({ status: "parsing" }))
      .mockRejectedValueOnce(new ApiError(503, null))
      .mockResolvedValue(importView({ status: "parsing" }));
    renderDetail();
    expect(await screen.findByText(en.pmo.detail.running)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("poll-failed")).toHaveTextContent(
      "Status not updated; reload to try again.",
    );
    expect(screen.queryByText(en.pmo.detail.running)).not.toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("polling stops on unmount and after 15 minutes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const get = vi.spyOn(pmoApi, "getImport").mockResolvedValue(importView({ status: "parsing" }));
    const { unmount } = renderDetail();
    await screen.findByTestId("import-status");
    await act(() => vi.advanceTimersByTimeAsync(POLL_LIMIT_MS + 10_000));
    const calls = get.mock.calls.length;
    expect(calls).toBeGreaterThan(100);
    expect(screen.getByText(en.pmo.detail.stopped)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(get).toHaveBeenCalledTimes(calls);
    unmount();

    get.mockClear();
    const second = renderDetail();
    await screen.findByTestId("import-status");
    second.unmount();
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("a viewer sees the mapping is awaited but no editor", async () => {
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue(PROFILES);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({ status: "needs_mapping", mapping_proposal: proposal() }),
    );
    renderDetail();
    expect(await screen.findByTestId("import-status")).toHaveTextContent(
      "Waiting for the column mapping",
    );
    await rolesSettled();
    expect(screen.queryByTestId("mapping-editor")).not.toBeInTheDocument();
  });
});

describe("mapping editor", () => {
  it("mapping editor requires every required field", async () => {
    const confirm = vi
      .spyOn(pmoApi, "confirmMapping")
      .mockResolvedValue({ import_id: "imp-1", status: "queued" });
    const done = vi.fn();
    const user = userEvent.setup();
    wrap(
      <MappingEditor
        importId="imp-1"
        proposal={proposal()}
        profile={PROFILES[0]}
        report={null}
        onConfirmed={done}
      />,
    );
    const costElement = screen.getByLabelText(/Cost element/);
    expect(within(costElement).getByRole("option", { name: "Not in file" })).toBeInTheDocument();
    expect(within(costElement).getByRole("option", { name: "WBS Element" })).toBeInTheDocument();
    expect(screen.getAllByText("Required")).toHaveLength(2);
    expect(screen.getByTestId("sample-rows")).toHaveTextContent("1.234,56-");
    expect(screen.getByTestId("profile-draft")).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: en.pmo.mapping.submit });
    expect(submit).toBeDisabled();
    await user.selectOptions(costElement, "WBS Element");
    expect(submit).toBeEnabled();
    await user.selectOptions(screen.getByLabelText(/Posting date/), "");
    expect(submit).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(/Posting date/), "Posting Date");
    await user.click(submit);
    expect(confirm).toHaveBeenCalledWith(
      "imp-1",
      { cost_element: "WBS Element", posting_date: "Posting Date", amount_project: null },
      {},
    );
    expect(done).toHaveBeenCalled();
  });

  it("value maps for enum fields offer the file's values", async () => {
    const confirm = vi
      .spyOn(pmoApi, "confirmMapping")
      .mockResolvedValue({ import_id: "imp-1", status: "queued" });
    const aconex: ProfileView = {
      key: "aconex_mail_register",
      system: "aconex",
      record: "aconex_mail",
      status: "draft",
      source_report: "Aconex mail register export (CSV or XLSX)",
      line_identity_mode: null,
      fields: [
        { name: "mail_number", required: true, type: "text" },
        { name: "mail_type", required: false, type: "enum" },
      ],
    };
    const user = userEvent.setup();
    wrap(
      <MappingEditor
        importId="imp-1"
        proposal={{
          profile_key: "aconex_mail_register",
          headers: ["Mail No", "Type"],
          mapping: { mail_number: "Mail No", mail_type: "Type" },
          missing_required: [],
          sample_rows: [
            { "Mail No": "ACX-1", Type: "Letter" },
            { "Mail No": "ACX-2", Type: "Memo" },
          ],
        }}
        profile={aconex}
        report={report({ unmapped: [{ field: "mail_type", value: "Site Memo", count: 1 }] })}
        onConfirmed={() => {}}
      />,
      "ar",
    );
    const maps = screen.getByTestId("value-map-mail_type");
    expect(within(maps).getByText("Memo")).toBeInTheDocument();
    expect(within(maps).getByText("Site Memo")).toBeInTheDocument();
    await user.selectOptions(within(maps).getByLabelText("Memo"), "instruction");
    expect(
      within(within(maps).getByLabelText("Memo")).getByRole("option", { name: "تعليمات" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: ar.pmo.mapping.submit }));
    expect(confirm).toHaveBeenCalledWith(
      "imp-1",
      { mail_number: "Mail No", mail_type: "Type" },
      { mail_type: { Memo: "instruction" } },
    );
  });
});

describe("dates and money", () => {
  it("DualDate keeps a naive P6 timestamp's own day and Money formats a decimal string", () => {
    wrap(
      <p>
        <DualDate value="2026-10-31T23:30:00" /> | <Money amount="-1234.5" currency="SAR" />
      </p>,
      "ar",
    );
    expect(screen.getByText(/31 أكتوبر 2026م/)).toBeInTheDocument();
    expect(screen.getByText(/1,234\.50/)).toBeInTheDocument();
  });
});

describe("import wizard and last sync", () => {
  const summaryWithSync = () => ({
    last: importView({ status: "failed", source_kind: "p6_xer" }),
    failed: 1,
    links_proposed: 0,
    by_source: {
      p6_xml: {
        last: importView({
          id: "old-xml",
          source_kind: "p6_xml",
          status: "done",
          created_at: "2026-11-01T08:00:00Z",
          counts: { imported: 40, updated: 0, unchanged: 0, skipped: 0, unmapped: 0 },
        }),
        last_done_at: "2026-11-01T08:05:00Z",
      },
      p6_xer: {
        last: importView({
          id: "new-xer",
          source_kind: "p6_xer",
          status: "failed",
          created_at: "2026-11-20T08:00:00Z",
          created_by: "u1",
        }),
        last_done_at: null,
      },
      erp: {
        last: importView({
          id: "erp-1",
          status: "done",
          counts: { imported: 12, updated: 3, unchanged: 0, skipped: 1, unmapped: 0 },
        }),
        last_done_at: "2026-11-20T10:02:00Z",
      },
    },
  });

  it("each system shows its latest import, who ran it, its rows and the way to its report", async () => {
    signedInAs("viewer");
    mockImportsScreen();
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([
      { user_id: "u1", name: "Pat Planner", email: "pat@x.test", roles: [] },
    ]);
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue(summaryWithSync());
    renderImports();

    const p6 = await screen.findByTestId("sync-p6");
    // XER and XML are one system: the newer (failed) XER import is the latest, and the
    // earlier XML import is the last one that worked.
    await within(p6).findByText(en.pmo.sync.states.failed);
    await within(p6).findByText("By Pat Planner");
    expect(p6).toHaveTextContent(en.pmo.sync.lastGood);
    expect(within(p6).getByRole("link", { name: /Open report/ })).toHaveAttribute(
      "href",
      "/projects/p1/imports/new-xer",
    );
    const erp = screen.getByTestId("sync-erp");
    expect(within(erp).getByText(en.pmo.sync.states.ok)).toBeInTheDocument();
    expect(erp).toHaveTextContent("12 imported · 3 updated · 1 skipped");
    expect(erp).not.toHaveTextContent(en.pmo.sync.lastGood);
    const aconex = screen.getByTestId("sync-aconex");
    expect(within(aconex).getByText(en.pmo.sync.states.never)).toBeInTheDocument();
    expect(aconex).toHaveTextContent(en.pmo.sync.never);
    // a viewer cannot upload, so there is no way to start an import
    expect(within(aconex).queryByRole("button")).toBeNull();
  });

  it("Import from a system that has no data opens the wizard on that system", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue(summaryWithSync());
    const user = userEvent.setup();
    renderImports();
    const start = await within(await screen.findByTestId("sync-unifier")).findByRole("button", {
      name: "Import from Unifier",
    });
    await user.click(start);
    expect(await screen.findByLabelText(en.pmo.upload.source)).toHaveValue("unifier");
    expect(screen.getByLabelText(en.pmo.upload.unifierFile)).toBeInTheDocument();
  });

  it("the wizard ticks each step as it is done and says how to get the file", async () => {
    signedInAs("project_user");
    mockImportsScreen(settings({ p6_project_code: "RM3-P6" }));
    const user = userEvent.setup();
    renderImports();
    const step1 = await screen.findByTestId("wizard-step-1");
    await waitFor(() => expect(step1).toHaveTextContent("Schedules are matched on P6 code RM3-P6"));
    expect(step1).toHaveAttribute("data-done", "true");
    expect(step1).toHaveTextContent(en.pmo.wizard.help.p6_xer);
    const step2 = screen.getByTestId("wizard-step-2");
    expect(step2).toHaveAttribute("data-done", "false");
    expect(screen.getByTestId("wizard-step-3")).toHaveTextContent(en.pmo.wizard.notReady);

    await user.upload(screen.getByLabelText(en.pmo.upload.p6File), new File(["x"], "u.xer"));
    expect(step2).toHaveAttribute("data-done", "true");
    expect(screen.getByTestId("wizard-step-3")).not.toHaveTextContent(en.pmo.wizard.notReady);
  });

  it("an ERP import lists what the project still needs, with the way to its settings", async () => {
    signedInAs("project_user");
    mockImportsScreen(settings({ currency: null }));
    const user = userEvent.setup();
    renderImports();
    await user.selectOptions(await screen.findByLabelText(en.pmo.upload.source), "erp");
    const step1 = screen.getByTestId("wizard-step-1");
    await waitFor(() => expect(step1).toHaveTextContent(en.pmo.wizard.check.noCurrency));
    expect(step1).toHaveTextContent("ERP system: SAP S/4HANA");
    expect(step1).toHaveAttribute("data-done", "false");
    expect(within(step1).getByRole("link", { name: en.pmo.wizard.openSettings })).toHaveAttribute(
      "href",
      "/projects/p1/settings",
    );
  });

  it("speaks Arabic", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    vi.spyOn(pmoApi, "getImportsSummary").mockResolvedValue(summaryWithSync());
    renderImports("ar");
    expect(await screen.findByRole("heading", { name: ar.pmo.sync.title })).toBeInTheDocument();
    expect(screen.getByText(ar.pmo.wizard.step1)).toBeInTheDocument();
    expect(
      await within(screen.getByTestId("sync-erp")).findByText(ar.pmo.sync.states.ok),
    ).toBeInTheDocument();
  });

  it("systemSync merges a system's file kinds; ago says how long ago in Latin digits", () => {
    const merged = systemSync(summaryWithSync().by_source, ["p6_xer", "p6_xml"]);
    expect(merged?.last.id).toBe("new-xer");
    expect(merged?.last_done_at).toBe("2026-11-01T08:05:00Z");
    expect(systemSync({}, ["aconex"])).toBeNull();
    const now = Date.parse("2026-11-29T12:00:00Z");
    expect(ago("2026-11-29T11:59:30Z", "en", now)).toBe("now");
    expect(ago("2026-11-29T09:00:00Z", "en", now)).toBe("3 hours ago");
    expect(ago("2026-11-27T12:00:00Z", "en", now)).toBe("2 days ago");
    expect(ago("2026-11-26T12:00:00Z", "ar", now)).toMatch(/3/);
    expect(ago("not a date", "en", now)).toBe("");
  });
});

describe("escrow-only licence (P6 schedule for the escrow tool)", () => {
  const escrowOnly = () => entitlements({}, { pmo: { licensed: false, readable: false } });
  const kindsOffered = async () =>
    within(await screen.findByLabelText(en.pmo.upload.source))
      .getAllByRole("option")
      .map((o) => (o as HTMLOptionElement).value);

  const pmoOnly = () => entitlements({}, { offplan_escrow: { licensed: false, readable: false } });

  it("escrow-only licence can upload a P6 schedule or the escrow files, nothing else of PMO", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    renderImports("en", escrowOnly());
    expect(await kindsOffered()).toEqual(["p6_xer", "p6_xml", "escrow"]);
    expect(screen.queryByRole("link", { name: en.pmo.tabs.links })).not.toBeInTheDocument();
    expect(pmoApi.getImportsSummary).not.toHaveBeenCalled();
    expect(pmoApi.getPmoSettings).not.toHaveBeenCalled();
    // the profiles (the escrow ones, for an escrow-only company) are what the escrow files need
    expect(pmoApi.listProfiles).toHaveBeenCalled();
  });

  it("a licence with both modules sees every source kind", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    renderImports();
    expect(await kindsOffered()).toEqual([...SOURCE_KINDS]);
  });

  it("pmo without escrow cannot choose the escrow files", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    renderImports("en", pmoOnly());
    expect(await kindsOffered()).toEqual([...PMO_SOURCE_KINDS]);
  });

  it("an escrow-only licence imports the escrow units from the linked profile", async () => {
    signedInAs("project_user");
    mockImportsScreen();
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([...ESCROW_PROFILES]);
    const send = vi.spyOn(pmoApi, "uploadImport").mockResolvedValue({ import_id: "imp-5" });
    const user = userEvent.setup();
    wrap(
      <SearchParamsContext.Provider
        value={new URLSearchParams("source=escrow&profile=escrow_units") as never}
      >
        <Suspense fallback={null}>
          <PmoImportsPage params={params({ id: "p1" })} />
        </Suspense>
      </SearchParamsContext.Provider>,
      "en",
      escrowOnly(),
    );
    const source = await screen.findByLabelText(en.pmo.upload.source);
    expect(source).toHaveValue("escrow");
    // columns matched by header; no buyer names or IDs kept; the reference is a code
    expect(screen.getByTestId("escrow-hint")).toHaveTextContent(en.pmo.escrowHint);
    const profile = await screen.findByLabelText(en.pmo.upload.profile);
    await waitFor(() => expect(profile).toHaveValue("escrow_units"));
    const file = new File(["Unit,Price"], "units.csv");
    await user.upload(screen.getByLabelText(en.pmo.upload.escrowFile), file);
    await user.click(screen.getByRole("button", { name: en.pmo.upload.submit }));
    expect(send).toHaveBeenCalledWith("p1", "escrow", file, null, {
      profile_key: "escrow_units",
      date_order: undefined,
    });
  });

  it("the escrow hint is in Arabic too", () => {
    expect(ar.pmo.escrowHint).toBeTruthy();
    expect(ar.pmo.escrowHint).not.toBe(en.pmo.escrowHint);
  });

  it("an escrow-only licence confirms the mapping of an escrow import", async () => {
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([...ESCROW_PROFILES]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({
        source_kind: "escrow",
        profile_key: "escrow_units",
        status: "needs_mapping",
        filenames: ["units.csv"],
        report: null,
        mapping_proposal: {
          profile_key: "escrow_units",
          headers: ["Unit", "Price"],
          mapping: { unit_ref: "Unit", price: "Price", status: null },
          missing_required: [],
          sample_rows: [],
        },
      }),
    );
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
      "en",
      escrowOnly(),
    );
    expect(await screen.findByTestId("mapping-editor")).toBeInTheDocument();
    expect(screen.getByTestId("escrow-hint")).toHaveTextContent(en.pmo.escrowHint);
  });

  it("escrow-only licence can open an import report", async () => {
    signedInAs("project_user");
    const profiles = vi.spyOn(pmoApi, "listProfiles").mockResolvedValue(PROFILES);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({
        source_kind: "p6_xer",
        profile_key: null,
        status: "needs_mapping",
        filenames: ["update-07.xer"],
        report: report(),
        mapping_proposal: proposal(),
      }),
    );
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
      "en",
      escrowOnly(),
    );
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(await screen.findByText("update-07.xer")).toBeInTheDocument();
    expect(screen.queryByTestId("mapping-editor")).not.toBeInTheDocument();
    expect(profiles).not.toHaveBeenCalled();
  });

  it("a decider undoes a finished escrow import after the question", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([...ESCROW_PROFILES]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const get = vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({
        source_kind: "escrow",
        profile_key: "escrow_payments",
        status: "done",
        filenames: ["payments.csv"],
        report: report(),
      }),
    );
    const undo = vi
      .spyOn(escrowApi, "undoImport")
      .mockResolvedValue({ units: 0, payments: 12, statement_lines: 0 });
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
      "en",
      escrowOnly(),
    );
    await userEvent.click(await screen.findByRole("button", { name: en.escrow.import.undo }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent(en.escrow.import.undoConfirm);
    get.mockResolvedValue(
      importView({
        source_kind: "escrow",
        profile_key: "escrow_payments",
        status: "failed",
        error_code: "undone",
        filenames: ["payments.csv"],
        report: report(),
      }),
    );
    await userEvent.click(within(dialog).getByRole("button", { name: en.escrow.import.undoYes }));
    await waitFor(() => expect(undo).toHaveBeenCalledWith("imp-1"));
    expect(
      await screen.findByText("Removed 0 units, 12 payments and 0 bank lines."),
    ).toBeInTheDocument();
    expect(await screen.findByText(en.pmo.codes.undone)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.escrow.import.undo })).toBeNull();
  });

  it("a reader, and a PMO import, offer no undo", async () => {
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([...ESCROW_PROFILES]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({ source_kind: "escrow", status: "done", report: report() }),
    );
    const first = wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
    );
    await screen.findByTestId("import-status");
    expect(screen.queryByRole("button", { name: en.escrow.import.undo })).toBeNull();
    first.unmount();
    signedInAs("contracts_manager");
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({ status: "done", report: report() }),
    );
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
    );
    await screen.findByTestId("import-status");
    await rolesSettled();
    expect(screen.queryByRole("button", { name: en.escrow.import.undo })).toBeNull();
  });

  it("the statement's mapping says incoming descriptions are not kept", async () => {
    signedInAs("project_user");
    vi.spyOn(pmoApi, "listProfiles").mockResolvedValue([...ESCROW_PROFILES]);
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getImport").mockResolvedValue(
      importView({
        source_kind: "escrow",
        profile_key: "escrow_statement",
        status: "needs_mapping",
        filenames: ["statement.csv"],
        report: null,
        mapping_proposal: {
          profile_key: "escrow_statement",
          headers: ["Date", "Amount"],
          mapping: { posted_on: "Date", amount: "Amount", description: null },
          missing_required: [],
          sample_rows: [],
        },
      }),
    );
    wrap(
      <Suspense fallback={null}>
        <PmoImportPage params={params({ id: "p1", importId: "imp-1" })} />
      </Suspense>,
      "en",
      escrowOnly(),
    );
    expect(await screen.findByTestId("escrow-hint-statement")).toHaveTextContent(
      en.pmo.escrowHintStatement,
    );
    expect(ar.pmo.escrowHintStatement).toBeTruthy();
  });
});
