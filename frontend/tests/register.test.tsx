import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";

import RegisterPage from "@/app/[locale]/(portal)/contracts/[id]/register/page";
import { ChecklistGaps } from "@/components/notices/ChecklistGaps";
import { DutyReview } from "@/components/notices/DutyReview";
import { ProjectRegisterTab } from "@/components/notices/ProjectRegisterTab";
import { RegisterTable } from "@/components/notices/RegisterTable";
import { ApiError } from "@/lib/api";
import { summariseRegister } from "@/lib/summaries/register";
import { getAccessToken } from "@/lib/auth";
import {
  noticesApi,
  periodProblem,
  rolesFromToken,
  type ContractView,
  type DutyView,
  type RegisterView,
} from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/contracts/c1/register",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

function wrap(ui: React.ReactElement, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui)}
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

const duty = (over: Partial<DutyView> = {}): DutyView => ({
  id: "d1",
  register_id: "r1",
  version: 1,
  clause_ref: "20.2.1",
  title: "Notice of claim",
  kind: "notice_to_send",
  trigger_text: "Contractor becomes aware of the event",
  period_value: 28,
  period_unit: "calendar_days",
  month_calendar: null,
  immediate: false,
  awareness_rule: "became aware or should have become aware",
  from_party: "Contractor",
  to_party: "Engineer",
  consequence: "Time bar",
  source_role: "general_conditions",
  standard_only: false,
  standard_label: null,
  checklist_key: "fidic2017.20.2.1",
  checklist_note: null,
  citations: [
    {
      document_id: "doc1",
      document_title: "General Conditions",
      start_page: 87,
      end_page: 87,
      cited_text: "The Contractor shall give a Notice within 28 days.",
    },
  ],
  legal_note: null,
  follow_on_refs: [],
  status: "proposed",
  decided_by: null,
  decided_at: null,
  reject_reason: null,
  label: null,
  ...over,
});

const monthsDuty = () =>
  duty({
    id: "d2",
    clause_ref: "14.7",
    title: "Payment of interim certificate",
    kind: "reply_to_received",
    period_value: 2,
    period_unit: "months",
    month_calendar: "hijri",
  });

const contract = (over: Partial<ContractView> = {}): ContractView => ({
  id: "c1",
  project_id: "p1",
  title: "Main works",
  form: "fidic_2017_red",
  governing_language: "en",
  governing_law: "SA",
  is_main: true,
  documents: [
    {
      document_id: "doc1",
      title: "Particular Conditions",
      role: "particular_conditions",
      page_count: 40,
    },
  ],
  has_general_conditions: false,
  ...over,
});

const register = (over: Partial<RegisterView> = {}): RegisterView => ({
  contract_id: "c1",
  register: {
    id: "r1",
    version: 1,
    status: "ready",
    error_code: null,
    gc_missing: false,
    uncited_count: 0,
    invalid_count: 0,
    model: "fake",
    ai_provider: null,
    ai_verification: null,
    created_at: "2026-11-20T10:00:00Z",
  },
  duties: [duty()],
  previous_confirmed: [],
  unmatched_checklist: [],
  checklist_available: true,
  checklist_message: null,
  checklists_verified: false,
  ...over,
});

// A thenable React reads synchronously, so the page does not suspend.
const params = Object.assign(Promise.resolve({ id: "c1" }), {
  status: "fulfilled",
  value: { id: "c1" },
});

function renderPage(
  view: RegisterView,
  locale: "en" | "ar" = "en",
  over: Partial<ContractView> = {},
) {
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(
    contract({ has_general_conditions: !view.register?.gc_missing, ...over }),
  );
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(view);
  vi.spyOn(noticesApi, "listDocuments").mockResolvedValue([]);
  return wrap(
    <Suspense fallback={null}>
      <RegisterPage params={params} />
    </Suspense>,
    locale,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("register page", () => {
  it("names the version in use while a newer one is under review", async () => {
    signedInAs("viewer");
    const latest = { ...register().register!, version: 2 };
    const { unmount } = renderPage(register({ register: latest, current_version: 1 }));
    expect(await screen.findByTestId("current-version")).toHaveTextContent(
      "Version 2 is still under review, so version 1 stays in use",
    );
    unmount();
    renderPage(register({ register: latest, current_version: 1 }), "ar");
    expect(await screen.findByTestId("current-version")).toHaveTextContent(
      "الإصدار 2 قيد المراجعة، لذا يبقى الإصدار 1 مستخدمًا",
    );
  });

  it("says nothing about review when every duty of the latest version was rejected", async () => {
    signedInAs("viewer");
    const latest = { ...register().register!, version: 2 };
    const rejected = duty({ version: 2, status: "rejected", reject_reason: "Not a duty." });
    renderPage(register({ register: latest, current_version: 1, duties: [rejected] }));
    await screen.findByText("Notice of claim");
    expect(screen.queryByTestId("current-version")).not.toBeInTheDocument();
  });

  it("says nothing about review when the latest version found no duties", async () => {
    signedInAs("viewer");
    const latest = { ...register().register!, version: 2 };
    renderPage(register({ register: latest, current_version: 1, duties: [] }));
    await screen.findByText(en.register.version.replace("{version}", "2"));
    expect(screen.queryByTestId("current-version")).not.toBeInTheDocument();
  });

  it("says nothing about versions when the latest one is in use", async () => {
    signedInAs("viewer");
    renderPage(register({ current_version: 1 }));
    await screen.findByText("Notice of claim");
    expect(screen.queryByTestId("current-version")).not.toBeInTheDocument();
  });

  it("register shows gc banner", async () => {
    signedInAs("viewer");
    renderPage(register({ register: { ...register().register!, gc_missing: true } }));
    const banner = await screen.findByTestId("gc-banner");
    expect(banner).toHaveTextContent(en.register.gcMissing.title);
    expect(banner).toHaveTextContent(en.register.gcMissing.body);
  });

  it("shows no gc banner when the General Conditions are uploaded", async () => {
    signedInAs("viewer");
    renderPage(register());
    await screen.findByText("Notice of claim");
    expect(screen.queryByTestId("gc-banner")).not.toBeInTheDocument();
  });

  it("shows the gc banner in Arabic", async () => {
    signedInAs("viewer");
    renderPage(register({ register: { ...register().register!, gc_missing: true } }), "ar");
    expect(await screen.findByTestId("gc-banner")).toHaveTextContent(ar.register.gcMissing.title);
  });

  it("shows the checklist badge only while checklists are unverified", async () => {
    signedInAs("viewer");
    const { unmount } = renderPage(register({ checklists_verified: false }));
    expect(await screen.findByText(en.register.checklistUnverified)).toBeInTheDocument();
    unmount();
    renderPage(register({ checklists_verified: true }));
    await screen.findByText("Notice of claim");
    expect(screen.queryByText(en.register.checklistUnverified)).not.toBeInTheDocument();
  });

  it("viewer sees no confirm button", async () => {
    signedInAs("viewer");
    renderPage(register());
    await screen.findByText("Notice of claim");
    // Let the role lookup settle first, so the buttons are absent because of the role.
    await waitFor(() => expect(getAccessToken).toHaveBeenCalled());
    await vi.mocked(getAccessToken).mock.results[0]?.value;
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByRole("button", { name: en.register.confirm })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.register.reject })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: en.register.read })).not.toBeInTheDocument();
  });

  it("a contracts manager sees confirm and reject", async () => {
    signedInAs("contracts_manager");
    renderPage(register());
    expect(await screen.findByRole("button", { name: en.register.confirm })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.register.reject })).toBeInTheDocument();
  });

  it("an admin sees confirm too (admin passes every role check)", async () => {
    signedInAs("admin");
    renderPage(register());
    expect(await screen.findByRole("button", { name: en.register.confirm })).toBeInTheDocument();
  });

  it("has exactly one h1 (the contract's title) and the register table carries a caption", async () => {
    signedInAs("viewer");
    renderPage(register({ duties: [duty(), monthsDuty()] }));
    await screen.findByText("Notice of claim");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Main works");
    for (const table of screen.getAllByRole("table")) {
      expect(table.querySelector("caption")?.textContent).toBeTruthy();
    }
    expect(screen.getByRole("table", { name: en.register.tableCaption })).toBeInTheDocument();
  });

  it("shows the table columns and both calendars of the period", async () => {
    signedInAs("viewer");
    renderPage(register({ duties: [duty(), monthsDuty()] }));
    await screen.findByText("Notice of claim");
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual(
      ["clause", "title", "kind", "period", "parties", "owedBy", "status", "source"].map(
        (c) => en.register.columns[c as keyof typeof en.register.columns],
      ),
    );
    expect(screen.getByText("28 calendar days")).toBeInTheDocument();
    expect(screen.getByText("2 months (Hijri)")).toBeInTheDocument();
    expect(screen.getAllByText("Contractor → Engineer").length).toBeGreaterThan(0);
  });

  it("the source link opens the document at the cited page", async () => {
    signedInAs("viewer");
    renderPage(register());
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /p\. 87/ }));
    const link = screen.getByRole("link", { name: /General Conditions, p\. 87/ });
    expect(link).toHaveAttribute("href", "/documents/doc1?page=87");
  });
});

describe("legal note and consequence", () => {
  const UAE_SENTENCE = "UAE law may soften this time bar; check with counsel.";
  const uaeDuty = () =>
    duty({ legal_note: UAE_SENTENCE, legal_note_code: "uae_time_bar", consequence: "Time bar" });

  it.each(["en", "ar"] as const)(
    "a UAE-law contract shows the localised time-bar note (%s)",
    async (locale) => {
      signedInAs("viewer");
      const messages = locale === "ar" ? ar : en;
      renderPage(register({ duties: [uaeDuty()] }), locale, { governing_law: "AE" });
      const note = await screen.findByTestId("legal-note");
      expect(note).toHaveTextContent(messages.register.legalNote.uae_time_bar);
      if (locale === "ar") expect(note).not.toHaveTextContent(UAE_SENTENCE);
    },
  );

  it("shows the consequence, the awareness rule and the follow-on duties", () => {
    wrap(
      <RegisterTable
        duties={[duty({ follow_on_refs: ["20.2.4"] })]}
        canDecide={false}
        onDecided={() => {}}
      />,
    );
    expect(screen.getByText(en.register.consequence)).toBeInTheDocument();
    expect(screen.getByText("Time bar")).toBeInTheDocument();
    expect(screen.getByText("became aware or should have become aware")).toBeInTheDocument();
    expect(screen.getByText("20.2.4")).toBeInTheDocument();
    expect(screen.queryByTestId("legal-note")).not.toBeInTheDocument();
  });

  it("shows a legal note without a code as its own text", () => {
    wrap(
      <RegisterTable
        duties={[duty({ legal_note: "Check the local decree.", legal_note_code: null })]}
        canDecide={false}
        onDecided={() => {}}
      />,
    );
    expect(screen.getByTestId("legal-note")).toHaveTextContent("Check the local decree.");
  });
});

describe("missing records", () => {
  it("an unknown contract shows the localised not-found message", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getContract").mockRejectedValue(new ApiError(404, "Contract not found."));
    vi.spyOn(noticesApi, "getRegister").mockRejectedValue(new ApiError(404, "Contract not found."));
    wrap(
      <Suspense fallback={null}>
        <RegisterPage params={params} />
      </Suspense>,
      "ar",
    );
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(ar.register.notFound);
    expect(alert).not.toHaveTextContent("Contract not found.");
  });

  it("a failed register says why when the code is known", async () => {
    signedInAs("viewer");
    renderPage(
      register({
        duties: [],
        register: { ...register().register!, status: "failed", error_code: "ai_unavailable" },
      }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(en.ask.notices.ai_unavailable);
  });

  it.each(["answer_not_verified", "scanned_needs_claude", "provider_not_passed", "provider_off"])(
    "a register failed with the new reason %s says it in English and Arabic",
    async (code) => {
      signedInAs("viewer");
      for (const [locale, messages] of [
        ["en", en],
        ["ar", ar],
      ] as const) {
        const failed = { ...register().register!, status: "failed" as const, error_code: code };
        const { unmount } = renderPage(register({ duties: [], register: failed }), locale);
        const said = (messages.ask.notices as Record<string, string>)[code];
        expect(said).toBeTruthy();
        expect(await screen.findByRole("alert")).toHaveTextContent(said);
        unmount();
        vi.restoreAllMocks();
      }
    },
  );

  it.each([
    ["en", "Verified quotes · Acme LLM"],
    ["ar", "اقتباسات مُتحقَّق منها · Acme LLM"],
  ] as const)("a ready register read through verified quotes names its provider (%s)", async (locale, label) => {
    signedInAs("viewer");
    const ready = {
      ...register().register!,
      ai_provider: "Acme LLM",
      ai_verification: "quotes" as const,
    };
    renderPage(register({ register: ready }), locale);
    expect(await screen.findByTestId("verified-quotes")).toHaveTextContent(label);
  });

  it("a natively cited register, or a failed one, shows no source label", async () => {
    signedInAs("viewer");
    const native = {
      ...register().register!,
      ai_provider: "Claude",
      ai_verification: "native" as const,
    };
    const { unmount } = renderPage(register({ register: native }));
    await screen.findByText("Notice of claim");
    expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
    unmount();
    vi.restoreAllMocks();
    // a failed row never carries a source; even if one came, nothing is shown
    const failed = {
      ...register().register!,
      status: "failed" as const,
      error_code: "answer_not_verified",
      ai_provider: "Acme LLM",
      ai_verification: "quotes" as const,
    };
    renderPage(register({ duties: [], register: failed }));
    await screen.findByRole("alert");
    expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
    expect(screen.queryByText(/Acme LLM/)).not.toBeInTheDocument();
  });
});

describe("duty review", () => {
  it("reject requires a reason", async () => {
    const reject = vi
      .spyOn(noticesApi, "rejectDuty")
      .mockResolvedValue(duty({ status: "rejected", reject_reason: "Not a notice clause" }));
    const onDecided = vi.fn();
    const user = userEvent.setup();
    wrap(<DutyReview duty={duty()} onDecided={onDecided} />);
    await user.click(screen.getByRole("button", { name: en.register.reject }));
    const submit = screen.getByRole("button", { name: en.register.rejectSubmit });
    expect(submit).toBeDisabled();
    const reason = screen.getByRole("textbox", { name: en.register.rejectReason });
    await user.type(reason, "   ");
    expect(submit).toBeDisabled();
    await user.type(reason, "Not a notice clause");
    expect(submit).toBeEnabled();
    await user.click(submit);
    await waitFor(() => expect(onDecided).toHaveBeenCalled());
    expect(reject).toHaveBeenCalledWith("d1", "Not a notice clause");
  });

  it("months duty requires calendar before confirm", async () => {
    const confirm = vi
      .spyOn(noticesApi, "confirmDuty")
      .mockResolvedValue({ ...monthsDuty(), status: "confirmed" });
    const user = userEvent.setup();
    wrap(<DutyReview duty={monthsDuty()} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    const submit = screen.getByRole("button", { name: en.register.confirmSubmit });
    expect(submit).toBeDisabled();
    expect(screen.getByText(en.register.form.calendarRequired)).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: en.register.calendars.hijri }));
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(confirm).toHaveBeenCalledWith("d2", {
      period_value: 2,
      period_unit: "months",
      month_calendar: "hijri",
      immediate: false,
    });
  });

  it("a days duty confirms without a calendar, and the period can be corrected", async () => {
    const confirm = vi
      .spyOn(noticesApi, "confirmDuty")
      .mockResolvedValue(duty({ status: "confirmed", period_value: 14 }));
    const user = userEvent.setup();
    wrap(<DutyReview duty={duty()} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    const value = screen.getByRole("spinbutton", { name: en.register.form.value });
    await user.clear(value);
    expect(screen.getByRole("button", { name: en.register.confirmSubmit })).toBeDisabled();
    await user.type(value, "14");
    await user.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("d1", {
      period_value: 14,
      period_unit: "calendar_days",
      month_calendar: null,
      immediate: false,
    });
  });

  it("a duty the contract says to do immediately confirms with no number", async () => {
    const confirm = vi
      .spyOn(noticesApi, "confirmDuty")
      .mockResolvedValue(duty({ status: "confirmed", immediate: true }));
    const user = userEvent.setup();
    const blank = duty({ period_value: null, period_unit: null });
    wrap(<DutyReview duty={blank} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    // A blank period cannot be confirmed until a number, or "immediately", is given.
    expect(screen.getByRole("button", { name: en.register.confirmSubmit })).toBeDisabled();
    await user.click(screen.getByTestId("duty-immediate"));
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("d1", {
      period_value: null,
      period_unit: null,
      month_calendar: null,
      immediate: true,
    });
  });

  it("a period in hours can be confirmed", async () => {
    const confirm = vi.spyOn(noticesApi, "confirmDuty").mockResolvedValue(duty());
    const user = userEvent.setup();
    const hours = duty({ period_value: 24, period_unit: "hours" });
    wrap(<DutyReview duty={hours} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    expect(screen.getByRole("combobox", { name: en.register.form.unit })).toHaveValue("hours");
    await user.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("d1", {
      period_value: 24,
      period_unit: "hours",
      month_calendar: null,
      immediate: false,
    });
  });

  it("switching a months duty to days drops the calendar", async () => {
    const user = userEvent.setup();
    wrap(<DutyReview duty={monthsDuty()} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    await user.click(screen.getByRole("radio", { name: en.register.calendars.gregorian }));
    await user.selectOptions(
      screen.getByRole("combobox", { name: en.register.form.unit }),
      "working_days",
    );
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.register.confirmSubmit })).toBeEnabled();
  });

  it("a 403 shows the localised forbidden message", async () => {
    vi.spyOn(noticesApi, "rejectDuty").mockRejectedValue(
      new ApiError(403, "You don't have permission to do this.", "forbidden"),
    );
    const user = userEvent.setup();
    wrap(<DutyReview duty={duty()} onDecided={() => {}} />, "ar");
    await user.click(screen.getByRole("button", { name: ar.register.reject }));
    await user.type(screen.getByRole("textbox", { name: ar.register.rejectReason }), "سبب");
    await user.click(screen.getByRole("button", { name: ar.register.rejectSubmit }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(ar.documents.errors.codes.forbidden);
    expect(alert).not.toHaveTextContent("You don't have permission");
  });

  it("a register conflict code is localised", async () => {
    vi.spyOn(noticesApi, "confirmDuty").mockRejectedValue(
      new ApiError(409, "This duty has already been decided.", "already_decided"),
    );
    const user = userEvent.setup();
    wrap(<DutyReview duty={duty()} onDecided={() => {}} />);
    await user.click(screen.getByRole("button", { name: en.register.confirm }));
    await user.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en.register.errors.already_decided);
  });
});

describe("register table", () => {
  it("decided duties show no actions, even for a contracts manager", () => {
    wrap(
      <RegisterTable
        duties={[
          duty({ status: "confirmed" }),
          duty({ id: "d3", status: "rejected", reject_reason: "Dup" }),
        ]}
        canDecide
        onDecided={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: en.register.confirm })).not.toBeInTheDocument();
    expect(screen.getByText(en.register.statuses.confirmed)).toBeInTheDocument();
    expect(screen.getByText(en.register.statuses.rejected)).toBeInTheDocument();
  });

  it.each([
    ["en", en.register.period.immediate, "24 hours"],
    ["ar", ar.register.period.immediate, "24 ساعة"],
  ] as const)("shows an immediate duty and a period in hours (%s)", (locale, now, hours) => {
    wrap(
      <RegisterTable
        duties={[
          duty({ period_value: null, period_unit: null, immediate: true }),
          duty({ id: "d4", clause_ref: "57", period_value: 24, period_unit: "hours" }),
        ]}
        canDecide={false}
        onDecided={() => {}}
      />,
      locale,
    );
    expect(screen.getAllByText(now).length).toBeGreaterThan(0);
    expect(screen.getAllByText(hours).length).toBeGreaterThan(0);
  });

  it("labels a standard-only duty", () => {
    wrap(
      <RegisterTable
        duties={[duty({ standard_only: true })]}
        canDecide={false}
        onDecided={() => {}}
      />,
    );
    expect(screen.getByText(en.register.standardOnly)).toBeInTheDocument();
  });
});

describe("checklist gaps", () => {
  it("lists checklist items not found, in Arabic too", () => {
    const gap = {
      key: "fidic2017.4.12",
      clause_ref: "4.12",
      title: "Unforeseeable physical conditions",
      kind: "notice_to_send",
      typical_period: "As soon as practicable",
      note: null,
      message: "Not found in the uploaded documents.",
    };
    const { unmount } = wrap(<ChecklistGaps gaps={[gap]} />);
    const list = screen.getByRole("region", { name: en.register.gaps.title });
    expect(within(list).getByText(/4\.12/)).toBeInTheDocument();
    expect(within(list).getByText(en.register.gaps.notFound)).toBeInTheDocument();
    unmount();
    wrap(<ChecklistGaps gaps={[gap]} />, "ar");
    expect(screen.getByText(ar.register.gaps.notFound)).toBeInTheDocument();
  });
});

describe("notices api helpers", () => {
  it("reads realm roles from the token, and nothing from a malformed one", () => {
    expect(rolesFromToken(tokenWithRoles("viewer", "project_user"))).toEqual([
      "viewer",
      "project_user",
    ]);
    expect(rolesFromToken("not-a-jwt")).toEqual([]);
  });

  it("validates a period the way the backend's Period does", () => {
    expect(periodProblem(28, "calendar_days", null)).toBeNull();
    expect(periodProblem(2, "months", "hijri")).toBeNull();
    expect(periodProblem(0, "calendar_days", null)).toBe("value");
    expect(periodProblem(1.5, "calendar_days", null)).toBe("value");
    expect(periodProblem(null, "calendar_days", null)).toBe("value");
    expect(periodProblem(3, null, null)).toBe("unit");
    expect(periodProblem(2, "months", null)).toBe("calendar");
    expect(periodProblem(5, "working_days", "gregorian")).toBe("calendar");
  });

  it("sends the confirm body and the register paths", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(duty()), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await noticesApi.confirmDuty("d1", {
      period_value: 2,
      period_unit: "months",
      month_calendar: "gregorian",
      immediate: false,
    });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/duties/d1/confirm");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      period_value: 2,
      period_unit: "months",
      month_calendar: "gregorian",
      immediate: false,
    });
    vi.unstubAllGlobals();
  });
});

describe("localised strings", () => {
  const keys = (o: object, prefix = ""): string[] =>
    Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" && v !== null ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
    );

  it.each(["projects", "register", "topbar", "ask", "documents"] as const)(
    "%s has the same keys in en and ar",
    (section) => {
      expect(keys(ar[section]).sort()).toEqual(keys(en[section]).sort());
    },
  );

  it("the forbidden sentence matches the backend's", () => {
    expect(en.documents.errors.codes.forbidden).toBe("You don't have permission to do this.");
  });
});

describe("navigation", () => {
  it("shows projects under Projects and registers under Documents", async () => {
    const { activeKeyForPath } = await import("@/lib/nav");
    expect(activeKeyForPath("/projects")).toBe("projects");
    expect(activeKeyForPath("/projects/p1")).toBe("projects");
    expect(activeKeyForPath("/contracts/c1/register")).toBe("documents");
    expect(activeKeyForPath("/projectsx")).toBeUndefined();
  });
});

describe("register dashboard and filters", () => {
  const mixed = [
    duty({ id: "a", clause_ref: "1.1", title: "Alpha notice", status: "confirmed" }),
    duty({ id: "b", clause_ref: "2.1", title: "Beta notice", status: "proposed" }),
    duty({ id: "c", clause_ref: "3.1", title: "Gamma notice", status: "proposed" }),
    duty({ id: "d", clause_ref: "4.1", title: "Delta notice", status: "rejected" }),
  ];
  const open = async (query = "", view: RegisterView = register({ duties: mixed })) => {
    signedInAs("viewer");
    window.history.replaceState(null, "", `/contracts/c1/register${query}`);
    onTestFinished(() => window.history.replaceState(null, "", "/"));
    vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract());
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(view);
    vi.spyOn(noticesApi, "listDocuments").mockResolvedValue([]);
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        <Suspense fallback={null}>
          <RegisterPage params={params} />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
    await screen.findByRole("region", { name: en.register.summaryLabel });
  };
  const strip = () => screen.getByRole("region", { name: en.register.summaryLabel });
  const card = (name: string) => within(strip()).getByRole("button", { name: new RegExp(name) });
  const table = () => screen.getByRole("table", { name: en.register.tableCaption });
  const rows = () => within(table()).getAllByRole("row").slice(1);

  it("counts a mixed register by status", () => {
    expect(summariseRegister(mixed)).toEqual({ proposed: 2, confirmed: 1, rejected: 1 });
    expect(summariseRegister([])).toEqual({ proposed: 0, confirmed: 0, rejected: 0 });
  });

  it("shows the counts, and To review filters to as many rows as its figure", async () => {
    await open();
    expect(card("Confirmed")).toHaveTextContent("1");
    expect(card("To review")).toHaveTextContent("2");
    expect(card("Rejected")).toHaveTextContent("1");
    expect(rows()).toHaveLength(4);
    await userEvent.click(card("To review"));
    expect(window.location.search).toBe("?status=proposed");
    expect(card("To review")).toHaveAttribute("aria-pressed", "true");
    expect(rows()).toHaveLength(2);
    expect(rows()[0]).toHaveTextContent("Beta notice");
    expect(card("To review")).toHaveTextContent("2");
    // a card keeps counting the other statuses
    expect(card("Confirmed")).toHaveTextContent("1");
  });

  it("a fresh render with ?status=rejected shows the rejected duties, card pressed", async () => {
    await open("?status=rejected");
    expect(rows()).toHaveLength(1);
    expect(rows()[0]).toHaveTextContent("Delta notice");
    expect(card("Rejected")).toHaveAttribute("aria-pressed", "true");
    expect(card("To review")).not.toHaveAttribute("aria-pressed", "true");
  });

  it("the search matches the clause or the title, and cards follow it", async () => {
    await open("?q=2.1");
    expect(rows()).toHaveLength(1);
    expect(rows()[0]).toHaveTextContent("Beta notice");
    expect(card("To review")).toHaveTextContent("1");
    expect(card("Confirmed")).toHaveTextContent("0");
  });

  it("ignores an unknown status", async () => {
    await open("?status=bogus");
    expect(rows()).toHaveLength(4);
  });

  it("counts only the duties of the main table, not the earlier confirmed ones", async () => {
    await open("", register({ duties: mixed, previous_confirmed: [duty({ id: "p", version: 1 })] }));
    expect(card("Confirmed")).toHaveTextContent("1");
  });

  it("shows no match words when a filter empties the table", async () => {
    await open("?q=zzz");
    expect(card("Rejected")).toHaveTextContent("0");
    expect(screen.getByText(en.register.noMatches)).toBeInTheDocument();
  });

  it("the search filters the earlier confirmed duties too", async () => {
    const previous = [
      duty({ id: "p1", version: 1, clause_ref: "8.1", title: "Old start notice", status: "confirmed" }),
      duty({ id: "p2", version: 1, clause_ref: "2.1", title: "Old beta", status: "confirmed" }),
    ];
    await open("?q=2.1", register({ duties: mixed, previous_confirmed: previous }));
    const earlier = screen.getByRole("region", { name: en.register.previousTitle });
    const earlierRows = within(earlier).getAllByRole("row").slice(1);
    expect(earlierRows).toHaveLength(1);
    expect(earlierRows[0]).toHaveTextContent("Old beta");
  });

  it("says so when the search leaves no earlier confirmed duty", async () => {
    const previous = [duty({ id: "p1", version: 1, title: "Old start notice", status: "confirmed" })];
    await open("?q=zzz", register({ duties: mixed, previous_confirmed: previous }));
    const earlier = screen.getByRole("region", { name: en.register.previousTitle });
    expect(within(earlier).queryByRole("table")).toBeNull();
    expect(within(earlier).getByText(en.register.noMatches)).toBeInTheDocument();
  });

  it("choosing another contract drops the status and search of the one before", async () => {
    signedInAs("viewer");
    window.history.replaceState(null, "", "/projects/p1/contract?tab=register&status=rejected&q=2.1");
    onTestFinished(() => window.history.replaceState(null, "", "/"));
    vi.spyOn(noticesApi, "listContracts").mockResolvedValue([
      contract({ id: "c1", title: "Main works", is_main: true }),
      contract({ id: "c2", title: "Fit-out", is_main: false }),
    ]);
    vi.spyOn(noticesApi, "getContract").mockImplementation(async (id) => contract({ id }));
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register({ duties: mixed }));
    vi.spyOn(noticesApi, "listDocuments").mockResolvedValue([]);
    wrap(
      <SearchParamsContext.Provider
        value={new URLSearchParams("tab=register&status=rejected&q=2.1") as never}
      >
        <Suspense fallback={null}>
          <ProjectRegisterTab projectId="p1" />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
    const picker = await screen.findByLabelText(en.contract.picker);
    await userEvent.selectOptions(picker, "c2");
    const now = new URLSearchParams(window.location.search);
    expect(now.has("status")).toBe(false);
    expect(now.has("q")).toBe(false);
    expect(now.get("tab")).toBe("register");
  });
});
