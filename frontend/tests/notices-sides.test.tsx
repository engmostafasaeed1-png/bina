import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import RegisterPage from "@/app/[locale]/(portal)/contracts/[id]/register/page";
import ClockPage from "@/app/[locale]/(portal)/notices/[id]/page";
import DeadlinesPage from "@/app/[locale]/(portal)/notices/page";
import { ChecklistGaps } from "@/components/notices/ChecklistGaps";
import { DutyReview } from "@/components/notices/DutyReview";
import { EventCard } from "@/components/notices/EventReview";
import { ManualEvent } from "@/components/notices/ManualEvent";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import { formatDual } from "@/lib/hijri";
import {
  CLOCK_ERROR_CODES,
  DRAFT_ERROR_CODES,
  EVENT_ERROR_CODES,
  noticesApi,
  type ClockDetail,
  type ContractView,
  type DeadlineView,
  type DirectoryUser,
  type DutyView,
  type EventView,
  type LetterSummary,
  type RegisterView,
} from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/notices",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const READ_ONLY = entitlements({ status: "read_only", read_only: true });

function wrap(ui: React.ReactElement, locale: "en" | "ar" = "en", ent = entitlements()) {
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

const thenable = <T,>(value: T) =>
  Object.assign(Promise.resolve(value), { status: "fulfilled", value });

const duty = (over: Partial<DutyView> = {}): DutyView => ({
  id: "d1",
  register_id: "r1",
  version: 1,
  clause_ref: "20.2.1",
  title: "Notice of claim",
  kind: "notice_to_send",
  trigger_text: null,
  period_value: 28,
  period_unit: "calendar_days",
  month_calendar: null,
  immediate: false,
  awareness_rule: null,
  from_party: "Employer",
  to_party: "Contractor",
  consequence: null,
  source_role: "general_conditions",
  standard_only: false,
  standard_label: null,
  checklist_key: null,
  checklist_note: null,
  citations: [],
  legal_note: null,
  follow_on_refs: [],
  status: "confirmed",
  decided_by: "kc-ali",
  decided_at: "2027-01-01T00:00:00Z",
  reject_reason: null,
  owed_by: "us",
  owing_party: "employer",
  ...over,
});

const theirDuty = duty({
  id: "d9",
  clause_ref: "20.2.1",
  title: "Contractor's notice of claim",
  from_party: "Contractor",
  to_party: "Engineer",
  owed_by: "other_side",
  owing_party: "contractor",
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
    created_at: "2027-01-01T00:00:00Z",
  },
  duties: [duty(), theirDuty],
  previous_confirmed: [],
  unmatched_checklist: [],
  checklist_available: true,
  checklist_message: null,
  checklists_verified: true,
  read_for_role: "employer",
  project_role: "employer",
  ...over,
});

const contract: ContractView = {
  id: "c1",
  project_id: "p1",
  title: "Main works",
  form: "fidic_2017_red",
  governing_language: "en",
  governing_law: "SA",
  is_main: true,
  documents: [],
  has_general_conditions: true,
};

const users: DirectoryUser[] = [
  { user_id: "kc-ali", name: "Ali Hassan", email: "ali@example.com", roles: ["contracts_manager"] },
];

/** A deadline due `days` from 2027-03-10. */
const deadline = (days: number, over: Partial<DeadlineView> = {}): DeadlineView => {
  const due = new Date(Date.UTC(2027, 2, 10 + days)).toISOString().slice(0, 10);
  return {
    id: `k${days}`,
    contract_id: "c1",
    duty_id: "d1",
    clause_ref: "20.2.1",
    title: `Notice of claim ${days}`,
    kind: "notice_to_send",
    event_id: "e1",
    parent_clock_id: null,
    status: "running",
    start_date: "2027-03-03",
    start_reason: "Event date",
    due_date: due,
    owner_user_id: "kc-ali",
    days_left: days,
    urgency: days < 0 ? "overdue" : days <= 7 ? "le7" : days <= 14 ? "le14" : "later",
    due_dual_en: formatDual(due, "en"),
    due_dual_ar: formatDual(due, "ar"),
    explanation_en: `event 3 Mar 2027 + 28 calendar days = ${formatDual(due, "en")}`,
    explanation_ar: `الحدث 3 مارس 2027م + 28 يومًا تقويميًا = ${formatDual(due, "ar")}`,
    falls_on_non_working_day: false,
    failed_reminders: 0,
    owed_by: "us",
    ...over,
  };
};

/** The other side's running 20.2.1 clock, due 2027-03-31. */
const watching = (over: Partial<ClockDetail> = {}): ClockDetail => ({
  ...deadline(21, {
    id: "k1",
    duty_id: "d9",
    title: "Contractor's notice of claim",
    owed_by: "other_side",
  }),
  sent_on: null,
  signed_copy_document_id: null,
  withdraw_reason: null,
  created_by: "kc-ali",
  created_at: "2027-03-04T09:00:00Z",
  steps: [],
  history: [],
  timezone: "Asia/Riyadh",
  ...over,
});

const received = (late: number | null, over: Partial<ClockDetail> = {}): ClockDetail =>
  watching({
    status: "received",
    received_on: "2027-04-09",
    late_by_days: late,
    days_left: null,
    urgency: null,
    ...over,
  });

const letterSummary: LetterSummary = {
  id: "l1",
  contract_id: "c1",
  document_id: "doc9",
  title: "Contractor letter CON-NOC-3",
  reading_status: "done",
  error_code: null,
  event_count: 1,
  proposed_count: 0,
  created_at: "2027-04-09T09:00:00Z",
};

const event = (over: Partial<EventView> = {}): EventView => ({
  id: "e5",
  letter_id: "l1",
  contract_id: "c1",
  duty_id: "d9",
  duty_clause_ref: "20.2.1",
  kind: "other_side_notice",
  what: "The Contractor gave notice of a claim for the Level 3 suspension.",
  event_date: "2027-04-09",
  event_date_display: null,
  event_date_text: null,
  confidence: "high",
  citations: [],
  source: "ai",
  status: "proposed",
  decided_by: null,
  decided_at: null,
  dismiss_reason: null,
  created_at: "2027-04-09T09:00:00Z",
  ...over,
});

function renderRegister(view: RegisterView, locale: "en" | "ar" = "en") {
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(view);
  vi.spyOn(noticesApi, "listDocuments").mockResolvedValue([]);
  return wrap(
    <Suspense fallback={null}>
      <RegisterPage params={thenable({ id: "c1" })} />
    </Suspense>,
    locale,
  );
}

function mockClockPage(clock: ClockDetail) {
  vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
  vi.spyOn(noticesApi, "listEvents").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listDrafts").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listLetters").mockResolvedValue([
    letterSummary,
    { ...letterSummary, id: "l2", contract_id: "c2", title: "Other contract's letter" },
  ]);
  return vi.spyOn(noticesApi, "getClock").mockResolvedValue(clock);
}

function renderClockPage(locale: "en" | "ar" = "en", ent = entitlements()) {
  return wrap(
    <Suspense fallback={null}>
      <ClockPage params={thenable({ id: "k1" })} />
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

describe("register on both sides", () => {
  it("register shows owed by and read-for role", async () => {
    signedInAs("viewer");
    renderRegister(register());
    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Owed by" })).toBeVisible();
    const [ours, theirs] = within(table).getAllByRole("row").slice(1);
    expect(within(ours).getByTestId("owed-by")).toHaveTextContent("Us");
    expect(within(theirs).getByTestId("owed-by")).toHaveTextContent("Other side");
    // The kind reads from our side: we send ours, they must send theirs
    expect(within(ours).getByText(en.register.kinds.notice_to_send)).toBeVisible();
    expect(within(theirs).getByText(en.register.theirKinds.notice_to_send)).toBeVisible();
    expect(within(theirs).queryByText(en.register.kinds.notice_to_send)).toBeNull();
    expect(screen.getByTestId("read-for")).toHaveTextContent("Read for: Developer (employer)");
    expect(screen.queryByTestId("stale-role")).toBeNull();
  });

  it("register says owed by and the role in Arabic", async () => {
    signedInAs("viewer");
    renderRegister(
      register({ read_for_role: "employer_agent", project_role: "employer_agent" }),
      "ar",
    );
    const table = await screen.findByRole("table");
    const [ours, theirs] = within(table).getAllByRole("row").slice(1);
    expect(within(ours).getByTestId("owed-by")).toHaveTextContent("علينا");
    expect(within(theirs).getByTestId("owed-by")).toHaveTextContent("على الطرف الآخر");
    expect(within(theirs).getByText(ar.register.theirKinds.notice_to_send)).toBeVisible();
    expect(screen.getByTestId("read-for")).toHaveTextContent(
      "استشاري إدارة المشروع أو المهندس عن المطوّر",
    );
  });

  it("an unstated owing party is shown as treated as ours", async () => {
    signedInAs("viewer");
    renderRegister(register({ duties: [duty({ owing_party: null })] }));
    const cell = await screen.findByTestId("owed-by");
    expect(cell).toHaveTextContent("Us");
    expect(cell).toHaveTextContent("Not stated, treated as ours");
  });

  it("stale role notice and re-read button gated", async () => {
    signedInAs("contracts_manager");
    const start = vi
      .spyOn(noticesApi, "startRegister")
      .mockResolvedValue({ register_id: "r2", version: 2 });
    const view = renderRegister(
      register({ read_for_role: "contractor", project_role: "employer" }),
    );
    const notice = await screen.findByTestId("stale-role");
    expect(notice).toHaveTextContent(
      "This register was read for Contractor. The project is now set as Developer (employer). " +
        "Read the contract again to update it.",
    );
    await userEvent.click(within(notice).getByRole("button", { name: "Read the contract again" }));
    expect(start).toHaveBeenCalledWith("c1");
    view.unmount();

    vi.restoreAllMocks();
    signedInAs("viewer");
    renderRegister(register({ read_for_role: "contractor", project_role: "employer" }));
    const seen = await screen.findByTestId("stale-role");
    await waitFor(() => expect(screen.getByTestId("read-for")).toBeVisible());
    expect(within(seen).queryByRole("button")).toBeNull();
  });

  it("no read-for line or stale notice before any register", async () => {
    signedInAs("viewer");
    renderRegister(register({ register: null, duties: [], read_for_role: null }));
    await screen.findByText(en.register.never.title);
    expect(screen.queryByTestId("read-for")).toBeNull();
    expect(screen.queryByTestId("stale-role")).toBeNull();
  });

  it("duty review can correct who owes the duty", async () => {
    const confirm = vi
      .spyOn(noticesApi, "confirmDuty")
      .mockResolvedValue(duty({ status: "confirmed", owed_by: "other_side" }));
    wrap(<DutyReview duty={duty({ status: "proposed" })} onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.register.confirm }));
    const owed = screen.getByLabelText("Owed by");
    expect(owed).toHaveValue("us");
    await userEvent.selectOptions(owed, "other_side");
    await userEvent.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("d1", {
      period_value: 28,
      period_unit: "calendar_days",
      month_calendar: null,
      immediate: false,
      owed_by: "other_side",
    });
  });

  it("duty review leaves owed by out when unchanged", async () => {
    const confirm = vi.spyOn(noticesApi, "confirmDuty").mockResolvedValue(duty());
    wrap(<DutyReview duty={duty({ status: "proposed" })} onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.register.confirm }));
    await userEvent.click(screen.getByRole("button", { name: en.register.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("d1", {
      period_value: 28,
      period_unit: "calendar_days",
      month_calendar: null,
      immediate: false,
    });
  });

  it("checklist gaps say whose the item would be", () => {
    wrap(
      <ChecklistGaps
        gaps={[
          {
            key: "f17.14.7",
            clause_ref: "14.7",
            title: "Payment",
            kind: "reply_to_received",
            typical_period: "56 days",
            note: null,
            message: "Not found",
            owed_by: "us",
          },
        ]}
      />,
      "ar",
    );
    expect(screen.getByTestId("gap-owed-by")).toHaveTextContent("علينا");
  });
});

describe("deadlines on both sides", () => {
  // The first card's clock beside the list: the clock page's calls.
  beforeEach(() => {
    vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
    vi.spyOn(noticesApi, "listEvents").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDrafts").mockResolvedValue([]);
    vi.spyOn(noticesApi, "getClock").mockResolvedValue(watching());
  });

  it("deadlines split by side, theirs hidden when empty", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const theirsOverdue = deadline(-3, { id: "t1", duty_id: "d9", owed_by: "other_side" });
    const theirsReceived = deadline(-10, {
      id: "t2",
      duty_id: "d9",
      owed_by: "other_side",
      status: "received",
      received_on: "2027-03-05",
      late_by_days: 5,
      days_left: null,
      urgency: null,
    });
    const list = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockResolvedValue([deadline(3), theirsOverdue, theirsReceived]);
    const view = wrap(<DeadlinesPage />);

    const ours = await screen.findByTestId("deadline-list");
    expect(screen.getByRole("heading", { name: "Our deadlines" })).toBeVisible();
    expect(
      within(ours)
        .getAllByRole("listitem")
        .map((r) => r.dataset.testid),
    ).toEqual(["deadline-k3"]);
    const theirs = screen.getByTestId("watching");
    expect(within(theirs).getByRole("heading", { name: "Watching the other side" })).toBeVisible();
    const overdue = within(theirs).getByTestId("deadline-t1");
    expect(within(overdue).getByTestId("days-left")).toHaveTextContent(
      "Their period ended 3 days ago. No notice recorded.",
    );
    expect(within(overdue).queryByTestId("hazard-edge")).toBeNull();
    const got = within(theirs).getByTestId("deadline-t2");
    expect(got).toHaveTextContent("Received 5 days after the period ended.");
    expect(got).toHaveTextContent("Check this with your contracts team.");
    expect(within(got).queryByTestId("urgency")).toBeNull();
    expect(list).toHaveBeenCalledTimes(1);
    view.unmount();

    vi.mocked(noticesApi.listDeadlines).mockResolvedValue([deadline(3)]);
    wrap(<DeadlinesPage />);
    await screen.findByTestId("deadline-list");
    expect(screen.queryByTestId("watching")).toBeNull();
    expect(screen.queryByText("Watching the other side")).toBeNull();
  });

  it("their period ended text is plural-safe in Arabic", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(-1, { id: "t1", owed_by: "other_side" }),
      deadline(-2, { id: "t2", owed_by: "other_side" }),
      deadline(-11, { id: "t3", owed_by: "other_side" }),
    ]);
    wrap(<DeadlinesPage />, "ar");
    const days = async (id: string) =>
      within(await screen.findByTestId(id)).getByTestId("days-left").textContent;
    expect(await days("deadline-t1")).toContain("1");
    expect(await days("deadline-t2")).toContain("2");
    expect(await days("deadline-t3")).toContain("11");
    expect(await days("deadline-t3")).toContain("لم يُسجَّل إشعار");
  });
});

describe("watching clock page", () => {
  it("watching clock has no send or draft actions", async () => {
    signedInAs("contracts_manager");
    mockClockPage(watching());
    renderClockPage();
    await screen.findByRole("button", { name: "Record their notice" });
    expect(screen.queryByRole("button", { name: en.clock.actions.markSent })).toBeNull();
    expect(screen.queryByRole("tab", { name: en.clock.tabs.draft })).toBeNull();
    expect(screen.getByTestId("watching-note")).toBeVisible();
    expect(screen.getByTestId("general")).toHaveTextContent(
      `${en.clock.general.kind}: ${en.clock.theirKinds.notice_to_send}`,
    );
    expect(noticesApi.listDrafts).not.toHaveBeenCalled();
  });

  it("record their notice stays open on a read-only licence", async () => {
    signedInAs("contracts_manager");
    mockClockPage(watching());
    renderClockPage("en", READ_ONLY);
    expect(await screen.findByRole("button", { name: "Record their notice" })).toBeVisible();
    expect(screen.queryByRole("button", { name: en.clock.actions.withdraw })).toBeNull();
  });

  it("a viewer cannot record their notice", async () => {
    signedInAs("viewer");
    mockClockPage(watching());
    renderClockPage();
    await screen.findByText(en.clock.readOnly);
    expect(screen.queryByRole("button", { name: "Record their notice" })).toBeNull();
  });

  it("record their notice posts date and shows late text en and ar", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2027, 3, 20, 10, 0, 0));
    signedInAs("contracts_manager");
    const get = mockClockPage(watching());
    const mark = vi
      .spyOn(noticesApi, "markReceived")
      .mockResolvedValue({ clock: received(9), follow_ons: [] });
    const view = renderClockPage();
    await userEvent.click(await screen.findByRole("button", { name: "Record their notice" }));

    const date = screen.getByLabelText("Date received");
    const submit = screen.getByRole("button", { name: "Record the notice" });
    expect(submit).toBeDisabled();
    await userEvent.type(date, "2027-04-21"); // tomorrow
    expect(screen.getByText(en.clock.received.future)).toBeVisible();
    expect(submit).toBeDisabled();
    await userEvent.clear(date);
    await userEvent.type(date, "2027-04-09");
    const letter = await screen.findByLabelText("Letter it came in (optional)");
    expect(within(letter).queryByRole("option", { name: "Other contract's letter" })).toBeNull();
    await userEvent.selectOptions(letter, "l1");
    get.mockResolvedValue(received(9));
    await userEvent.click(submit);

    expect(mark).toHaveBeenCalledWith("k1", "2027-04-09", "l1");
    const late = await screen.findByTestId("lateness");
    expect(late).toHaveTextContent("Received 9 days after the period ended.");
    expect(late).toHaveTextContent("Check this with your contracts team.");
    expect(screen.queryByRole("button", { name: "Record their notice" })).toBeNull();
    view.unmount();

    mockClockPage(received(9));
    renderClockPage("ar");
    const lateAr = await screen.findByTestId("lateness");
    expect(lateAr).toHaveTextContent("9");
    expect(lateAr).toHaveTextContent("بعد انتهاء المهلة");
    expect(lateAr).toHaveTextContent("راجِع ذلك مع فريق العقود.");
  });

  it("record their notice without a letter sends none", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2027, 3, 20, 10, 0, 0));
    signedInAs("contracts_manager");
    mockClockPage(watching());
    const mark = vi
      .spyOn(noticesApi, "markReceived")
      .mockResolvedValue({ clock: received(-3), follow_ons: [] });
    renderClockPage();
    await userEvent.click(await screen.findByRole("button", { name: "Record their notice" }));
    await userEvent.type(screen.getByLabelText("Date received"), "2027-03-28");
    await userEvent.click(screen.getByRole("button", { name: "Record the notice" }));
    expect(mark).toHaveBeenCalledWith("k1", "2027-03-28", null);
  });

  it("before and on the last day", async () => {
    signedInAs("viewer");
    mockClockPage(received(-3));
    const view = renderClockPage();
    expect(await screen.findByTestId("lateness")).toHaveTextContent(
      "Received 3 days before the period ended.",
    );
    view.unmount();
    mockClockPage(received(-1));
    const one = renderClockPage();
    expect(await screen.findByTestId("lateness")).toHaveTextContent(
      "Received 1 day before the period ended.",
    );
    one.unmount();
    mockClockPage(received(0));
    renderClockPage("ar");
    expect(await screen.findByTestId("lateness")).toHaveTextContent(ar.clock.lateness.lastDay);
  });

  it("unknown lateness text", async () => {
    signedInAs("viewer");
    const noStart = received(null, {
      start_date: null,
      due_date: null,
      due_dual_en: null,
      due_dual_ar: null,
      explanation_en: null,
      explanation_ar: null,
      falls_on_non_working_day: null,
      start_reason: "No start date known",
      start_reason_code: { code: "no_start" },
    });
    mockClockPage(noStart);
    const view = renderClockPage();
    const late = await screen.findByTestId("lateness");
    expect(late).toHaveTextContent("No start date: lateness cannot be worked out.");
    expect(late).toHaveTextContent("Check this with your contracts team.");
    expect(screen.getByTestId("start-reason")).toHaveTextContent(en.clock.reasons.no_start);
    view.unmount();

    mockClockPage(noStart);
    renderClockPage("ar");
    expect(await screen.findByTestId("lateness")).toHaveTextContent(ar.clock.lateness.unknown);
    expect(screen.getByTestId("start-reason")).toHaveTextContent(ar.clock.reasons.no_start);
  });

  it("a received follow-on start reason is said in the user's language", async () => {
    signedInAs("viewer");
    mockClockPage(
      watching({
        start_reason: "Their notice under 20.2.1 received",
        start_reason_code: { code: "received_follow_on", clause_ref: "20.2.1" },
      }),
    );
    renderClockPage("ar");
    expect(await screen.findByTestId("start-reason")).toHaveTextContent("20.2.1");
    expect(screen.getByTestId("start-reason")).not.toHaveTextContent("received");
  });
});

describe("their notices in events", () => {
  it("their notice label", () => {
    const view = wrap(<EventCard event={event()} canDecide={false} onDecided={vi.fn()} />);
    expect(screen.getByText("Their notice")).toBeVisible();
    expect(screen.queryByText(en.events.replyNeeded)).toBeNull();
    view.unmount();
    wrap(<EventCard event={event()} canDecide={false} onDecided={vi.fn()} />, "ar");
    expect(screen.getByText("إشعار من الطرف الآخر")).toBeVisible();
  });

  it("confirming their notice needs no start date and offers only their notice duties", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(
      register({
        duties: [
          duty(),
          theirDuty,
          duty({
            id: "d8",
            owed_by: "other_side",
            kind: "reply_to_received",
            clause_ref: "3.7.3",
            title: "Their reply",
          }),
        ],
      }),
    );
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    const confirm = vi
      .spyOn(noticesApi, "confirmEvent")
      .mockResolvedValue({ ...received(null), start_date: null, due_date: null });
    const onDecided = vi.fn();
    wrap(
      <EventCard
        event={event({ duty_id: null, duty_clause_ref: null })}
        canDecide
        onDecided={onDecided}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    const select = await screen.findByLabelText(en.events.form.duty);
    const options = within(select)
      .getAllByRole("option")
      .map((o) => o.getAttribute("value"));
    expect(options).toEqual(["", "d9"]);
    await userEvent.selectOptions(select, "d9");
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    await userEvent.click(screen.getByRole("button", { name: "Record the notice" }));
    expect(confirm).toHaveBeenCalledWith("e5", {
      owner_user_id: "kc-ali",
      start_date: null,
      duty_id: "d9",
    });
    await waitFor(() =>
      expect(onDecided).toHaveBeenCalledWith(
        expect.objectContaining({ status: "confirmed", duty_id: "d9" }),
        expect.objectContaining({ status: "received" }),
      ),
    );
  });

  it("a recorded notice of theirs shows its lateness, not a started clock", () => {
    wrap(
      <EventCard
        event={event({ status: "confirmed" })}
        canDecide={false}
        onDecided={vi.fn()}
        clock={{ ...received(null), start_date: null, due_date: null }}
      />,
    );
    expect(screen.getByTestId("notice-recorded")).toHaveTextContent("Their notice was recorded.");
    expect(screen.getByTestId("lateness")).toHaveTextContent(
      "No start date: lateness cannot be worked out.",
    );
    expect(screen.queryByTestId("clock-started")).toBeNull();
  });

  it("the manual event can be their notice, only on their notice duties", async () => {
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(
      register({
        duties: [
          duty(),
          theirDuty,
          duty({
            id: "d8",
            owed_by: "other_side",
            kind: "reply_to_received",
            clause_ref: "3.7.3",
            title: "Their reply",
          }),
        ],
      }),
    );
    const add = vi.spyOn(noticesApi, "addEvent").mockResolvedValue(event({ source: "manual" }));
    wrap(<ManualEvent contracts={[contract]} onCreated={vi.fn()} />);
    const select = await screen.findByLabelText(en.events.manual.duty);
    await screen.findByRole("option", { name: /Contractor's notice of claim/ });
    await userEvent.selectOptions(select, "d1");
    expect(screen.queryByLabelText("This letter is their notice")).toBeNull();
    await userEvent.selectOptions(select, "d8");
    expect(screen.queryByLabelText("This letter is their notice")).toBeNull();
    await userEvent.selectOptions(select, "d9");
    await userEvent.click(screen.getByLabelText("This letter is their notice"));
    await userEvent.type(screen.getByLabelText(en.events.manual.what), "Their notice arrived.");
    await userEvent.type(screen.getByLabelText(en.events.manual.date), "2027-04-09");
    await userEvent.click(screen.getByRole("button", { name: en.events.manual.submit }));
    expect(add).toHaveBeenCalledWith("c1", {
      duty_id: "d9",
      what: "Their notice arrived.",
      event_date: "2027-04-09",
      as_their_notice: true,
    });
  });
});

// --- Final fix wave: pickers and the received date ---------------------------------------

/** The two halves of an F2 pair: our 20.2.1 and theirs, same clause and title (ruling F2). */
const ourHalf = duty({ id: "d1", owing_party: "either" });
const theirHalf = duty({ id: "d2", owed_by: "other_side", owing_party: "either" });

describe("final fix wave", () => {
  it("duty pickers say whose each half of an F2 pair is, in English and Arabic", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(
      register({ duties: [ourHalf, theirHalf] }),
    );
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    const trigger = event({ kind: "trigger", duty_id: null, duty_clause_ref: null });
    const names = async (label: string) =>
      within(await screen.findByLabelText(label))
        .getAllByRole("option")
        .slice(1)
        .map((o) => o.textContent);

    const view = wrap(<EventCard event={trigger} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    await screen.findByRole("option", { name: /\(Us\)/ });
    expect(await names(en.events.form.duty)).toEqual([
      "20.2.1 — Notice of claim (Us)",
      "20.2.1 — Notice of claim (Other side)",
    ]);
    view.unmount();

    const arView = wrap(<EventCard event={trigger} canDecide onDecided={vi.fn()} />, "ar");
    await userEvent.click(screen.getByRole("button", { name: ar.events.confirm }));
    await screen.findByRole("option", { name: /علينا/ });
    expect(await names(ar.events.form.duty)).toEqual([
      "20.2.1 — Notice of claim (علينا)",
      "20.2.1 — Notice of claim (على الطرف الآخر)",
    ]);
    arView.unmount();

    wrap(<ManualEvent contracts={[contract]} onCreated={vi.fn()} />);
    await screen.findByRole("option", { name: /\(Other side\)/ });
    expect(await names(en.events.manual.duty)).toEqual([
      "20.2.1 — Notice of claim (Us)",
      "20.2.1 — Notice of claim (Other side)",
    ]);
  });

  it("their notice with no date asks for the date it was received", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    const confirm = vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(received(null));
    wrap(<EventCard event={event({ event_date: null })} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    const date = screen.getByLabelText(en.events.form.receivedOn);
    expect(date).toBeRequired();
    const submit = screen.getByRole("button", { name: "Record the notice" });
    expect(submit).toBeDisabled();
    expect(screen.getByText(en.events.form.receivedOnRequired)).toBeVisible();

    expect(date).toHaveAttribute("max");
    await userEvent.type(date, "2026-01-09"); // a past day (the field stops at today)
    await userEvent.click(submit);
    expect(confirm).toHaveBeenCalledWith("e5", {
      owner_user_id: "kc-ali",
      start_date: null,
      duty_id: null,
      received_on: "2026-01-09",
    });
  });

  it("a dated notice of theirs shows no received date field", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    await screen.findByLabelText(en.events.form.owner);
    expect(screen.queryByLabelText(en.events.form.receivedOn)).toBeNull();
  });

  it("the clock picker tells two of their periods apart and sends the one chosen", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const running = deadline(21, {
      id: "k1",
      duty_id: "d9",
      owed_by: "other_side",
      start_date: "2027-03-03",
      letter_title: "Contractor letter CON-NOC-3",
    });
    // A proposed follow-on can receive their notice too (ruling FW-R2).
    const proposed = deadline(21, {
      id: "k2",
      duty_id: "d9",
      owed_by: "other_side",
      status: "proposed",
      start_date: "2027-03-03",
      letter_title: null,
    });
    const ours = deadline(21, { id: "k3", duty_id: "d9", owed_by: "us" });
    const list = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockResolvedValue([running, proposed, ours, deadline(3, { id: "k4", status: "sent" })]);
    const confirm = vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(received(2));
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    const picker = await screen.findByLabelText(en.events.form.clock);
    expect(list).toHaveBeenCalledWith("other_side");
    const options = within(picker).getAllByRole("option").slice(1);
    expect(options.map((o) => o.getAttribute("value"))).toEqual(["k1", "k2"]);
    const [first, second] = options.map((o) => o.textContent ?? "");
    const start = formatDual("2027-03-03", "en");
    expect(first).toContain(start);
    expect(first).toContain("Contractor letter CON-NOC-3");
    expect(second).toContain(start);
    expect(first).not.toEqual(second);

    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    const submit = screen.getByRole("button", { name: "Record the notice" });
    expect(submit).toBeDisabled();
    await userEvent.selectOptions(picker, "k2");
    expect(submit).toBeEnabled();
    await userEvent.click(submit);
    expect(confirm).toHaveBeenCalledWith("e5", {
      owner_user_id: "kc-ali",
      start_date: null,
      duty_id: null,
      clock_id: "k2",
    });
  });

  it("two periods with the same start and no letter still read differently", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const twin = (id: string) =>
      deadline(21, { id, duty_id: "d9", owed_by: "other_side", letter_title: null });
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([twin("k1"), twin("k2")]);
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    const picker = await screen.findByLabelText(en.events.form.clock);
    const [a, b] = within(picker)
      .getAllByRole("option")
      .slice(1)
      .map((o) => o.textContent);
    expect(a).not.toEqual(b);
  });

  it("a failed read of their periods shows an error with a retry, not a dead end", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const two = [
      deadline(21, { id: "k1", duty_id: "d9", owed_by: "other_side" }),
      deadline(22, { id: "k2", duty_id: "d9", owed_by: "other_side" }),
    ];
    const list = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValue(two);
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    expect(await screen.findByText(en.events.form.clocksUnavailable)).toBeVisible();
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    expect(screen.getByRole("button", { name: "Record the notice" })).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: en.events.form.retry }));
    expect(await screen.findByLabelText(en.events.form.clock)).toBeVisible();
    expect(list).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(en.events.form.clocksUnavailable)).toBeNull();
  });

  it("clock_required from the API reloads their periods so one can be chosen", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const two = [
      deadline(21, { id: "k1", duty_id: "d9", owed_by: "other_side" }),
      deadline(22, { id: "k2", duty_id: "d9", owed_by: "other_side" }),
    ];
    // Read before a second period was added: none, so the form sends no clock_id.
    const list = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockResolvedValueOnce([])
      .mockResolvedValue(two);
    vi.spyOn(noticesApi, "confirmEvent").mockRejectedValue(
      new ApiError(422, "Several clocks.", "clock_required"),
    );
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    await userEvent.click(screen.getByRole("button", { name: "Record the notice" }));
    expect(await screen.findByLabelText(en.events.form.clock)).toBeVisible();
    expect(list).toHaveBeenCalledTimes(2);
  });
});

// --- Wording ---------------------------------------------------------------------------------

/** Every message key this plan adds (Plan 04b, Task 8). */
const NEW_KEYS = [
  "register.columns.owedBy",
  "register.owedBy.us",
  "register.owedBy.other_side",
  "register.owedBy.notStated",
  "register.readFor",
  "register.staleRole",
  "register.staleRoleRead",
  "register.form.owedBy",
  "register.gaps.owedBy",
  "deadlines.ours",
  "deadlines.theirs",
  "deadlines.theirsHint",
  "deadlines.theirsReceived",
  "deadlines.theirPeriodEnded",
  "deadlines.periodEnded",
  "deadlines.noStart",
  "deadlines.receivedOn",
  "clock.statuses.received",
  "clock.watching",
  "clock.actions.recordReceived",
  "clock.received.legend",
  "clock.received.receivedOn",
  "clock.received.required",
  "clock.received.future",
  "clock.received.letter",
  "clock.received.noLetter",
  "clock.received.submit",
  "clock.received.recorded",
  "clock.received.followOns",
  "clock.lateness.after",
  "clock.lateness.before",
  "clock.lateness.lastDay",
  "clock.lateness.unknown",
  "clock.lateness.check",
  "clock.general.receivedOn",
  "clock.general.noStart",
  "clock.history.actions.received",
  "clock.history.receivedOn",
  "clock.errors.not_our_notice",
  "clock.errors.not_their_notice",
  "clock.reasons.watching",
  "clock.reasons.no_start",
  "clock.reasons.received_follow_on",
  "draft.watching",
  "draft.errors.not_our_notice",
  "events.kinds.other_side_notice",
  "events.form.theirLegend",
  "events.form.theirStart",
  "events.form.theirStartHint",
  "events.form.clock",
  "events.form.chooseClock",
  "events.theirSubmit",
  "events.noticeRecorded",
  "events.manual.asTheirNotice",
  "events.errors.clock_required",
  "events.errors.invalid_clock",
  "events.errors.received_in_future",
  "events.errors.received_on_required",
  "events.errors.invalid_letter",
  "events.form.dutyOption",
  "events.form.clockOption",
  "events.form.clockOptionLetter",
  "events.form.clockNoStart",
  "events.form.clocksUnavailable",
  "events.form.receivedOn",
  "events.form.receivedOnRequired",
];

function lookup(messages: unknown, path: string): unknown {
  return path
    .split(".")
    .reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], messages);
}

describe("wording", () => {
  it("forbidden verdict words absent from new strings", () => {
    for (const [name, messages] of [
      ["en", en],
      ["ar", ar],
    ] as const) {
      for (const key of NEW_KEYS) {
        const text = lookup(messages, key);
        expect(typeof text, `${name} ${key}`).toBe("string");
        expect(text as string, `${name} ${key}`).not.toMatch(/time-barred|invalid|سقط|باطل|Bina/i);
      }
    }
  });

  it("new user-facing text names the product ProjectPulse 3D AI", () => {
    expect(lookup(en, "clock.watching")).toContain("ProjectPulse 3D AI");
    expect(lookup(ar, "clock.watching")).toContain("ProjectPulse 3D AI");
  });

  it("every plural form keeps its number", () => {
    for (const messages of [en, ar]) {
      for (const key of NEW_KEYS) {
        const text = lookup(messages, key) as string;
        if (!text.includes(", plural,")) continue;
        const forms = [...text.matchAll(/(?:zero|one|two|few|many|other) \{([^{}]*)\}/g)];
        expect(forms.length, key).toBeGreaterThan(0);
        for (const [, form] of forms) expect(form, key).toContain("#");
      }
    }
  });

  it("every listed error code has English and Arabic text", () => {
    const sections = [
      ["clock.errors", CLOCK_ERROR_CODES],
      ["draft.errors", DRAFT_ERROR_CODES],
      ["events.errors", EVENT_ERROR_CODES],
    ] as const;
    for (const [section, codes] of sections) {
      for (const code of codes) {
        expect(typeof lookup(en, `${section}.${code}`), `en ${section}.${code}`).toBe("string");
        expect(typeof lookup(ar, `${section}.${code}`), `ar ${section}.${code}`).toBe("string");
      }
    }
    const all: readonly string[] = [
      ...CLOCK_ERROR_CODES,
      ...DRAFT_ERROR_CODES,
      ...EVENT_ERROR_CODES,
    ];
    for (const code of [
      "not_our_notice",
      "not_their_notice",
      "not_their_duty",
      "received_in_future",
      "invalid_letter",
      "clock_required",
      "invalid_clock",
      "received_on_required",
    ]) {
      expect(all, code).toContain(code);
    }
    expect(CLOCK_ERROR_CODES).toContain("not_our_notice");
    expect(CLOCK_ERROR_CODES).toContain("not_their_notice");
    expect(DRAFT_ERROR_CODES).toContain("not_our_notice");
  });
});
