import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense, useEffect, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ClockPage from "@/app/[locale]/(portal)/notices/[id]/page";
import DeadlinesPage from "@/app/[locale]/(portal)/notices/page";
import ProjectDeadlinesPage from "@/app/[locale]/(portal)/projects/[id]/deadlines/page";
import { hasHazardEdge } from "@/components/notices/DeadlineList";
import { dueBand, summariseDeadlines } from "@/lib/summaries/deadlines";
import { localToday } from "@/components/notices/MarkSentDialog";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import { formatDual } from "@/lib/hijri";
import {
  noticesApi,
  type ClockDetail,
  type ContractView,
  type DeadlineView,
  type DirectoryUser,
  type DraftView,
  type DutyView,
  type EventView,
  type RegisterView,
} from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { FULL_LICENCE, withEntitlements } from "./helpers/entitlements";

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

const thenable = <T,>(value: T) =>
  Object.assign(Promise.resolve(value), { status: "fulfilled", value });

const urgencyOf = (days: number): DeadlineView["urgency"] =>
  days < 0 ? "overdue" : days <= 7 ? "le7" : days <= 14 ? "le14" : "later";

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
    urgency: urgencyOf(days),
    due_dual_en: formatDual(due, "en"),
    due_dual_ar: formatDual(due, "ar"),
    explanation_en: `event 3 Mar 2027 + 28 calendar days = ${formatDual(due, "en")}`,
    explanation_ar: `الحدث 3 مارس 2027م + 28 يومًا تقويميًا = ${formatDual(due, "ar")}`,
    falls_on_non_working_day: false,
    ...over,
  };
};

const detail = (over: Partial<ClockDetail> = {}): ClockDetail => ({
  ...deadline(20, { id: "k1", title: "Notice of claim" }),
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

const users: DirectoryUser[] = [
  { user_id: "kc-ali", name: "Ali Hassan", email: "ali@example.com", roles: ["contracts_manager"] },
  { user_id: "kc-sara", name: "Sara Noor", email: "sara@example.com", roles: ["project_user"] },
];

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

const duty: DutyView = {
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
  from_party: "Contractor",
  to_party: "Engineer",
  consequence: "The claim is time-barred.",
  source_role: "general_conditions",
  standard_only: false,
  standard_label: null,
  checklist_key: null,
  checklist_note: null,
  citations: [
    {
      document_id: "gc",
      document_title: "General Conditions",
      start_page: 88,
      end_page: 88,
      cited_text: "The Contractor shall give notice within 28 days.",
    },
  ],
  legal_note: null,
  follow_on_refs: ["20.2.4"],
  status: "confirmed",
  decided_by: "kc-ali",
  decided_at: "2027-01-01T00:00:00Z",
  reject_reason: null,
};

const register: RegisterView = {
  contract_id: "c1",
  register: null,
  duties: [duty],
  previous_confirmed: [],
  unmatched_checklist: [],
  checklist_available: true,
  checklist_message: null,
  checklists_verified: true,
};

const event: EventView = {
  id: "e1",
  letter_id: "l1",
  contract_id: "c1",
  duty_id: "d1",
  duty_clause_ref: "20.2.1",
  kind: "trigger",
  what: "The Engineer instructed a suspension of Level 3.",
  event_date: "2027-03-03",
  event_date_display: null,
  event_date_text: null,
  confidence: "high",
  citations: [
    {
      document_id: "doc9",
      document_title: "Letter 7",
      start_page: 1,
      end_page: 1,
      cited_text: "We instruct you to suspend all works on Level 3.",
    },
  ],
  source: "ai",
  status: "confirmed",
  decided_by: "kc-ali",
  decided_at: "2027-03-04T09:00:00Z",
  dismiss_reason: null,
  created_at: "2027-03-04T09:00:00Z",
};

const draft = (over: Partial<DraftView> = {}): DraftView => ({
  id: "dr1",
  clock_id: "k1",
  language: "en",
  version: 1,
  status: "ready",
  error_code: null,
  reference: "BIN-001",
  addressee: "The Engineer",
  subject: "Notice of claim under 20.2.1",
  body: "We give notice under Sub-Clause 20.2.1.\n\nRegards",
  clause_ref: "20.2.1",
  clause_title: "Notice of claim",
  citations: [],
  model: "fake",
  ai_provider: null,
  ai_verification: null,
  created_by: "kc-ali",
  created_at: "2027-03-05T09:00:00Z",
  sent: false,
  ...over,
});

/** Mocks every call the clock page makes; returns the getClock spy. */
function mockClockPage(clock: ClockDetail, drafts: DraftView[] = []) {
  vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register);
  vi.spyOn(noticesApi, "listEvents").mockResolvedValue([event]);
  vi.spyOn(noticesApi, "listDrafts").mockResolvedValue(drafts);
  return vi.spyOn(noticesApi, "getClock").mockResolvedValue(clock);
}

function renderClockPage(locale: "en" | "ar" = "en") {
  return wrap(
    <Suspense fallback={null}>
      <ClockPage params={thenable({ id: "k1" })} />
    </Suspense>,
    locale,
  );
}

/**
 * The clock shown beside the list (the first card's, or the chosen one's): the clock page's
 * calls, the clock answered from what the list gave. Returns the getClock spy.
 */
function mockDetailsFromList() {
  vi.spyOn(noticesApi, "getContract").mockResolvedValue(contract);
  vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register);
  vi.spyOn(noticesApi, "listEvents").mockResolvedValue([event]);
  vi.spyOn(noticesApi, "listDrafts").mockResolvedValue([]);
  return vi.spyOn(noticesApi, "getClock").mockImplementation(async (id) => {
    // the list's mocked answer, read without counting as a call
    const list = noticesApi.listDeadlines;
    const listed: DeadlineView[] = vi.isMockFunction(list)
      ? await (list.getMockImplementation()?.() ?? [])
      : [];
    return detail({ ...listed.find((d) => d.id === id), id });
  });
}

const detailPane = () => screen.findByTestId("deadline-detail");

async function openTab(name: string) {
  await userEvent.click(await screen.findByRole("tab", { name }));
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("deadlines home", () => {
  beforeEach(() => {
    mockDetailsFromList();
  });

  it("deadlines sorted and labelled with words", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(20),
      deadline(-2),
      deadline(10, { falls_on_non_working_day: true }),
      deadline(3),
      deadline(0),
    ]);
    wrap(<DeadlinesPage />);

    const list = await screen.findByTestId("deadline-list");
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => r.dataset.testid)).toEqual([
      "deadline-k-2",
      "deadline-k0",
      "deadline-k3",
      "deadline-k10",
      "deadline-k20",
    ]);
    const words = (row: HTMLElement) => [
      within(row).getByTestId("urgency").textContent,
      within(row).getByTestId("days-left").textContent,
    ];
    expect(words(rows[0])).toEqual(["⛔Overdue", "Overdue by 2 days"]);
    expect(words(rows[1])).toEqual(["⚠Due within 7 days", "Due today"]);
    expect(words(rows[2])).toEqual(["⚠Due within 7 days", "3 days left"]);
    expect(words(rows[3])).toEqual(["⏳Due within 14 days", "10 days left"]);
    expect(words(rows[4])).toEqual(["○More than 14 days", "20 days left"]);
    // Both calendars, the warning and the owner's name.
    expect(rows[2]).toHaveTextContent(formatDual("2027-03-13", "en"));
    expect(rows[2]).toHaveTextContent(/13 Mar 2027 \(\d+ \S+ 1448\)/);
    await waitFor(() => expect(rows[2]).toHaveTextContent("Owner: Ali Hassan"));
    // The stored calculation: on the General tab of the clock beside the list (the first).
    expect(within(await detailPane()).getByTestId("calculation")).toHaveTextContent(
      "event 3 Mar 2027 + 28 calendar days",
    );
    expect(within(rows[3]).getByTestId("non-working-day")).toHaveTextContent(
      en.deadlines.nonWorkingDay,
    );
    expect(within(rows[2]).queryByTestId("non-working-day")).toBeNull();
    expect(within(rows[0]).getByRole("link")).toHaveAttribute("href", "/notices/k-2");
  });

  it("lists the deadlines as cards in the labelled region, the first clock beside them", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([deadline(20), deadline(3)]);
    const get = vi.mocked(noticesApi.getClock);
    wrap(<DeadlinesPage />);
    const region = await screen.findByRole("region", { name: en.deadlines.title });
    const cards = within(region).getAllByRole("link");
    expect(cards.map((c) => c.getAttribute("href"))).toEqual(["/notices/k3", "/notices/k20"]);
    // shown by default: looks chosen on wide screens, but is not current
    expect(cards[0]).not.toHaveAttribute("aria-current");
    expect(cards[0]).toHaveClass("lg:border-lapis");
    expect(cards[1]).not.toHaveAttribute("aria-current");
    // the clock page's header, actions and tabs, beside the list
    const pane = await detailPane();
    expect(within(pane).getByRole("heading", { level: 2 })).toHaveTextContent(
      "20.2.1 Notice of claim 3",
    );
    expect(within(pane).getByTestId("clock-status")).toHaveTextContent(en.clock.statuses.running);
    expect(within(pane).getByText(en.clock.readOnly)).toBeVisible();
    for (const tab of [en.clock.tabs.general, en.clock.tabs.evidence, en.clock.tabs.history]) {
      expect(within(pane).getByRole("tab", { name: tab })).toBeInTheDocument();
    }
    const general = within(pane).getByTestId("general");
    for (const label of [en.clock.general.duty, en.clock.general.start, en.clock.general.due]) {
      expect(general).toHaveTextContent(label);
    }
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.deadlines.title);
    await act(async () => void (await new Promise((r) => setTimeout(r, 50))));
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("k3");
  });

  it("the search box filters the cards", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(3),
      deadline(20, { title: "Fully detailed claim" }),
    ]);
    wrap(<DeadlinesPage />);
    const region = await screen.findByRole("region", { name: en.deadlines.title });
    const box = within(region).getByRole("searchbox", { name: en.deadlines.find });
    await userEvent.type(box, "fully DETAILED");
    expect(
      within(region)
        .getAllByRole("link")
        .map((c) => c.getAttribute("href")),
    ).toEqual(["/notices/k20?q=fully+DETAILED"]);
    // the urgency's words count too
    await userEvent.clear(box);
    await userEvent.type(box, en.deadlines.urgency.le7);
    expect(
      within(region)
        .getAllByRole("link")
        .map((c) => c.getAttribute("href")),
    ).toEqual([
      `/notices/k3?q=${encodeURIComponent(en.deadlines.urgency.le7).replace(/%20/g, "+")}`,
    ]);
    await userEvent.clear(box);
    await userEvent.type(box, "no such words");
    expect(within(region).queryAllByRole("link")).toHaveLength(0);
    expect(within(region).getByText(en.listDetail.noMatches)).toBeVisible();
  });

  it("an empty list shows the empty state and asks for no clock", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([]);
    wrap(<DeadlinesPage />);
    expect(await screen.findByRole("heading", { name: en.deadlines.empty })).toBeVisible();
    expect(noticesApi.getClock).not.toHaveBeenCalled();
  });

  it("a clock's address shows the list and that clock together", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(3),
      deadline(20, { id: "k1", title: "Notice of claim" }),
    ]);
    const get = vi.mocked(noticesApi.getClock);
    renderClockPage();
    const region = await screen.findByRole("region", { name: en.deadlines.title });
    await waitFor(() =>
      expect(within(region).getByRole("link", { current: true })).toHaveAttribute(
        "href",
        "/notices/k1",
      ),
    );
    const pane = await detailPane();
    expect(within(pane).getByRole("heading", { level: 2 })).toHaveTextContent(
      "20.2.1 Notice of claim",
    );
    expect(screen.getByRole("link", { name: en.clock.backToDeadlines })).toHaveAttribute(
      "href",
      "/notices",
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("k1");
  });

  it("a project's Deadlines selects with ?clock= and keeps the user in the project", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    const list = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockResolvedValue([deadline(3, { project_id: "p1" }), deadline(20, { project_id: "p1" })]);
    const get = vi.mocked(noticesApi.getClock);
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams("clock=k20") as never}>
        <PmoProjectContext.Provider
          value={{
            project: {
              id: "p1",
              name: "Tower A",
              code: "TA",
              contract_role: "contractor",
              created_at: "2026-01-01T00:00:00Z",
            },
            setProject: () => {},
            error: null,
          }}
        >
          <ProjectDeadlinesPage params={thenable({ id: "p1" })} />
        </PmoProjectContext.Provider>
      </SearchParamsContext.Provider>,
    );
    const region = await screen.findByRole("region", { name: en.deadlines.title });
    const cards = within(region).getAllByRole("link");
    expect(cards.map((c) => c.getAttribute("href"))).toEqual([
      "/projects/p1/deadlines?clock=k3",
      "/projects/p1/deadlines?clock=k20",
    ]);
    expect(cards[1]).toHaveAttribute("aria-current", "true");
    expect(list).toHaveBeenCalledWith(undefined, "p1");
    await detailPane();
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("k20");
    expect(screen.getByRole("link", { name: en.clock.backToDeadlines })).toHaveAttribute(
      "href",
      "/projects/p1/deadlines",
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByText("Tower A")).toBeInTheDocument();
  });

  it("hazard edge only on 7 days or less", async () => {
    expect([-1, 0, 7, 8].map(hasHazardEdge)).toEqual([false, true, true, false]);
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(-1),
      deadline(0),
      deadline(7),
      deadline(8),
      deadline(30),
      deadline(-4), // the first card: selected, so its border is the selection's
    ]);
    wrap(<DeadlinesPage />);
    await screen.findByTestId("deadline-list");
    const hazard = (id: string) => within(screen.getByTestId(id)).queryByTestId("hazard-edge");
    expect(hazard("deadline-k0")).not.toBeNull();
    expect(hazard("deadline-k7")).not.toBeNull();
    expect(hazard("deadline-k-1")).toBeNull();
    expect(hazard("deadline-k8")).toBeNull();
    expect(hazard("deadline-k30")).toBeNull();
    expect(hazard("deadline-k-4")).toBeNull();
    // Overdue is red, with words, not the hazard edge.
    const overdue = screen.getByTestId("deadline-k-1");
    expect(within(overdue).getByRole("link").className).toContain("border-coral");
    expect(within(overdue).getByTestId("urgency").className).toContain("bg-on-red");
    expect(within(overdue).getByTestId("days-left")).toHaveTextContent("Overdue by 1 day");
  });

  it.each([
    ["en", en.deadlines.urgency.immediate],
    ["ar", ar.deadlines.urgency.immediate],
  ] as const)(
    "a duty due immediately says so, counts no days and is never overdue (%s)",
    async (locale, words) => {
      signedInAs("viewer");
      vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
      const now = deadline(-5, { id: "know", days_left: null, urgency: "immediate" });
      vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([now]);
      wrap(<DeadlinesPage />, locale);
      const row = await screen.findByTestId("deadline-know");
      expect(within(row).getByTestId("urgency")).toHaveTextContent(words);
      expect(within(row).queryByTestId("days-left")).toBeNull();
      expect(within(row).queryByTestId("hazard-edge")).toBeNull();
      expect(dueBand(now)).toBeNull();
    },
  );

  it("shows the dates and words in Arabic", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([deadline(3), deadline(-2)]);
    wrap(<DeadlinesPage />, "ar");
    const row = await screen.findByTestId("deadline-k3");
    expect(row).toHaveTextContent(formatDual("2027-03-13", "ar"));
    expect(within(await detailPane()).getByTestId("calculation")).toHaveTextContent(
      "الحدث 3 مارس 2027م",
    );
    expect(row).not.toHaveTextContent("event 3 Mar");
    expect(within(row).getByTestId("urgency")).toHaveTextContent(ar.deadlines.urgency.le7);
    expect(within(row).getByTestId("days-left")).toHaveTextContent("بقيت 3 أيام");
    expect(within(screen.getByTestId("deadline-k-2")).getByTestId("days-left")).toHaveTextContent(
      "متأخر يومين",
    );
  });

  it("puts proposed follow-ons in a Needs confirmation group, confirmed with an owner", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const follow = deadline(84, {
      id: "f1",
      status: "proposed",
      clause_ref: "20.2.4",
      title: "Fully detailed claim",
      event_id: null,
      parent_clock_id: "k3",
      start_reason: "Notice under 20.2.1 marked sent",
    });
    const list = vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([deadline(3), follow]);
    const confirm = vi
      .spyOn(noticesApi, "confirmClock")
      .mockResolvedValue(detail({ ...follow, status: "running" }));
    wrap(<DeadlinesPage />);

    const group = await screen.findByTestId("needs-confirmation");
    expect(screen.getByRole("heading", { name: en.deadlines.needsConfirmation })).toBeVisible();
    expect(within(group).getByTestId("deadline-f1")).toHaveTextContent("Fully detailed claim");
    expect(within(group).getByTestId("deadline-f1")).toHaveTextContent(
      "Notice under 20.2.1 marked sent",
    );
    expect(within(screen.getByTestId("deadline-list")).queryByTestId("deadline-f1")).toBeNull();

    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirm }));
    const owner = await within(group).findByLabelText(en.events.form.owner);
    expect(owner).toHaveValue("kc-ali"); // the parent's owner, kept unless changed
    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("f1", null);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    // The card moves on reload; the confirmation is still said on the page.
    expect(await screen.findByTestId("confirmed-note")).toHaveTextContent(
      formatDual(follow.due_date as string, "en"),
    );
  });

  it("confirming a follow-on with another owner sends that owner", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const follow = deadline(84, { id: "f1", status: "proposed" });
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([follow]);
    const confirm = vi
      .spyOn(noticesApi, "confirmClock")
      .mockResolvedValue(detail({ ...follow, status: "running" }));
    wrap(<DeadlinesPage />);
    await userEvent.click(await screen.findByRole("button", { name: en.deadlines.confirm }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-sara");
    await userEvent.click(screen.getByRole("button", { name: en.deadlines.confirmSubmit }));
    expect(confirm).toHaveBeenCalledWith("f1", "kc-sara");
  });

  it("a viewer sees the group but no confirm button", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(84, { id: "f1", status: "proposed" }),
    ]);
    wrap(<DeadlinesPage />);
    const group = await screen.findByTestId("needs-confirmation");
    await waitFor(() => expect(within(group).queryByRole("button")).toBeNull());
    expect(screen.getByText(en.deadlines.empty)).toBeVisible();
  });

  it("a refused call shows the localised forbidden sentence", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listDeadlines").mockRejectedValue(
      new ApiError(403, "You don't have permission to do this.", "forbidden"),
    );
    wrap(<DeadlinesPage />, "ar");
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.documents.errors.codes.forbidden);
  });
});

describe("clock detail", () => {
  it("general tab shows the duty, event, both dates, calculation, warning and owner", async () => {
    signedInAs("viewer");
    mockClockPage(detail({ falls_on_non_working_day: true }));
    renderClockPage();
    const general = await screen.findByTestId("general");
    await waitFor(() => expect(general).toHaveTextContent(event.what));
    expect(general).toHaveTextContent("Clause 20.2.1: Notice of claim");
    expect(general).toHaveTextContent("28 calendar days");
    expect(general).toHaveTextContent("The claim is time-barred.");
    expect(general).toHaveTextContent(formatDual("2027-03-03", "en"));
    expect(general).toHaveTextContent(formatDual("2027-03-30", "en"));
    expect(within(general).getByTestId("calculation")).toHaveTextContent(
      "event 3 Mar 2027 + 28 calendar days",
    );
    expect(within(general).getByTestId("non-working-day")).toBeVisible();
    await waitFor(() => expect(general).toHaveTextContent("Ali Hassan"));
    expect(screen.getByText(en.clock.readOnly)).toBeVisible();
    expect(screen.queryByRole("button", { name: en.clock.actions.markSent })).toBeNull();
  });

  it("shows the Arabic calculation and dates in Arabic", async () => {
    signedInAs("viewer");
    mockClockPage(detail());
    renderClockPage("ar");
    const general = await screen.findByTestId("general");
    expect(within(general).getByTestId("calculation")).toHaveTextContent("الحدث 3 مارس 2027م");
    expect(general).toHaveTextContent(formatDual("2027-03-03", "ar"));
  });

  it("arrow keys move the selection and the focus between tabs", async () => {
    signedInAs("viewer");
    mockClockPage(detail());
    renderClockPage();
    const general = await screen.findByRole("tab", { name: en.clock.tabs.general });
    general.focus();
    await userEvent.keyboard("{ArrowRight}");
    const evidence = screen.getByRole("tab", { name: en.clock.tabs.evidence });
    expect(evidence).toHaveAttribute("aria-selected", "true");
    expect(evidence).toHaveFocus();
    expect(evidence).toHaveAttribute("aria-controls", screen.getByRole("tabpanel").id);
    expect(general).not.toHaveAttribute("aria-controls");
    await userEvent.keyboard("{ArrowLeft}");
    expect(general).toHaveFocus();
  });

  it("?tab= opens the clock on that tab when the clock shows it, else on General", async () => {
    signedInAs("viewer");
    const at = (query: string, clock: ClockDetail) => {
      mockClockPage(clock);
      return render(
        <NextIntlClientProvider locale="en" messages={en}>
          <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
            {withEntitlements(
              <Suspense fallback={null}>
                <ClockPage params={thenable({ id: "k1" })} />
              </Suspense>,
            )}
          </SearchParamsContext.Provider>
        </NextIntlClientProvider>,
      );
    };
    const selected = async () =>
      within(await screen.findByRole("tablist", { name: en.clock.tabs.label }))
        .getAllByRole("tab")
        .find((t) => t.getAttribute("aria-selected") === "true");

    // a claim's "Open the draft of our response" link
    let view = at("tab=draft", detail());
    await waitFor(async () => expect(await selected()).toHaveAccessibleName(en.clock.tabs.draft));
    view.unmount();

    view = at("tab=history", detail());
    await waitFor(async () => expect(await selected()).toHaveAccessibleName(en.clock.tabs.history));
    view.unmount();

    // a watching clock has no draft tab; an unknown tab is ignored
    for (const [query, clock] of [
      ["tab=draft", detail({ owed_by: "other_side" })],
      ["tab=nonsense", detail()],
    ] as const) {
      view = at(query, clock);
      await waitFor(async () =>
        expect(await selected()).toHaveAccessibleName(en.clock.tabs.general),
      );
      expect(screen.queryByRole("tab", { name: en.clock.tabs.draft }) === null).toBe(
        clock.owed_by === "other_side",
      );
      view.unmount();
    }
  });

  it("evidence tab shows the clause and the letter citations", async () => {
    signedInAs("viewer");
    mockClockPage(detail());
    renderClockPage();
    await openTab(en.clock.tabs.evidence);
    const evidence = await screen.findByTestId("evidence");
    await waitFor(() => expect(evidence).toHaveTextContent(en.clock.evidence.event));
    expect(evidence).toHaveTextContent(en.clock.evidence.duty);
    expect(within(evidence).getByRole("button", { name: /88/ })).toBeVisible();
    expect(within(evidence).getAllByRole("button")).toHaveLength(2);
  });

  it("history lists skipped steps with reason", async () => {
    signedInAs("viewer");
    const step = (id: string, over: Partial<ClockDetail["steps"][number]>) => ({
      id,
      generation: 1,
      step: "d14" as const,
      send_at: "2027-03-16T05:00:00Z",
      status: "pending" as const,
      reason: null,
      attempts: 0,
      sent_at: null,
      ...over,
    });
    mockClockPage(
      detail({
        steps: [
          step("s1", { step: "d14", status: "skipped", reason: "clock started after this step" }),
          step("s2", {
            step: "d7",
            status: "sent",
            reason: "resent after interruption",
            attempts: 2,
            sent_at: "2027-03-23T05:01:00Z",
          }),
          step("s3", {
            step: "d3",
            status: "cancelled",
            reason: "start date changed; an earlier attempt may have been delivered",
          }),
          step("s4", { step: "d1", status: "failed", reason: "owner has no email address" }),
          step("s5", { step: "new_deadline", status: "pending", generation: 2 }),
        ],
        history: [
          {
            at: "2027-03-04T09:00:00Z",
            actor_id: "kc-ali",
            action: "clock.started",
            outcome: "ok",
            data: { due_date: "2027-03-30" },
          },
          {
            at: "2027-03-05T09:00:00Z",
            actor_id: "kc-ali",
            action: "clock.start_edited",
            outcome: "ok",
            data: {
              old_start_date: "2027-03-03",
              start_date: "2027-03-05",
              cancelled_steps: 3,
              old_due_date: "2027-03-30",
              due_date: "2027-04-01",
              reason: "The letter was received a day later",
            },
          },
          {
            at: "2027-03-06T09:00:00Z",
            actor_id: "system:worker",
            action: "clock.something_new",
            outcome: "ok",
            data: null,
          },
        ],
      }),
    );
    renderClockPage();
    await openTab(en.clock.tabs.history);
    const history = await screen.findByTestId("history");

    const row = (id: string) => within(history).getByTestId(`step-${id}`);
    expect(row("s1")).toHaveTextContent(en.clock.history.stepKinds.d14);
    expect(row("s1")).toHaveTextContent(en.clock.history.stepStatuses.skipped);
    expect(within(row("s1")).getByTestId("step-reason")).toHaveTextContent(
      "clock started after this step",
    );
    expect(row("s2")).toHaveTextContent(en.clock.history.stepStatuses.sent);
    expect(row("s2")).toHaveTextContent("resent after interruption");
    expect(row("s3")).toHaveTextContent(en.clock.history.stepStatuses.cancelled);
    expect(row("s3")).toHaveTextContent(
      "start date changed; an earlier attempt may have been delivered",
    );
    expect(row("s4")).toHaveTextContent(en.clock.history.stepStatuses.failed);
    expect(row("s4")).toHaveTextContent("owner has no email address");
    expect(row("s5")).toHaveTextContent(en.clock.history.stepKinds.new_deadline);
    expect(row("s5")).toHaveTextContent("Schedule 2");

    const audit = within(history).getByTestId("audit");
    expect(audit).toHaveTextContent(en.clock.history.actions.started);
    expect(audit).toHaveTextContent(en.clock.history.actions.start_edited);
    expect(audit).toHaveTextContent("The letter was received a day later");
    expect(audit).toHaveTextContent(
      `${formatDual("2027-03-30", "en")} → ${formatDual("2027-04-01", "en")}`,
    );
    expect(audit).toHaveTextContent(
      `${formatDual("2027-03-03", "en")} → ${formatDual("2027-03-05", "en")}`,
    );
    expect(audit).toHaveTextContent("3 unsent reminders cancelled");
    expect(audit).toHaveTextContent("clock.something_new");
    // Times are the tenant's: 05:00 UTC is 08:00 in Riyadh, whatever the device's zone.
    expect(within(history).getByTestId("time-zone")).toHaveTextContent("Asia/Riyadh");
    expect(row("s1")).toHaveTextContent(`${formatDual("2027-03-16", "en")} 08:00`);
    await waitFor(() => expect(audit).toHaveTextContent("Ali Hassan"));
  });

  it("history step labels are localised and reasons kept as given in Arabic", async () => {
    signedInAs("viewer");
    mockClockPage(
      detail({
        steps: [
          {
            id: "s1",
            generation: 1,
            step: "d14",
            send_at: "2027-03-16T05:00:00Z",
            status: "skipped",
            reason: "clock started after this step",
            attempts: 0,
            sent_at: null,
          },
        ],
      }),
    );
    renderClockPage("ar");
    await openTab(ar.clock.tabs.history);
    const row = await screen.findByTestId("step-s1");
    expect(row).toHaveTextContent(ar.clock.history.stepKinds.d14);
    expect(row).toHaveTextContent(ar.clock.history.stepStatuses.skipped);
    expect(row).toHaveTextContent("clock started after this step");
  });
});

describe("the list and the clock beside it stay in step", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
  });

  const follow = (parent: string) =>
    deadline(84, {
      id: "f1",
      status: "proposed",
      clause_ref: "20.2.4",
      title: "Fully detailed claim",
      event_id: null,
      parent_clock_id: parent,
    });
  const sentOf = (d: DeadlineView): DeadlineView => ({
    ...d,
    status: "sent",
    urgency: null,
    days_left: null,
  });

  /** The list answers `current.list`; the clock beside it is read from the same list. */
  function mockScreen(list: DeadlineView[]) {
    signedInAs("contracts_manager");
    const current = { list };
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const listCall = vi
      .spyOn(noticesApi, "listDeadlines")
      .mockImplementation(async () => current.list);
    const get = mockDetailsFromList();
    vi.spyOn(noticesApi, "uploadSignedCopy").mockResolvedValue("doc-signed");
    return { current, listCall, get };
  }

  async function markSent(
    clockId: string,
    current: { list: DeadlineView[] },
    next: DeadlineView[],
  ) {
    const pane = await detailPane();
    const button = await within(pane).findByRole("button", { name: en.clock.actions.markSent });
    await waitFor(() => expect(button).toBeEnabled());
    await userEvent.click(button);
    vi.spyOn(noticesApi, "markClockSent").mockResolvedValue({
      clock: detail({
        ...current.list.find((d) => d.id === clockId),
        status: "sent",
        sent_on: "2026-03-09",
      }),
      follow_ons: [detail({ ...follow(clockId) })],
    });
    await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2026-03-09");
    await userEvent.upload(
      screen.getByLabelText(en.clock.markSent.signedCopy),
      new File(["%PDF"], "s.pdf", { type: "application/pdf" }),
    );
    current.list = next;
    await userEvent.click(screen.getByRole("button", { name: en.clock.markSent.submit }));
    expect(await screen.findByText(/One follow-on clock was proposed/)).toBeVisible();
  }

  it("after mark sent on a chosen clock: each follow-on offered once, the card says sent", async () => {
    const k1 = deadline(20, { id: "k1", title: "Notice of claim" });
    const other = deadline(90, { id: "p9", status: "proposed", parent_clock_id: "kx" });
    const { current, listCall } = mockScreen([k1, other]);
    renderClockPage();
    await markSent("k1", current, [sentOf(k1), follow("k1"), other]);

    await waitFor(() => expect(listCall).toHaveBeenCalledTimes(2)); // the list reloaded
    await waitFor(() =>
      expect(
        within(screen.getByTestId("deadline-k1")).getByTestId("card-status"),
      ).toHaveTextContent(en.clock.statuses.sent),
    );
    // f1 is offered in the clock's detail only; another clock's proposal stays in the group
    expect(screen.getAllByTestId("deadline-f1")).toHaveLength(1);
    expect(
      within(screen.getByTestId("deadline-f1")).getAllByRole("button", {
        name: en.deadlines.confirm,
      }),
    ).toHaveLength(1);
    expect(within(await detailPane()).getByTestId("deadline-f1")).toBeInTheDocument();
    expect(screen.getByTestId("deadline-p9")).toBeInTheDocument();
    // inside the clock, the group's heading is under the clock's h2
    expect(
      within(await detailPane()).getByRole("heading", {
        level: 3,
        name: en.deadlines.needsConfirmation,
      }),
    ).toBeInTheDocument();
  });

  it("after mark sent, a failed reload of the clock still leaves each follow-on to confirm once", async () => {
    const k1 = deadline(20, { id: "k1", title: "Notice of claim" });
    const { current, listCall, get } = mockScreen([k1]);
    renderClockPage();
    const pane = await detailPane();
    const button = await within(pane).findByRole("button", { name: en.clock.actions.markSent });
    await waitFor(() => expect(button).toBeEnabled());
    await userEvent.click(button);
    vi.spyOn(noticesApi, "markClockSent").mockResolvedValue({
      clock: detail({ ...k1, status: "sent", sent_on: "2026-03-09" }),
      follow_ons: [detail({ ...follow("k1") })],
    });
    await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2026-03-09");
    await userEvent.upload(
      screen.getByLabelText(en.clock.markSent.signedCopy),
      new File(["%PDF"], "s.pdf", { type: "application/pdf" }),
    );
    current.list = [sentOf(k1), follow("k1")];
    // the clock's own reload after the mark sent fails
    get.mockRejectedValue(new ApiError(500, "Server down.", undefined));
    await userEvent.click(screen.getByRole("button", { name: en.clock.markSent.submit }));

    await waitFor(() => expect(listCall).toHaveBeenCalledTimes(2)); // the list reloaded
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByTestId("deadline-f1")).toHaveLength(1));
    expect(
      within(screen.getByTestId("deadline-f1")).getAllByRole("button", {
        name: en.deadlines.confirm,
      }),
    ).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: en.deadlines.confirm })).toHaveLength(1);
  });

  it("on the list's address the default clock stays put when the reload reorders the list", async () => {
    const k3 = deadline(3);
    const k20 = deadline(20);
    const { current, listCall, get } = mockScreen([k3, k20]);
    wrap(<DeadlinesPage />);
    await waitFor(() => expect(get).toHaveBeenCalledWith("k3"));
    const sooner = deadline(1, { id: "k-new", title: "A sooner clock" });
    await markSent("k3", current, [sooner, sentOf(k3), k20, follow("k3")]);

    await waitFor(() => expect(listCall).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(
        within(screen.getByTestId("deadline-k3")).getByTestId("card-status"),
      ).toHaveTextContent(en.clock.statuses.sent),
    );
    // the reloaded list's first card is another clock, the detail is still k3
    const region = screen.getByRole("region", { name: en.deadlines.title });
    expect(within(region).getAllByRole("link")[0]).toHaveAttribute("href", "/notices/k-new");
    expect(within(await detailPane()).getByRole("heading", { level: 2 })).toHaveTextContent(
      "Notice of claim 3",
    );
    expect(get.mock.calls.every(([id]) => id === "k3")).toBe(true);
    expect(screen.getAllByTestId("deadline-f1")).toHaveLength(1);
  });

  it("Needs confirmation is a closed disclosure on a clock's address, open on the list's", async () => {
    const k1 = deadline(20, { id: "k1", title: "Notice of claim" });
    mockScreen([k1, follow("kx")]);
    const view = renderClockPage();
    const disclosure = await screen.findByTestId("needs-confirmation-disclosure");
    expect(disclosure.tagName).toBe("DETAILS");
    expect(disclosure).not.toHaveAttribute("open");
    expect(within(disclosure).getByText("1 needs confirmation").tagName).toBe("SUMMARY");
    view.unmount();

    wrap(<DeadlinesPage />);
    expect(await screen.findByTestId("needs-confirmation")).toBeVisible();
    expect(screen.queryByTestId("needs-confirmation-disclosure")).toBeNull();
  });

  it("confirming in the group a follow-on of the open clock reloads that clock", async () => {
    const k1 = deadline(20, { id: "k1", title: "Notice of claim" });
    const { get, listCall } = mockScreen([k1, follow("k1")]);
    vi.spyOn(noticesApi, "confirmClock").mockResolvedValue(
      detail({ ...follow("k1"), status: "running" }),
    );
    renderClockPage();
    await detailPane();
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    const group = screen.getByTestId("needs-confirmation");
    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirm }));
    await waitFor(() =>
      expect(within(group).getByRole("button", { name: en.deadlines.confirmSubmit })).toBeEnabled(),
    );
    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirmSubmit }));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(get).toHaveBeenLastCalledWith("k1");
    expect(listCall).toHaveBeenCalledTimes(2);
  });

  it("a failed reload keeps the list under the notice", async () => {
    const k3 = deadline(3);
    const { listCall } = mockScreen([k3, follow("kx")]);
    vi.spyOn(noticesApi, "confirmClock").mockResolvedValue(
      detail({ ...follow("kx"), status: "running" }),
    );
    wrap(<DeadlinesPage />);
    const group = await screen.findByTestId("needs-confirmation");
    listCall.mockRejectedValue(new ApiError(500, null));
    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirm }));
    await waitFor(() =>
      expect(within(group).getByRole("button", { name: en.deadlines.confirmSubmit })).toBeEnabled(),
    );
    await userEvent.click(within(group).getByRole("button", { name: en.deadlines.confirmSubmit }));
    // Every reload that fails says so; depending on timing more than one may have failed.
    expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent(en.documents.errors.generic);
    expect(screen.getByTestId("deadline-k3")).toBeInTheDocument();
    // The cards and the filters stay too, so the filters can still be cleared.
    expect(screen.getByRole("region", { name: en.deadlines.summaryLabel })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: en.deadlines.dateRange })).toBeInTheDocument();
  });

  it("the search lives in the address: cards and the way back keep it", async () => {
    window.history.replaceState(null, "", "/notices/k3?q=claim");
    mockScreen([deadline(3), deadline(20)]);
    wrap(
      <SearchParamsContext.Provider value={new URLSearchParams("q=claim") as never}>
        <Suspense fallback={null}>
          <ClockPage params={thenable({ id: "k3" })} />
        </Suspense>
      </SearchParamsContext.Provider>,
    );
    const region = await screen.findByRole("region", { name: en.deadlines.title });
    await waitFor(() =>
      expect(
        within(region)
          .getAllByRole("link")
          .map((c) => c.getAttribute("href")),
      ).toEqual(["/notices/k3?q=claim", "/notices/k20?q=claim"]),
    );
    expect(within(region).getByRole("searchbox", { name: en.deadlines.find })).toHaveValue("claim");
    expect(screen.getByRole("link", { name: en.clock.backToDeadlines })).toHaveAttribute(
      "href",
      "/notices?q=claim",
    );
  });
});

describe("clock actions", () => {
  async function openMarkSent() {
    signedInAs("contracts_manager");
    mockClockPage(detail());
    renderClockPage();
    const button = await screen.findByRole("button", { name: en.clock.actions.markSent });
    await waitFor(() => expect(button).toBeEnabled()); // once the project is known
    await userEvent.click(button);
  }

  it("mark sent requires signed copy", async () => {
    await openMarkSent();
    const upload = vi.spyOn(noticesApi, "uploadSignedCopy").mockResolvedValue("doc-signed");
    const letters = vi.spyOn(noticesApi, "uploadLetter");
    const follow = detail({ id: "f1", status: "proposed", clause_ref: "20.2.4", title: "Claim" });
    const sent = detail({ status: "sent", sent_on: "2026-03-09" });
    const mark = vi
      .spyOn(noticesApi, "markClockSent")
      .mockResolvedValue({ clock: sent, follow_ons: [follow] });
    const submit = screen.getByRole("button", { name: en.clock.markSent.submit });

    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2026-03-09");
    expect(screen.getByTestId("sent-dual")).toHaveTextContent(formatDual("2026-03-09", "en"));
    expect(submit).toBeDisabled(); // a date alone is not enough
    expect(screen.getByText(en.clock.markSent.signedCopyRequired)).toBeVisible();

    const file = new File(["%PDF-1.7"], "signed.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText(en.clock.markSent.signedCopy), file);
    expect(submit).toBeEnabled();
    await userEvent.click(submit);

    await waitFor(() => expect(mark).toHaveBeenCalledWith("k1", "2026-03-09", "doc-signed"));
    // Its own route: a project document, not a letter.
    expect(upload).toHaveBeenCalledWith("k1", file, "Signed notice, clause 20.2.1");
    expect(letters).not.toHaveBeenCalled();
    expect(await screen.findByText(/One follow-on clock was proposed/)).toBeVisible();
    expect(
      within(screen.getByTestId("needs-confirmation")).getByTestId("deadline-f1"),
    ).toBeVisible();
  });

  it("a future sent date is refused, also when the server says so", async () => {
    await openMarkSent();
    const submit = screen.getByRole("button", { name: en.clock.markSent.submit });
    await userEvent.upload(
      screen.getByLabelText(en.clock.markSent.signedCopy),
      new File(["%PDF"], "s.pdf", { type: "application/pdf" }),
    );
    await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2999-01-01");
    expect(screen.getByText(en.clock.markSent.sentFuture)).toBeVisible();
    expect(submit).toBeDisabled();

    // The device's today may be ahead of tenant time: the API's 422 is localised.
    vi.spyOn(noticesApi, "uploadSignedCopy").mockResolvedValue("doc-signed");
    const mark = vi
      .spyOn(noticesApi, "markClockSent")
      .mockRejectedValue(
        new ApiError(422, "The sent date cannot be in the future.", "sent_in_future"),
      );
    const input = screen.getByLabelText(en.clock.markSent.sentOn);
    await userEvent.clear(input);
    await userEvent.type(input, localToday());
    await userEvent.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent(en.clock.errors.sent_in_future);
    // A retry reuses the uploaded copy.
    await userEvent.click(submit);
    await waitFor(() => expect(mark).toHaveBeenCalledTimes(2));
    expect(noticesApi.uploadSignedCopy).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["duplicate_elsewhere", 409],
    ["clock_not_running", 409],
    ["not_pdf", 422],
  ] as const)(
    "a refused signed copy (%s) is localised and not marked sent",
    async (code, status) => {
      await openMarkSent();
      vi.spyOn(noticesApi, "uploadSignedCopy").mockRejectedValue(
        new ApiError(status, "Server words.", code),
      );
      const mark = vi.spyOn(noticesApi, "markClockSent");
      await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2026-03-09");
      await userEvent.upload(
        screen.getByLabelText(en.clock.markSent.signedCopy),
        new File(["%PDF"], "s.pdf", { type: "application/pdf" }),
      );
      await userEvent.click(screen.getByRole("button", { name: en.clock.markSent.submit }));
      const expected =
        code === "not_pdf" ? en.documents.errors.codes.not_pdf : en.clock.errors[code];
      expect(await screen.findByRole("alert")).toHaveTextContent(expected);
      expect(screen.getByRole("alert")).not.toHaveTextContent("Server words.");
      expect(mark).not.toHaveBeenCalled();
    },
  );

  it("a 409 when marking sent is localised", async () => {
    await openMarkSent();
    vi.spyOn(noticesApi, "uploadSignedCopy").mockResolvedValue("doc-signed");
    vi.spyOn(noticesApi, "markClockSent").mockRejectedValue(
      new ApiError(409, "Not possible.", "invalid_state"),
    );
    await userEvent.type(screen.getByLabelText(en.clock.markSent.sentOn), "2026-03-09");
    await userEvent.upload(
      screen.getByLabelText(en.clock.markSent.signedCopy),
      new File(["%PDF"], "s.pdf", { type: "application/pdf" }),
    );
    await userEvent.click(screen.getByRole("button", { name: en.clock.markSent.submit }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en.clock.errors.invalid_state);
  });

  it("a contract that can't be read is said, and mark sent stays disabled", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail());
    vi.mocked(noticesApi.getContract).mockRejectedValue(
      new ApiError(403, "You don't have permission to do this.", "forbidden"),
    );
    renderClockPage("ar");
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.documents.errors.codes.forbidden);
    expect(screen.getByRole("button", { name: ar.clock.actions.markSent })).toBeDisabled();
    expect(screen.getByTestId("general")).toBeVisible(); // the rest of the page is still there
  });

  it("withdraw needs a reason", async () => {
    signedInAs("contracts_manager");
    const get = mockClockPage(detail());
    const withdraw = vi
      .spyOn(noticesApi, "withdrawClock")
      .mockResolvedValue(detail({ status: "withdrawn", withdraw_reason: "Settled" }));
    renderClockPage();
    await userEvent.click(await screen.findByRole("button", { name: en.clock.actions.withdraw }));
    const submit = screen.getByRole("button", { name: en.clock.actions.withdrawSubmit });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.clock.actions.withdrawReason), "   ");
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.clock.actions.withdrawReason), "Settled");
    await userEvent.click(submit);
    expect(withdraw).toHaveBeenCalledWith("k1", "Settled");
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it("edit start date needs a date and a reason, then shows the new calculation", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail());
    const edited = detail({
      start_date: "2027-03-04",
      due_date: "2027-04-01",
      due_dual_en: formatDual("2027-04-01", "en"),
      explanation_en: "event 4 Mar 2027 + 28 calendar days = 1 Apr 2027",
    });
    const edit = vi.spyOn(noticesApi, "editClockStart").mockResolvedValue(edited);
    renderClockPage();
    await userEvent.click(await screen.findByRole("button", { name: en.clock.actions.editStart }));
    const submit = screen.getByRole("button", { name: en.clock.actions.editSubmit });
    const date = screen.getByLabelText(en.clock.actions.newStart);
    expect(date).toHaveValue("2027-03-03");
    expect(submit).toBeDisabled(); // no reason yet
    await userEvent.clear(date);
    await userEvent.type(date, "2027-03-04");
    await userEvent.type(screen.getByLabelText(en.clock.actions.editReason), "Received later");
    await userEvent.click(submit);
    expect(edit).toHaveBeenCalledWith("k1", "2027-03-04", "Received later");
    expect(await screen.findByTestId("action-note")).toHaveTextContent(
      "event 4 Mar 2027 + 28 calendar days = 1 Apr 2027",
    );
    expect(screen.getByTestId("action-note")).toHaveTextContent(formatDual("2027-04-01", "en"));
  });

  it("a withdrawn clock can be reopened, and offers no drafting", async () => {
    signedInAs("contracts_manager");
    const get = mockClockPage(detail({ status: "withdrawn", withdraw_reason: "Settled" }));
    const reopen = vi.spyOn(noticesApi, "reopenClock").mockResolvedValue(detail());
    renderClockPage();
    expect(await screen.findByTestId("general")).toHaveTextContent("Settled");
    expect(screen.queryByRole("button", { name: en.clock.actions.markSent })).toBeNull();
    expect(screen.queryByRole("button", { name: en.clock.actions.withdraw })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: en.clock.actions.reopen }));
    expect(reopen).toHaveBeenCalledWith("k1");
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));

    await openTab(en.clock.tabs.draft);
    expect(screen.getByText(en.draft.withdrawn)).toBeVisible();
    expect(screen.queryByRole("button", { name: en.draft.generate })).toBeNull();
    expect(noticesApi.listDrafts).not.toHaveBeenCalled();
  });

  it("a refused action shows the localised forbidden sentence", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail({ status: "withdrawn" }));
    vi.spyOn(noticesApi, "reopenClock").mockRejectedValue(
      new ApiError(403, "You don't have permission to do this.", "forbidden"),
    );
    renderClockPage("ar");
    await userEvent.click(await screen.findByRole("button", { name: ar.clock.actions.reopen }));
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.documents.errors.codes.forbidden);
  });

  it("an unknown clock shows the localised not-found sentence", async () => {
    signedInAs("viewer");
    mockClockPage(detail()).mockRejectedValue(new ApiError(404, "Clock not found."));
    renderClockPage();
    expect(await screen.findByRole("alert")).toHaveTextContent(en.clock.notFound);
  });
});

describe("letter draft", () => {
  it("download link points to docx", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail(), [draft()]);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    const link = await screen.findByRole("link", { name: en.draft.download });
    expect(link).toHaveAttribute("href", "/api/drafts/dr1.docx");
    expect(screen.getByTestId("draft-not-sent")).toHaveTextContent("Draft — not sent");
    expect(screen.getByTestId("draft-body")).toHaveTextContent("We give notice under");
  });

  it("a sent clock's draft has no 'not sent' label", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail({ status: "sent", sent_on: "2026-03-09" }), [draft({ sent: true })]);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    expect(await screen.findByText(en.draft.markedSent)).toBeVisible();
    expect(screen.queryByTestId("draft-not-sent")).toBeNull();
  });

  it("generates in the contract language or the other one, polling until ready", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("contracts_manager");
    mockClockPage(detail());
    const generating = draft({ id: "dr2", status: "generating", language: "ar", body: null });
    const request = vi.spyOn(noticesApi, "requestDraft").mockResolvedValue(generating);
    renderClockPage();
    await openTab(en.clock.tabs.draft);

    const language = await screen.findByLabelText(en.draft.language);
    await waitFor(() => expect(language).toHaveValue("en")); // the contract's language
    expect(screen.getByRole("option", { name: "English (contract language)" })).toBeVisible();
    await userEvent.selectOptions(language, "ar");
    await userEvent.click(screen.getByRole("button", { name: en.draft.generate }));
    expect(request).toHaveBeenCalledWith("k1", "ar");
    expect(await screen.findByText(en.draft.generating)).toBeVisible();

    const list = vi.mocked(noticesApi.listDrafts);
    list.mockResolvedValueOnce([generating]);
    list.mockResolvedValue([{ ...generating, status: "ready", body: "نص الخطاب" }]);
    const calls = list.mock.calls.length;
    await act(async () => void (await vi.advanceTimersByTimeAsync(3000)));
    expect(list.mock.calls.length).toBe(calls + 1);
    await act(async () => void (await vi.advanceTimersByTimeAsync(3000)));
    expect(await screen.findByTestId("draft-body")).toHaveTextContent("نص الخطاب");
    const done = list.mock.calls.length;
    await act(async () => void (await vi.advanceTimersByTimeAsync(9000)));
    expect(list.mock.calls.length).toBe(done); // stopped once ready
  });

  it("polling stops after 15 minutes and on unmount", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    signedInAs("contracts_manager");
    const generating = draft({ status: "generating", body: null });
    mockClockPage(detail(), [generating]);
    const view = renderClockPage();
    await openTab(en.clock.tabs.draft);
    await screen.findByText(en.draft.generating);
    const list = vi.mocked(noticesApi.listDrafts);
    for (let i = 0; i < 310; i++) {
      await act(async () => void (await vi.advanceTimersByTimeAsync(3000))); // re-armed per load
    }
    expect(await screen.findByText(en.draft.stillGenerating)).toBeVisible();
    const after = list.mock.calls.length;
    await act(async () => void (await vi.advanceTimersByTimeAsync(30_000)));
    expect(list.mock.calls.length).toBe(after);

    await userEvent.click(screen.getByRole("button", { name: en.draft.checkAgain }));
    expect(list.mock.calls.length).toBe(after + 1);
    view.unmount();
    await act(async () => void (await vi.advanceTimersByTimeAsync(30_000)));
    expect(list.mock.calls.length).toBe(after + 1);
  });

  it("a failed draft shows its code localised, no_source its own sentence", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail(), [
      draft({ id: "a", status: "failed", error_code: "no_source", body: null }),
      draft({ id: "b", version: 2, status: "failed", error_code: "timeout", body: null }),
      draft({ id: "c", version: 3, status: "failed", error_code: "mystery", body: null }),
      draft({ id: "d", version: 4, status: "failed", error_code: "internal_error", body: null }),
    ]);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    expect(await screen.findByRole("alert")).toHaveTextContent(en.draft.failed.no_source);
    const versions = screen.getByTestId("draft-versions");
    await userEvent.click(within(versions).getByRole("button", { name: /Version 2/ }));
    expect(screen.getByRole("alert")).toHaveTextContent(en.draft.failed.timeout);
    await userEvent.click(within(versions).getByRole("button", { name: /Version 3/ }));
    expect(screen.getByRole("alert")).toHaveTextContent(en.draft.failed.generic);
    expect(screen.getByRole("alert")).not.toHaveTextContent("mystery");
    await userEvent.click(within(versions).getByRole("button", { name: /Version 4/ }));
    expect(screen.getByRole("alert")).toHaveTextContent(en.draft.failed.internal_error);
  });

  it("a failed draft says the new AI reasons, in English and Arabic", async () => {
    signedInAs("contracts_manager");
    const codes = [
      "answer_not_verified",
      "scanned_needs_claude",
      "provider_not_passed",
      "provider_off",
    ];
    for (const code of codes) {
      for (const [locale, messages] of [
        ["en", en],
        ["ar", ar],
      ] as const) {
        mockClockPage(detail(), [draft({ status: "failed", error_code: code, body: null })]);
        const view = renderClockPage(locale);
        await openTab(messages.clock.tabs.draft);
        const said = (messages.draft.failed as Record<string, string>)[code];
        expect(said).toBeTruthy();
        expect(await screen.findByRole("alert")).toHaveTextContent(said);
        view.unmount();
        vi.restoreAllMocks();
      }
    }
  });

  it("a ready draft written through verified quotes names its provider; native shows none", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail(), [draft({ ai_provider: "Acme LLM", ai_verification: "quotes" })]);
    const view = renderClockPage();
    await openTab(en.clock.tabs.draft);
    expect(await screen.findByTestId("verified-quotes")).toHaveTextContent(
      "Verified quotes · Acme LLM",
    );
    view.unmount();
    vi.restoreAllMocks();
    mockClockPage(detail(), [draft({ ai_provider: "Claude", ai_verification: "native" })]);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    await screen.findByTestId("draft-body");
    expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
  });

  it("editing a ready draft saves a new version, and the versions are listed", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail(), [draft()]);
    const saved = draft({ id: "dr3", version: 2, model: null, subject: "Notice (revised)" });
    const edit = vi.spyOn(noticesApi, "editDraft").mockResolvedValue(saved);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    await userEvent.click(await screen.findByRole("button", { name: en.draft.edit }));
    const subject = screen.getByLabelText(en.draft.subject);
    await userEvent.clear(subject);
    const save = screen.getByRole("button", { name: en.draft.save });
    expect(save).toBeDisabled();
    await userEvent.type(subject, "Notice (revised)");
    await userEvent.click(save);
    expect(edit).toHaveBeenCalledWith("dr1", {
      addressee: "The Engineer",
      subject: "Notice (revised)",
      body: "We give notice under Sub-Clause 20.2.1.\n\nRegards",
    });
    const versions = await screen.findByTestId("draft-versions");
    const items = within(versions).getAllByRole("button");
    expect(items.map((b) => b.textContent)).toEqual([
      expect.stringContaining("Version 2, English"),
      expect.stringContaining("Version 1, English"),
    ]);
    expect(items[0]).toHaveTextContent(en.draft.byPerson);
    expect(items[1]).toHaveTextContent(en.draft.byAi);
    expect(screen.getByRole("link", { name: en.draft.download })).toHaveAttribute(
      "href",
      "/api/drafts/dr3.docx",
    );
  });

  it("a draft already being made is a localised 409", async () => {
    signedInAs("contracts_manager");
    mockClockPage(detail());
    vi.spyOn(noticesApi, "requestDraft").mockRejectedValue(
      new ApiError(409, "This letter is being drafted.", "draft_in_progress"),
    );
    renderClockPage("ar");
    await openTab(ar.clock.tabs.draft);
    const generate = await screen.findByRole("button", { name: ar.draft.generate });
    await waitFor(() => expect(generate).toBeEnabled());
    await userEvent.click(generate);
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.draft.errors.draft_in_progress);
  });

  it("viewers and project users see no drafting", async () => {
    signedInAs("project_user");
    mockClockPage(detail(), [draft()]);
    renderClockPage();
    await openTab(en.clock.tabs.draft);
    expect(await screen.findByText(en.draft.readOnly)).toBeVisible();
    expect(noticesApi.listDrafts).not.toHaveBeenCalled();
  });
});

describe("strings and navigation", () => {
  const keys = (o: object, prefix = ""): string[] =>
    Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" && v !== null ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
    );

  it.each(["deadlines", "clock", "draft"] as const)(
    "%s has the same keys in en and ar",
    (section) => {
      expect(keys(ar[section]).sort()).toEqual(keys(en[section]).sort());
    },
  );

  it("the draft label is the constraint's wording", () => {
    expect(en.draft.notSent).toBe("Draft — not sent");
  });

  it("enables the notices menu item; the home screen and clocks belong to it", async () => {
    const { activeKeyForPath, buildNavItems, COMING_SOON_SLUGS } = await import("@/lib/nav");
    const notices = buildNavItems((k) => k, undefined, FULL_LICENCE).find(
      (i) => i.key === "deadlines",
    );
    expect(notices).toMatchObject({ href: "/notices" });
    expect(COMING_SOON_SLUGS).not.toContain("notices");
    // The Portfolio item does not point at the home screen.
    expect(
      buildNavItems((k) => k, undefined, FULL_LICENCE).find((i) => i.key === "portfolio"),
    ).toMatchObject({ href: "/portfolio" });
    expect(COMING_SOON_SLUGS).not.toContain("overview"); // its own page
    expect(activeKeyForPath("/")).toBe("deadlines");
    expect(activeKeyForPath("/notices")).toBe("deadlines");
    expect(activeKeyForPath("/notices/k1")).toBe("deadlines");
  });
});

describe("failed reminders and system reasons", () => {
  const failedStep = {
    id: "s1",
    generation: 1,
    step: "d14" as const,
    send_at: "2027-03-16T05:00:00Z",
    status: "failed" as const,
    reason: "email send failed (SMTPDataError); gave up after 5 attempts",
    reason_codes: [{ code: "send_failed" }, { code: "gave_up", count: 5 }],
    attempts: 5,
    sent_at: null,
  };

  it("a deadline row warns in words and an icon when a reminder gave up", async () => {
    signedInAs("viewer");
    mockDetailsFromList();
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(3, { failed_reminders: 1 }),
      deadline(10),
    ]);
    const { unmount } = wrap(<DeadlinesPage />);
    const row = await screen.findByTestId("deadline-k3");
    expect(within(row).getByTestId("reminder-failed")).toHaveTextContent(
      "A reminder could not be sent — check History",
    );
    expect(within(row).getByTestId("reminder-failed")).toHaveTextContent("✉✕");
    expect(within(row).getByTestId("reminder-failed")).toHaveAttribute("role", "status");
    expect(within(screen.getByTestId("deadline-k10")).queryByTestId("reminder-failed")).toBeNull();
    unmount();

    wrap(<DeadlinesPage />, "ar");
    expect(
      within(await screen.findByTestId("deadline-k3")).getByTestId("reminder-failed"),
    ).toHaveTextContent("تعذّر إرسال تذكير — راجع السجل");
  });

  it("the clock page warns on its General tab", async () => {
    signedInAs("viewer");
    mockClockPage(detail({ failed_reminders: 2, steps: [failedStep] }));
    renderClockPage();
    const general = await screen.findByTestId("general");
    expect(within(general).getByTestId("reminder-failed")).toHaveTextContent(
      "2 reminders could not be sent — check History",
    );
  });

  it("system reasons are said in Arabic from their codes; a person's words stay", async () => {
    signedInAs("viewer");
    mockClockPage(
      detail({
        start_reason: "Event date",
        start_reason_code: { code: "event_date" },
        steps: [
          failedStep,
          {
            ...failedStep,
            id: "s2",
            step: "d7",
            status: "pending",
            reason:
              "email send failed (TimeoutError) (attempt 2); will retry; " +
              "an earlier attempt may have been delivered",
            reason_codes: [
              { code: "send_failed", attempt: 2 },
              { code: "will_retry" },
              { code: "maybe_delivered" },
            ],
          },
          { ...failedStep, id: "s3", step: "d3", reason: "cancelled by hand", reason_codes: null },
        ],
      }),
    );
    renderClockPage("ar");
    const general = await screen.findByTestId("general");
    expect(within(general).getByTestId("start-reason")).toHaveTextContent("تاريخ الحدث");
    expect(general).not.toHaveTextContent("Event date");

    await openTab(ar.clock.tabs.history);
    const reason = async (id: string) =>
      within(await screen.findByTestId(`step-${id}`)).getByTestId("step-reason");
    expect(await reason("s1")).toHaveTextContent(
      "تعذّر إرسال البريد؛ توقفت المحاولات بعد 5 محاولات",
    );
    expect(await reason("s2")).toHaveTextContent(
      "تعذّر إرسال البريد (المحاولة 2)؛ ستُعاد المحاولة؛ ربما وصلت محاولة سابقة",
    );
    expect(await reason("s3")).toHaveTextContent("cancelled by hand");
  });

  it("a follow-on's start reason is said in English from its code", async () => {
    signedInAs("viewer");
    mockDetailsFromList();
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue([
      deadline(84, {
        id: "f1",
        status: "proposed",
        event_id: null,
        parent_clock_id: "k3",
        start_reason: "Notice under 20.2.1 marked sent",
        start_reason_code: { code: "follow_on", clause_ref: "20.2.1" },
      }),
    ]);
    wrap(<DeadlinesPage />, "ar");
    expect(await screen.findByTestId("deadline-f1")).toHaveTextContent(
      "سُجّل إرسال الإشعار بموجب البند 20.2.1",
    );
  });
});

/**
 * Stands in for Next's router around a page: the address's search params, updated as Next
 * updates them on a navigation (`navigate`), on back and forward (popstate) and after
 * `history.replaceState`.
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
  return <SearchParamsContext.Provider value={params}>{children}</SearchParamsContext.Provider>;
}

/** A client-side navigation that changes only the query (the page stays mounted). */
const navigate = (url: string) =>
  act(() => {
    window.history.pushState(null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });

/** Back or forward, waiting for jsdom's popstate. */
const traverse = (step: "back" | "forward") =>
  act(async () => {
    const moved = new Promise((resolve) =>
      window.addEventListener("popstate", resolve, { once: true }),
    );
    window.history[step]();
    await moved;
  });

describe("deadlines filtered by project (ruling T8-R1)", () => {
  const tower = deadline(3, { project_id: "p1", project_name: "Tower A" });
  const villa = deadline(5, { project_id: "p2", project_name: "Villa B" });

  /** The list API: one project's clocks with a project id, everyone's without. */
  function mockList() {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    mockDetailsFromList();
    return vi
      .spyOn(noticesApi, "listDeadlines")
      .mockImplementation(async (_side, project) =>
        project === "p1" ? [tower] : project ? [] : [tower, villa],
      );
  }

  const page = (locale: "en" | "ar" = "en") =>
    wrap(
      <AddressHarness>
        <DeadlinesPage />
      </AddressHarness>,
      locale,
    );

  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("reads ?project, shows a clearable chip and names each card's project", async () => {
    window.history.replaceState(null, "", "/notices?project=p1");
    const list = mockList();
    page();

    const chip = await screen.findByTestId("project-filter");
    expect(chip).toHaveTextContent("Project: Tower A");
    expect(list).toHaveBeenCalledWith(undefined, "p1");
    expect(list).not.toHaveBeenCalledWith(); // never an unfiltered list first
    expect(within(screen.getByTestId("deadline-k3")).getByTestId("project-name")).toHaveTextContent(
      "Tower A",
    );
    expect(screen.queryByTestId("deadline-k5")).toBeNull();
    // choosing a card keeps the filter
    expect(within(screen.getByTestId("deadline-k3")).getByRole("link")).toHaveAttribute(
      "href",
      "/notices/k3?project=p1",
    );

    await userEvent.click(within(chip).getByRole("button", { name: en.deadlines.clearProject }));
    await waitFor(() => expect(screen.queryByTestId("project-filter")).toBeNull());
    expect(list).toHaveBeenLastCalledWith();
    expect(window.location.search).toBe("");
    expect(await screen.findByTestId("deadline-k5")).toHaveTextContent("Villa B");
  });

  it("filtered to unfiltered after mount (the menu's Deadlines item) clears the chip", async () => {
    window.history.replaceState(null, "", "/notices?project=p1");
    const list = mockList();
    page();
    await screen.findByTestId("project-filter");

    await navigate("/notices");
    await waitFor(() => expect(screen.queryByTestId("project-filter")).toBeNull());
    expect(list).toHaveBeenLastCalledWith();
    expect(await screen.findByTestId("deadline-k5")).toBeInTheDocument();
  });

  it("unfiltered to filtered after mount shows the chip and one project's clocks", async () => {
    window.history.replaceState(null, "", "/notices");
    const list = mockList();
    page();
    await screen.findByTestId("deadline-k5");
    expect(screen.queryByTestId("project-filter")).toBeNull();

    await navigate("/notices?project=p1");
    expect(await screen.findByTestId("project-filter")).toHaveTextContent("Project: Tower A");
    expect(list).toHaveBeenLastCalledWith(undefined, "p1");
    await waitFor(() => expect(screen.queryByTestId("deadline-k5")).toBeNull());
  });

  it("back and forward follow the address", async () => {
    window.history.replaceState(null, "", "/notices");
    const list = mockList();
    page();
    await screen.findByTestId("deadline-k5");
    await navigate("/notices?project=p1");
    await screen.findByTestId("project-filter");

    await traverse("back");
    expect(window.location.search).toBe("");
    await waitFor(() => expect(screen.queryByTestId("project-filter")).toBeNull());
    expect(list).toHaveBeenLastCalledWith();
    expect(await screen.findByTestId("deadline-k5")).toBeInTheDocument();

    await traverse("forward");
    expect(await screen.findByTestId("project-filter")).toHaveTextContent("Project: Tower A");
    expect(list).toHaveBeenLastCalledWith(undefined, "p1");
    await waitFor(() => expect(screen.queryByTestId("deadline-k5")).toBeNull());
  });

  it("an unknown project says so, with no chip, and offers every project", async () => {
    window.history.replaceState(null, "", "/notices?project=gone");
    const list = mockList();
    list.mockImplementation(async (_side, project) => {
      if (project) throw new ApiError(404, "Project not found.");
      return [tower, villa];
    });
    page();

    expect(await screen.findByTestId("project-not-found")).toHaveTextContent(
      en.deadlines.projectNotFound,
    );
    expect(screen.queryByTestId("project-filter")).toBeNull();
    expect(screen.queryByText(en.deadlines.loading)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: en.deadlines.clearProject }));
    await waitFor(() => expect(screen.queryByTestId("project-not-found")).toBeNull());
    expect(await screen.findByTestId("deadline-k5")).toBeInTheDocument();
    expect(list).toHaveBeenLastCalledWith();
  });

  it("names the project in the chip in Arabic", async () => {
    window.history.replaceState(null, "", "/notices?project=p1");
    mockList().mockResolvedValue([deadline(3, { project_id: "p1", project_name: "برج أ" })]);
    page("ar");
    expect(await screen.findByTestId("project-filter")).toHaveTextContent("المشروع: برج أ");
  });

  it("asks without a project when the address has none", async () => {
    window.history.replaceState(null, "", "/notices");
    const list = mockList();
    page();
    await screen.findByTestId("deadline-k3");
    expect(list).toHaveBeenCalledWith();
    expect(list).not.toHaveBeenCalledWith(undefined, expect.anything());
    expect(screen.queryByTestId("project-filter")).toBeNull();
  });
});

describe("deadlines dashboard and filters", () => {
  const rows = [
    deadline(-2),
    deadline(3),
    deadline(5, { failed_reminders: 1 }),
    deadline(20),
    deadline(40),
  ];

  beforeEach(() => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    mockDetailsFromList();
    vi.spyOn(noticesApi, "listDeadlines").mockResolvedValue(rows);
  });

  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  const page = (locale: "en" | "ar" = "en") =>
    wrap(
      <AddressHarness>
        <DeadlinesPage />
      </AddressHarness>,
      locale,
    );
  const ids = () =>
    within(screen.getByTestId("deadline-list"))
      .getAllByRole("listitem")
      .map((r) => r.dataset.testid);
  const card = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });

  it("bands do not overlap", () => {
    const band = (days: number | null) =>
      dueBand(
        deadline(days ?? 0, { days_left: days, due_date: days === null ? null : "2027-03-10" }),
      );
    expect([-2, 0, 7, 8, 30, 31, null].map(band)).toEqual([
      "overdue",
      "7d",
      "7d",
      "30d",
      "30d",
      null,
      null,
    ]);
    expect(dueBand(deadline(3, { status: "received", days_left: null }))).toBeNull();
  });

  it("counts only our rows, and failed reminders", () => {
    const theirs = deadline(1, { id: "t1", owed_by: "other_side" });
    expect(summariseDeadlines([...rows, theirs], "ours")).toEqual({
      overdue: 1,
      d7: 2,
      d30: 1,
      failed: 1,
    });
    expect(summariseDeadlines([...rows, theirs], "theirs")).toEqual({
      overdue: 0,
      d7: 1,
      d30: 0,
      failed: 0,
    });
  });

  it("card click filters, and the list equals the card", async () => {
    page();
    await screen.findByTestId("deadline-list");
    expect(card("Overdue")).toHaveTextContent("1");
    expect(card("Due in 7 days")).toHaveTextContent("2");
    expect(card("Due in 8–30 days")).toHaveTextContent("1");
    expect(card("Reminders failed")).toHaveTextContent("1");

    await userEvent.click(card("Overdue"));
    expect(window.location.search).toBe("?due=overdue");
    await waitFor(() => expect(ids()).toEqual(["deadline-k-2"]));
    expect(card("Overdue")).toHaveAttribute("aria-pressed", "true");
    // another card keeps its own number while this filter is on
    expect(card("Due in 7 days")).toHaveTextContent("2");

    await userEvent.click(card("Due in 7 days"));
    await waitFor(() => expect(ids()).toEqual(["deadline-k3", "deadline-k5"]));
    await userEvent.click(card("Reminders failed"));
    await waitFor(() => expect(ids()).toEqual(["deadline-k5"]));
    expect(card("Due in 7 days")).toHaveTextContent("1");
    expect(card("Reminders failed")).toHaveTextContent("1");
  });

  it("a link opened fresh shows the same view", async () => {
    window.history.replaceState(null, "", "/notices?due=30d");
    page();
    await waitFor(() => expect(ids()).toEqual(["deadline-k20"]));
    expect(card("Due in 8–30 days")).toHaveAttribute("aria-pressed", "true");
  });

  it("opens the first row the filters show, never a hidden clock", async () => {
    window.history.replaceState(null, "", "/notices?due=30d");
    page();
    await waitFor(() => expect(ids()).toEqual(["deadline-k20"]));
    await detailPane();
    const asked = vi.mocked(noticesApi.getClock).mock.calls.map((c) => c[0]);
    expect(asked).toContain("k20");
    expect(asked).not.toContain("k-2");
  });

  it("old project links work", async () => {
    window.history.replaceState(null, "", "/notices?project=p1");
    const list = vi.mocked(noticesApi.listDeadlines);
    page();
    await screen.findByTestId("deadline-list");
    expect(list).toHaveBeenCalledWith(undefined, "p1");
    expect(screen.getByTestId("project-filter")).toBeInTheDocument();
  });

  it("date range keeps due dates in it, both ends included", async () => {
    // k3 = 2027-03-13, k5 = 2027-03-15, k20 = 2027-03-30
    window.history.replaceState(null, "", "/notices?from=2027-03-13&to=2027-03-15");
    page();
    await waitFor(() => expect(ids()).toEqual(["deadline-k3", "deadline-k5"]));
    expect(card("Due in 7 days")).toHaveTextContent("2");
    expect(card("Overdue")).toHaveTextContent("0");
  });

  it("a reversed range is ignored", async () => {
    window.history.replaceState(null, "", "/notices?from=2027-03-15&to=2027-03-13");
    page();
    await waitFor(() => expect(ids()).toHaveLength(5));
  });

  it("an empty list shows cards with 0", async () => {
    vi.mocked(noticesApi.listDeadlines).mockResolvedValue([]);
    page();
    await screen.findByText(en.deadlines.empty);
    expect(card("Overdue")).toHaveTextContent("0");
  });

  it("shows Latin digits on the Arabic screen", async () => {
    page("ar");
    await screen.findByTestId("deadline-list");
    const text = card(ar.summary.deadlines.d7).textContent ?? "";
    expect(text).toMatch(/2$/);
    expect(text).not.toMatch(/[٠-٩]/);
  });

  it("a project's own screen has no project filter, and ignores ?project", async () => {
    window.history.replaceState(null, "", "/projects/p9/deadlines?project=other");
    wrap(
      <AddressHarness>
        <ProjectDeadlinesPage params={thenable({ id: "p9" }) as never} />
      </AddressHarness>,
    );
    await screen.findByTestId("deadline-list");
    expect(noticesApi.listDeadlines).toHaveBeenCalledWith(undefined, "p9");
    expect(screen.queryByTestId("project-filter")).toBeNull();
    expect(screen.queryByRole("button", { name: en.filters.clear })).toBeNull();
  });
});
