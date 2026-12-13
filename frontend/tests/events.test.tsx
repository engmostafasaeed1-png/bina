import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import LetterPage from "@/app/[locale]/(portal)/letters/[id]/page";
import { ProjectLetters } from "@/components/notices/ProjectLetters";
import { EventCard } from "@/components/notices/EventReview";
import { LetterUpload } from "@/components/notices/LetterUpload";
import { ManualEvent } from "@/components/notices/ManualEvent";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import { formatDual } from "@/lib/hijri";
import {
  currentConfirmedDuties,
  noticesApi,
  type ClockView,
  type ContractView,
  type DirectoryUser,
  type DutyView,
  type EventView,
  type LetterSummary,
  type LetterView,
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
  usePathname: () => "/letters/l1",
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

const event = (over: Partial<EventView> = {}): EventView => ({
  id: "e1",
  letter_id: "l1",
  contract_id: "c1",
  duty_id: "d1",
  duty_clause_ref: "20.2.1",
  kind: "trigger",
  what: "The Engineer instructed the Contractor to suspend work on Level 3.",
  event_date: "2027-03-03",
  event_date_display: { en: "3 Mar 2027 (24 Ramadan 1448)", ar: "" },
  event_date_text: "3 March 2027",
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
  status: "proposed",
  decided_by: null,
  decided_at: null,
  dismiss_reason: null,
  created_at: "2027-03-04T09:00:00Z",
  ...over,
});

const letter = (over: Partial<LetterView> = {}): LetterView => ({
  id: "l1",
  project_id: "p1",
  contract_id: "c1",
  document_id: "doc9",
  title: "Letter 7",
  reading_status: "done",
  error_code: null,
  uncited_count: 0,
  invalid_count: 0,
  model: "fake",
  ai_provider: null,
  ai_verification: null,
  created_at: "2027-03-04T09:00:00Z",
  events: [event()],
  ...over,
});

const duty = (over: Partial<DutyView> = {}): DutyView => ({
  id: "d1",
  register_id: "r2",
  version: 2,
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
  decided_by: "u",
  decided_at: "2027-01-01T00:00:00Z",
  reject_reason: null,
  ...over,
});

const register = (over: Partial<RegisterView> = {}): RegisterView => ({
  contract_id: "c1",
  register: {
    id: "r2",
    version: 2,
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
  duties: [
    duty(),
    duty({ id: "d2", clause_ref: "3.7.3", title: "Reply to a notice", kind: "reply_to_received" }),
    duty({ id: "d3", clause_ref: "4.4", title: "Proposed only", status: "proposed" }),
  ],
  previous_confirmed: [duty({ id: "old", version: 1, clause_ref: "8.5", title: "Old duty" })],
  unmatched_checklist: [],
  checklist_available: true,
  checklist_message: null,
  checklists_verified: true,
  ...over,
});

const contract = (over: Partial<ContractView> = {}): ContractView => ({
  id: "c1",
  project_id: "p1",
  title: "Main works",
  form: "fidic_2017_red",
  governing_language: "en",
  governing_law: "SA",
  is_main: true,
  documents: [],
  has_general_conditions: true,
  ...over,
});

const users: DirectoryUser[] = [
  { user_id: "kc-ali", name: "Ali Hassan", email: "ali@example.com", roles: ["contracts_manager"] },
  { user_id: "kc-sara", name: "Sara Noor", email: "sara@example.com", roles: ["project_user"] },
];

const clock = (over: Partial<ClockView> = {}): ClockView => ({
  id: "k1",
  duty_id: "d1",
  clause_ref: "20.2.1",
  title: "Notice of claim",
  status: "running",
  start_date: "2027-03-03",
  due_date: "2027-03-31",
  owner_user_id: "kc-ali",
  days_left: 27,
  due_dual_en: "31 Mar 2027 (22 Shawwal 1448)",
  due_dual_ar: "31 مارس 2027م (22 شوال 1448هـ)",
  explanation_en: "event 3 Mar 2027 + 28 calendar days = 31 Mar 2027",
  explanation_ar: "الحدث 3 مارس 2027م + 28 يومًا تقويميًا = 31 مارس 2027م",
  falls_on_non_working_day: false,
  ...over,
});

function renderLetterPage(locale: "en" | "ar" = "en") {
  return wrap(
    <Suspense fallback={null}>
      <LetterPage params={thenable({ id: "l1" })} />
    </Suspense>,
    locale,
  );
}

function renderCard(e: EventView, onDecided = vi.fn()) {
  wrap(<EventCard event={e} canDecide onDecided={onDecided} />);
  return onDecided;
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockImplementation(async () => "test-token");
});

describe("letter page furniture", () => {
  it("has exactly one h1, the letter's title, and its status as a pill", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(letter());
    renderLetterPage();
    await screen.findByText(event().what);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(letter().title);
    expect(screen.getByText(en.letters.statuses.done)).toBeInTheDocument();
  });
});

describe("letter page polling", () => {
  const flush = () => act(async () => void (await vi.advanceTimersByTimeAsync(0)));
  const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

  it("polling stops when done", async () => {
    vi.useFakeTimers();
    signedInAs("viewer");
    const get = vi
      .spyOn(noticesApi, "getLetter")
      .mockResolvedValueOnce(letter({ reading_status: "queued", events: [] }))
      .mockResolvedValueOnce(letter({ reading_status: "reading", events: [] }))
      .mockResolvedValue(letter());
    renderLetterPage();
    await flush();
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByText(en.letters.queued)).toBeInTheDocument();

    await wait(2999);
    expect(get).toHaveBeenCalledTimes(1); // every 3 s, not sooner
    await wait(1);
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.getByText(en.letters.reading)).toBeInTheDocument();
    await wait(3000);
    expect(get).toHaveBeenCalledTimes(3);
    expect(screen.getByText(event().what)).toBeInTheDocument();

    await wait(60_000);
    expect(get).toHaveBeenCalledTimes(3); // done: no more polling
  });

  it("stops on failed and says why without the server's text", async () => {
    vi.useFakeTimers();
    signedInAs("viewer");
    const get = vi
      .spyOn(noticesApi, "getLetter")
      .mockResolvedValueOnce(letter({ reading_status: "reading", events: [] }))
      .mockResolvedValue(letter({ reading_status: "failed", error_code: "timeout", events: [] }));
    renderLetterPage();
    await flush();
    await wait(3000);
    expect(screen.getByRole("alert")).toHaveTextContent(en.letters.failed.timeout);
    await wait(30_000);
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("stops after 15 minutes, and on unmount", async () => {
    vi.useFakeTimers();
    signedInAs("viewer");
    const get = vi
      .spyOn(noticesApi, "getLetter")
      .mockResolvedValue(letter({ reading_status: "reading", events: [] }));
    const { unmount } = renderLetterPage();
    await flush();
    for (let i = 0; i < 310; i++) await wait(3000); // React re-arms the timer after each load
    const calls = get.mock.calls.length;
    expect(calls).toBeGreaterThan(290);
    expect(calls).toBeLessThanOrEqual(301);
    expect(screen.getByText(en.letters.stillReading)).toBeInTheDocument();
    await wait(60_000);
    expect(get).toHaveBeenCalledTimes(calls);

    // "Check again" polls once more; unmounting then stops it.
    await act(async () => screen.getByRole("button", { name: en.letters.checkAgain }).click());
    await flush();
    expect(get).toHaveBeenCalledTimes(calls + 1);
    unmount();
    await wait(60_000);
    expect(get).toHaveBeenCalledTimes(calls + 1);
  });
});

describe("letter page", () => {
  it("shows each event with its date in both calendars, duty, confidence and source", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(letter());
    renderLetterPage();
    const item = await screen.findByTestId("event-e1");
    expect(item).toHaveTextContent(event().what);
    expect(item).toHaveTextContent(formatDual("2027-03-03", "en"));
    expect(item).toHaveTextContent("20.2.1");
    expect(item).toHaveTextContent(en.events.confidence.high);
    expect(item).toHaveTextContent(en.events.kinds.trigger);
    await userEvent.click(within(item).getByRole("button", { name: /p\. 1/ }));
    expect(within(item).getByRole("link", { name: /Letter 7, p\. 1/ })).toHaveAttribute(
      "href",
      "/documents/doc9?page=1",
    );
    // A viewer decides nothing.
    expect(within(item).queryByRole("button", { name: en.events.confirm })).toBeNull();
    expect(within(item).queryByRole("button", { name: en.events.dismiss })).toBeNull();
  });

  it("shows the date in Arabic with both calendars", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(letter());
    renderLetterPage("ar");
    const item = await screen.findByTestId("event-e1");
    expect(item).toHaveTextContent(formatDual("2027-03-03", "ar"));
    expect(item).toHaveTextContent(ar.events.confidence.high);
  });

  it("received notice shows reply label", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({ events: [event({ kind: "received_notice", duty_clause_ref: "3.7.3" })] }),
    );
    renderLetterPage();
    const item = await screen.findByTestId("event-e1");
    expect(item).toHaveTextContent(en.events.kinds.received_notice);
    expect(item).toHaveTextContent(en.events.replyNeeded);
  });

  it.each(["answer_not_verified", "scanned_needs_claude", "provider_not_passed", "provider_off"])(
    "a letter failed with the new reason %s says it in English and Arabic",
    async (code) => {
      signedInAs("viewer");
      for (const [locale, messages] of [
        ["en", en],
        ["ar", ar],
      ] as const) {
        vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
          letter({ reading_status: "failed", error_code: code, events: [] }),
        );
        const { unmount } = renderLetterPage(locale);
        const said = (messages.letters.failed as Record<string, string>)[code];
        expect(said).toBeTruthy();
        expect(await screen.findByRole("alert")).toHaveTextContent(said);
        unmount();
      }
    },
  );

  it("an unverified reading asks to upload the letter again (the page has no re-read action)", () => {
    expect(en.letters.failed.answer_not_verified).toContain("Upload it again");
    expect(en.letters.failed.answer_not_verified).not.toContain("Read it again");
    expect(ar.letters.failed.answer_not_verified).toContain("ارفعه مرة أخرى");
    expect(ar.letters.failed.answer_not_verified).not.toContain("أعد قراءته");
  });

  it("a letter read through verified quotes names its provider; native or failed shows none", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({ ai_provider: "Acme LLM", ai_verification: "quotes" }),
    );
    const first = renderLetterPage("ar");
    expect(await screen.findByTestId("verified-quotes")).toHaveTextContent(
      "اقتباسات مُتحقَّق منها · Acme LLM",
    );
    first.unmount();
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({ ai_provider: "Claude", ai_verification: "native" }),
    );
    const second = renderLetterPage();
    await screen.findByText(event().what);
    expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
    second.unmount();
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({
        reading_status: "failed",
        error_code: "provider_off",
        events: [],
        ai_provider: "Acme LLM",
        ai_verification: "quotes",
      }),
    );
    renderLetterPage();
    await screen.findByRole("alert");
    expect(screen.queryByTestId("verified-quotes")).not.toBeInTheDocument();
  });

  it("an unknown failure code shows the generic sentence", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({ reading_status: "failed", error_code: "weird_server_thing", events: [] }),
    );
    renderLetterPage();
    expect(await screen.findByRole("alert")).toHaveTextContent(en.letters.failed.generic);
    expect(screen.queryByText(/weird_server_thing/)).toBeNull();
  });

  it("an unknown letter shows the localised not-found message", async () => {
    signedInAs("viewer");
    vi.spyOn(noticesApi, "getLetter").mockRejectedValue(
      new ApiError(404, "Letter not found.", undefined),
    );
    renderLetterPage("ar");
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.letters.notFound);
  });

  it("a contracts manager sees confirm and dismiss on proposed events only", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(
      letter({
        events: [
          event(),
          event({ id: "e2", status: "dismissed", dismiss_reason: "Routine instruction." }),
        ],
      }),
    );
    renderLetterPage();
    const proposed = await screen.findByTestId("event-e1");
    expect(
      await within(proposed).findByRole("button", { name: en.events.confirm }),
    ).toBeInTheDocument();
    const dismissed = screen.getByTestId("event-e2");
    expect(dismissed).toHaveTextContent("Routine instruction.");
    expect(within(dismissed).queryByRole("button", { name: en.events.confirm })).toBeNull();
  });
});

describe("confirming an event", () => {
  async function openConfirm(e: EventView = event()) {
    const onDecided = renderCard(e);
    await userEvent.click(screen.getByRole("button", { name: en.events.confirm }));
    return onDecided;
  }

  it("confirm needs owner", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const confirm = vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(clock());
    const onDecided = await openConfirm();
    const submit = screen.getByRole("button", { name: en.events.confirmSubmit });
    expect(screen.getByLabelText(en.events.form.startDate)).toHaveValue("2027-03-03");
    await screen.findByRole("option", { name: /Ali Hassan/ });
    expect(submit).toBeDisabled();
    expect(screen.getByText(en.events.form.ownerRequired)).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText(en.events.form.owner), "kc-ali");
    expect(submit).toBeEnabled();
    await userEvent.click(submit);

    expect(confirm).toHaveBeenCalledWith("e1", {
      owner_user_id: "kc-ali",
      start_date: "2027-03-03",
      duty_id: null,
    });
    await waitFor(() => expect(onDecided).toHaveBeenCalled());
    expect(onDecided.mock.calls[0][0]).toMatchObject({ id: "e1", status: "confirmed" });
    expect(onDecided.mock.calls[0][1]).toEqual(clock());
  });

  it("shows the start date in both calendars as it is typed", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    await openConfirm();
    const input = screen.getByLabelText(en.events.form.startDate);
    await userEvent.clear(input);
    await userEvent.type(input, "2027-03-10");
    expect(screen.getByTestId("start-dual")).toHaveTextContent(formatDual("2027-03-10", "en"));
  });

  it("an event without a date needs a start date", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const confirm = vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(clock());
    await openConfirm(event({ event_date: null, event_date_display: null }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-sara");
    const submit = screen.getByRole("button", { name: en.events.confirmSubmit });
    expect(screen.getByLabelText(en.events.form.startDate)).toHaveValue("");
    expect(screen.getByText(en.events.form.startRequired)).toBeInTheDocument();
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.events.form.startDate), "2027-03-05");
    await userEvent.click(submit);
    expect(confirm).toHaveBeenCalledWith("e1", {
      owner_user_id: "kc-sara",
      start_date: "2027-03-05",
      duty_id: null,
    });
  });

  it("an event without a matched duty needs one of the current confirmed duties", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    const getRegister = vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
    const confirm = vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(clock());
    await openConfirm(event({ duty_id: null, duty_clause_ref: null }));
    expect(getRegister).toHaveBeenCalledWith("c1");
    const dutySelect = await screen.findByLabelText(en.events.form.duty);
    await screen.findByRole("option", { name: /20\.2\.1/ });
    const options = within(dutySelect)
      .getAllByRole("option")
      .map((o) => o.getAttribute("value"));
    expect(options).toEqual(["", "d1", "d2"]); // not proposed, not an older version
    await userEvent.selectOptions(screen.getByLabelText(en.events.form.owner), "kc-ali");
    const submit = screen.getByRole("button", { name: en.events.confirmSubmit });
    expect(submit).toBeDisabled();
    await userEvent.selectOptions(dutySelect, "d2");
    await userEvent.click(submit);
    expect(confirm).toHaveBeenCalledWith("e1", {
      owner_user_id: "kc-ali",
      start_date: "2027-03-03",
      duty_id: "d2",
    });
  });

  it("a stale duty is refused with a localised message", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "confirmEvent").mockRejectedValue(
      new ApiError(409, "A newer notice register exists.", "stale_duty"),
    );
    await openConfirm();
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    await userEvent.click(screen.getByRole("button", { name: en.events.confirmSubmit }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en.events.errors.stale_duty);
  });

  it.each(["unknown_owner", "start_date_required", "duty_required", "invalid_duty"] as const)(
    "the 422 %s is localised",
    async (code) => {
      vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
      vi.spyOn(noticesApi, "confirmEvent").mockRejectedValue(
        new ApiError(422, "Server sentence.", code),
      );
      await openConfirm();
      await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
      await userEvent.click(screen.getByRole("button", { name: en.events.confirmSubmit }));
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent(en.events.errors[code]);
      expect(alert).not.toHaveTextContent("Server sentence.");
    },
  );

  it("an unavailable user list keeps confirm disabled", async () => {
    const list = vi
      .spyOn(noticesApi, "listDirectoryUsers")
      .mockRejectedValueOnce(new ApiError(503, "Unavailable.", "directory_unavailable"))
      .mockResolvedValue(users);
    await openConfirm();
    expect(await screen.findByText(en.events.form.usersUnavailable)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.events.confirmSubmit })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: en.events.form.retry }));
    await screen.findByRole("option", { name: /Ali Hassan/ });
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("the unavailable user list is localised in Arabic", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockRejectedValue(
      new ApiError(503, "Unavailable.", "directory_unavailable"),
    );
    wrap(<EventCard event={event()} canDecide onDecided={vi.fn()} />, "ar");
    await userEvent.click(screen.getByRole("button", { name: ar.events.confirm }));
    expect(await screen.findByText(ar.events.form.usersUnavailable)).toBeInTheDocument();
  });
});

describe("dismissing an event", () => {
  it("dismiss needs reason", async () => {
    const dismiss = vi
      .spyOn(noticesApi, "dismissEvent")
      .mockResolvedValue(event({ status: "dismissed", dismiss_reason: "Routine." }));
    const onDecided = renderCard(event());
    await userEvent.click(screen.getByRole("button", { name: en.events.dismiss }));
    const submit = screen.getByRole("button", { name: en.events.dismissSubmit });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.events.dismissReason), "   ");
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.events.dismissReason), "Routine.");
    await userEvent.click(submit);
    expect(dismiss).toHaveBeenCalledWith("e1", "Routine.");
    await waitFor(() =>
      expect(onDecided).toHaveBeenCalledWith(
        expect.objectContaining({ status: "dismissed", dismiss_reason: "Routine." }),
      ),
    );
  });

  it("an event already decided is localised", async () => {
    vi.spyOn(noticesApi, "dismissEvent").mockRejectedValue(
      new ApiError(409, "This event has already been decided.", "already_decided"),
    );
    renderCard(event());
    await userEvent.click(screen.getByRole("button", { name: en.events.dismiss }));
    await userEvent.type(screen.getByLabelText(en.events.dismissReason), "No.");
    await userEvent.click(screen.getByRole("button", { name: en.events.dismissSubmit }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en.events.errors.already_decided);
  });
});

describe("letter upload", () => {
  const pdf = () => new File(["%PDF-1.7"], "letter-7.pdf", { type: "application/pdf" });

  async function upload(onUploaded = vi.fn(), contracts = [contract()]) {
    wrap(<LetterUpload projectId="p1" contracts={contracts} onUploaded={onUploaded} />);
    await userEvent.upload(screen.getByLabelText(en.letters.upload.file), pdf());
    await userEvent.click(screen.getByRole("button", { name: en.letters.upload.submit }));
    return onUploaded;
  }

  it("upload blocked message when register not confirmed", async () => {
    vi.spyOn(noticesApi, "uploadLetter").mockRejectedValue(
      new ApiError(409, "Confirm the contract's notice register first.", "register_not_confirmed"),
    );
    await upload();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(en.letters.errors.register_not_confirmed);
    expect(
      within(alert).getByRole("link", { name: en.letters.upload.openRegister }),
    ).toHaveAttribute("href", "/projects/p1/contract?tab=register&contract=c1");
  });

  it.each([
    [409, "duplicate"],
    [413, "too_large"],
    [422, "blank_title"],
  ] as const)("a %s %s is localised", async (status, code) => {
    vi.spyOn(noticesApi, "uploadLetter").mockRejectedValue(
      new ApiError(status, "Server sentence.", code),
    );
    await upload();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(en.letters.errors[code]);
    expect(alert).not.toHaveTextContent("Server sentence.");
  });

  it("a bare 413 from a proxy is still the too-large sentence", async () => {
    vi.spyOn(noticesApi, "uploadLetter").mockRejectedValue(new ApiError(413, null, undefined));
    await upload();
    expect(await screen.findByRole("alert")).toHaveTextContent(en.letters.errors.too_large);
  });

  it("uploads to the chosen contract with the title, or the main contract by default", async () => {
    const up = vi.spyOn(noticesApi, "uploadLetter").mockResolvedValue({
      letter_id: "l9",
      document_id: "doc9",
      contract_id: "c2",
      reading_status: "queued",
    });
    const onUploaded = vi.fn();
    wrap(
      <LetterUpload
        projectId="p1"
        contracts={[contract(), contract({ id: "c2", title: "Subcontract", is_main: false })]}
        onUploaded={onUploaded}
      />,
    );
    expect(screen.getByLabelText(en.letters.upload.contract)).toHaveValue("c1");
    await userEvent.upload(screen.getByLabelText(en.letters.upload.file), pdf());
    await userEvent.type(screen.getByLabelText(en.letters.upload.name), "  Engineer's letter 7 ");
    await userEvent.selectOptions(screen.getByLabelText(en.letters.upload.contract), "c2");
    await userEvent.click(screen.getByRole("button", { name: en.letters.upload.submit }));
    await waitFor(() => expect(onUploaded).toHaveBeenCalled());
    expect(up).toHaveBeenCalledWith("p1", expect.any(File), "Engineer's letter 7", "c2");
  });
});

describe("logging an event by hand", () => {
  it("needs a confirmed duty, what happened and the date, shown in both calendars", async () => {
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
    const add = vi
      .spyOn(noticesApi, "addEvent")
      .mockResolvedValue(event({ id: "m1", source: "manual", letter_id: null, citations: [] }));
    const onCreated = vi.fn();
    wrap(<ManualEvent contracts={[contract()]} onCreated={onCreated} />);
    const dutySelect = await screen.findByLabelText(en.events.manual.duty);
    await screen.findByRole("option", { name: /20\.2\.1/ });
    const submit = screen.getByRole("button", { name: en.events.manual.submit });
    expect(submit).toBeDisabled();

    await userEvent.selectOptions(dutySelect, "d1");
    await userEvent.type(screen.getByLabelText(en.events.manual.what), "Site access was blocked.");
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText(en.events.manual.date), "2027-03-03");
    expect(screen.getByTestId("manual-dual")).toHaveTextContent(formatDual("2027-03-03", "en"));
    await userEvent.click(submit);

    expect(add).toHaveBeenCalledWith("c1", {
      duty_id: "d1",
      what: "Site access was blocked.",
      event_date: "2027-03-03",
    });
    await waitFor(() =>
      expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ id: "m1" })),
    );
  });

  it("says to confirm the register when the contract has no confirmed duties", async () => {
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(
      register({ duties: [duty({ status: "proposed" })], previous_confirmed: [] }),
    );
    wrap(<ManualEvent contracts={[contract()]} onCreated={vi.fn()} />);
    expect(await screen.findByText(en.events.manual.noDuties)).toBeInTheDocument();
  });
});

describe("letters page", () => {
  const summary = (over: Partial<LetterSummary> = {}): LetterSummary => ({
    id: "l1",
    contract_id: "c1",
    document_id: "doc9",
    title: "Letter 7",
    reading_status: "done",
    error_code: null,
    event_count: 2,
    proposed_count: 1,
    created_at: "2027-03-04T09:00:00Z",
    ...over,
  });

  function renderLetters(letters: LetterSummary[] = [summary()], pending: EventView[] = []) {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([
      { id: "p1", name: "Riyadh Metro", code: "RM-1", created_at: "2027-01-01T00:00:00Z" },
    ]);
    vi.spyOn(noticesApi, "listContracts").mockResolvedValue([contract()]);
    vi.spyOn(noticesApi, "listLetters").mockResolvedValue(letters);
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
    vi.spyOn(noticesApi, "listEvents").mockResolvedValue(pending);
    return wrap(
      <Suspense fallback={null}>
        <ProjectLetters id="p1" />
      </Suspense>,
    );
  }

  it("lists the project's letters with their reading status and a link", async () => {
    signedInAs("viewer");
    renderLetters();
    const link = await screen.findByRole("link", { name: "Letter 7" });
    expect(link).toHaveAttribute("href", "/letters/l1");
    expect(within(screen.getByRole("table")).getByText(en.letters.statuses.done)).toBeInTheDocument();
    // A viewer uploads nothing, logs nothing and exports nothing.
    expect(screen.queryByRole("button", { name: en.letters.upload.submit })).toBeNull();
    expect(screen.queryByRole("button", { name: en.events.manual.open })).toBeNull();
    expect(screen.queryByRole("link", { name: en.letters.dismissedCsv })).toBeNull();
  });

  it("contracts managers get the dismissed events CSV per contract", async () => {
    signedInAs("contracts_manager");
    renderLetters();
    const csv = await screen.findByRole("link", { name: en.letters.dismissedCsv });
    expect(csv).toHaveAttribute("href", "/api/contracts/c1/events/dismissed.csv");
    expect(screen.getByRole("button", { name: en.letters.upload.submit })).toBeInTheDocument();
  });

  it("a project user can upload and log an event, but not export", async () => {
    signedInAs("project_user");
    renderLetters([]);
    expect(await screen.findByText(en.letters.empty)).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: en.letters.upload.submit }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.events.manual.open })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: en.letters.dismissedCsv })).toBeNull();
  });
});

describe("pending events", () => {
  const pendingSummary: LetterSummary = {
    id: "l1",
    contract_id: "c1",
    document_id: "doc9",
    title: "Letter 7",
    reading_status: "done",
    error_code: null,
    event_count: 1,
    proposed_count: 1,
    created_at: "2027-03-04T09:00:00Z",
  };
  const manual = event({
    id: "m1",
    letter_id: null,
    source: "manual",
    citations: [],
    confidence: null,
    what: "Site access was blocked.",
  });

  function renderPage(pending: EventView[]) {
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([
      { id: "p1", name: "Riyadh Metro", code: "RM-1", created_at: "2027-01-01T00:00:00Z" },
    ]);
    vi.spyOn(noticesApi, "listContracts").mockResolvedValue([contract()]);
    vi.spyOn(noticesApi, "listLetters").mockResolvedValue([pendingSummary]);
    vi.spyOn(noticesApi, "getRegister").mockResolvedValue(register());
    const list = vi.spyOn(noticesApi, "listEvents").mockResolvedValue(pending);
    const view = wrap(
      <Suspense fallback={null}>
        <ProjectLetters id="p1" />
      </Suspense>,
    );
    return { list, ...view };
  }

  it("a manual event logged and then reloaded still appears, with its actions", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "addEvent").mockResolvedValue(manual);
    const first = renderPage([]);
    expect(await screen.findByText(en.letters.pendingEmpty)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: en.events.manual.open }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.manual.duty), "d1");
    await userEvent.type(screen.getByLabelText(en.events.manual.what), "Site access was blocked.");
    await userEvent.type(screen.getByLabelText(en.events.manual.date), "2027-03-03");
    await userEvent.click(screen.getByRole("button", { name: en.events.manual.submit }));
    expect(await screen.findByTestId("event-m1")).toBeInTheDocument();
    first.unmount();

    // A new visit: the event comes back from the API, still undecided.
    const second = renderPage([manual]);
    const item = await screen.findByTestId("event-m1");
    expect(second.list).toHaveBeenCalledWith("c1", "proposed");
    expect(within(screen.getByTestId("pending-events")).getByTestId("event-m1")).toBe(item);
    expect(item).toHaveTextContent(en.events.manualSource);
    expect(
      await within(item).findByRole("button", { name: en.events.confirm }),
    ).toBeInTheDocument();
    expect(within(item).getByRole("button", { name: en.events.dismiss })).toBeInTheDocument();
  });

  it("lists AI events from letters too, linked to their letter", async () => {
    signedInAs("viewer");
    renderPage([event()]);
    const item = await screen.findByTestId("event-e1");
    expect(within(item).getByRole("link", { name: en.events.openLetter })).toHaveAttribute(
      "href",
      "/letters/l1",
    );
    expect(within(item).queryByRole("button", { name: en.events.confirm })).toBeNull();
  });

  it("hides upload and manual logging when the project has no contracts", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([
      { id: "p1", name: "Riyadh Metro", code: "RM-1", created_at: "2027-01-01T00:00:00Z" },
    ]);
    vi.spyOn(noticesApi, "listContracts").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listLetters").mockResolvedValue([]);
    wrap(
      <Suspense fallback={null}>
        <ProjectLetters id="p1" />
      </Suspense>,
    );
    expect(await screen.findByText(en.letters.empty)).toBeInTheDocument();
    await screen.findByText(en.letters.pendingEmpty);
    expect(screen.queryByRole("button", { name: en.letters.upload.submit })).toBeNull();
    expect(screen.queryByRole("button", { name: en.events.manual.open })).toBeNull();
  });
});

describe("a started clock", () => {
  it("shows the due date in both calendars and the stored calculation", async () => {
    signedInAs("contracts_manager");
    vi.spyOn(noticesApi, "getLetter").mockResolvedValue(letter());
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue(users);
    vi.spyOn(noticesApi, "confirmEvent").mockResolvedValue(clock());
    renderLetterPage();
    const item = await screen.findByTestId("event-e1");
    await userEvent.click(await within(item).findByRole("button", { name: en.events.confirm }));
    await userEvent.selectOptions(await screen.findByLabelText(en.events.form.owner), "kc-ali");
    await userEvent.click(screen.getByRole("button", { name: en.events.confirmSubmit }));
    const started = await within(item).findByTestId("clock-started");
    expect(started).toHaveTextContent(clock().due_dual_en as string);
    expect(started).toHaveTextContent(clock().explanation_en as string);
    expect(within(item).queryByTestId("non-working-day")).toBeNull();
    expect(item).toHaveTextContent(en.events.statuses.confirmed);
  });

  it("warns when the due date falls on a non-working day, in Arabic too", () => {
    wrap(
      <EventCard
        event={event({ status: "confirmed" })}
        canDecide={false}
        onDecided={vi.fn()}
        clock={clock({ falls_on_non_working_day: true })}
      />,
      "ar",
    );
    const started = screen.getByTestId("clock-started");
    expect(started).toHaveTextContent(clock().due_dual_ar as string);
    expect(started).toHaveTextContent(clock().explanation_ar as string);
    expect(started).not.toHaveTextContent(clock().explanation_en as string);
    expect(screen.getByTestId("non-working-day")).toHaveTextContent(ar.events.nonWorkingDay);
  });
});

describe("helpers and strings", () => {
  it("current confirmed duties are those of the latest version with any", () => {
    expect(currentConfirmedDuties(register()).map((d) => d.id)).toEqual(["d1", "d2"]);
    const reread = register({
      duties: [duty({ id: "n1", version: 3, status: "proposed" })],
      previous_confirmed: [duty({ id: "d1" }), duty({ id: "old", version: 1 })],
    });
    expect(currentConfirmedDuties(reread).map((d) => d.id)).toEqual(["d1"]);
    expect(currentConfirmedDuties(register({ duties: [], previous_confirmed: [] }))).toEqual([]);
  });

  it("current confirmed duties follow the version the backend names (R25)", () => {
    // Version 2 is still under review: version 1 stays in use, not v2 partly confirmed.
    const reviewing = register({
      duties: [duty({ id: "n1", version: 2 }), duty({ id: "n2", version: 2, status: "proposed" })],
      previous_confirmed: [duty({ id: "old", version: 1 })],
      current_version: 1,
    });
    expect(currentConfirmedDuties(reviewing).map((d) => d.id)).toEqual(["old"]);
    expect(currentConfirmedDuties({ ...reviewing, current_version: 2 }).map((d) => d.id)).toEqual([
      "n1",
    ]);
  });

  const keys = (o: object, prefix = ""): string[] =>
    Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" && v !== null ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
    );

  it.each(["letters", "events"] as const)("%s has the same keys in en and ar", (section) => {
    expect(keys(ar[section]).sort()).toEqual(keys(en[section]).sort());
  });

  it("letters belong to Contracts", async () => {
    const { activeKeyForPath } = await import("@/lib/nav");
    expect(activeKeyForPath("/letters/l1")).toBe("documents");
    expect(activeKeyForPath("/projects/p1/contract")).toBe("projects");
  });
});
