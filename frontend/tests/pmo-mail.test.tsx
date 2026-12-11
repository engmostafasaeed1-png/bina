import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PmoChangeRecordsPage from "@/app/[locale]/(portal)/projects/[id]/change-records/page";
import PmoCorrespondencePage from "@/app/[locale]/(portal)/projects/[id]/correspondence/page";
import PmoMailPage from "@/app/[locale]/(portal)/projects/[id]/correspondence/[mailId]/page";
import { formatDual } from "@/lib/hijri";
import {
  pmoApi,
  replyOverdue,
  type ChangeRecordView,
  type MailDetail,
  type MailView,
} from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/correspondence",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";

function wrap(ui: React.ReactElement, locale: Locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui)}
    </NextIntlClientProvider>,
  );
}

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const mail = (over: Partial<MailView> = {}): MailView => ({
  id: "m1",
  project_id: "p1",
  mail_number: "PRJ-COR-0001",
  mail_type_raw: "Letter",
  category: "letter",
  direction: "incoming",
  subject: "Access to level 3",
  from_user: "Sara Ali",
  from_org: "Gulf Engineering",
  to_users: ["Omar Khan"],
  to_orgs: ["Acme Contracting", "Riyadh PMC"],
  cc: [],
  sent_on: "2027-01-04",
  sent_at: "2027-01-04T09:30:00",
  response_required_by: null,
  in_reply_to: null,
  thread_ref: null,
  thread_root: "PRJ-COR-0001",
  status_raw: "Open",
  attachment_count: 0,
  has_reply: false,
  ...over,
});

const SUMMARY = {
  awaiting: 5,
  due_7d: 2,
  in_month: 7,
  out_month: 3,
  month_from: "2027-03-01",
  month_to: "2027-03-31",
};

const RECORD_SUMMARY = {
  open: 6,
  overdue: 2,
  claimed: [{ currency: "SAR", amount: "1250000.50" }],
  approved: [
    { currency: "SAR", amount: "1000000.00" },
    { currency: "USD", amount: "5000.00" },
  ],
};

/**
 * Stubs fetch with an empty page (and the cards' figures) and returns the list URLs asked for;
 * `.summary()` returns the cards' ones.
 */
function stubEmptyPages() {
  const fetchMock = vi.fn(async (url: string) =>
    new Response(
      JSON.stringify(
        url.includes("/pmo/mail/summary")
          ? SUMMARY
          : url.includes("/pmo/change-records/summary")
            ? RECORD_SUMMARY
            : { items: [], total: 0 },
      ),
      { status: 200 },
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
  const all = () => fetchMock.mock.calls.map((c) => new URL((c as unknown as [string])[0], "http://x"));
  return Object.assign(() => all().filter((u) => !u.pathname.endsWith("/summary")), {
    summary: () => all().filter((u) => u.pathname.endsWith("/summary")),
  });
}

/** The register beside a mail's page: one other mail. */
function mockRegister() {
  return vi
    .spyOn(pmoApi, "listMail")
    .mockResolvedValue({ items: [mail({ id: "m9", mail_number: "PRJ-COR-0009" })], total: 1 });
}

/** Each mail's page: the mail of the register with that id, with no attachments or thread. */
function mockMailDetails() {
  return vi.spyOn(pmoApi, "getMail").mockImplementation(async (id) => {
    // the register's mocked answer, read without counting as a call
    const register = vi.mocked(pmoApi.listMail).getMockImplementation();
    const listed = register ? await register("p1", {}, 0) : { items: [] as MailView[] };
    const m = listed.items.find((x) => x.id === id) ?? mail({ id });
    return { ...m, attachments: [], thread: [] };
  });
}

// Overdue compares with the user's day: it is fixed at 10 March 2027. Only Date is faked, so
// user events and waitFor keep their real timers.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2027, 2, 10, 12, 0));
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("PMO correspondence", () => {
  it("mail filters build query", async () => {
    const urls = stubEmptyPages();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    expect(await screen.findByText(en.pmo.mail.empty)).toBeInTheDocument();
    // nothing chosen: no filter is sent
    expect(urls()[0].pathname).toBe("/api/projects/p1/pmo/mail");
    expect([...urls()[0].searchParams.keys()]).toEqual(["limit"]);

    const form = screen.getByRole("form", { name: en.pmo.mail.filters.title });
    const f = en.pmo.mail.filters;
    await userEvent.selectOptions(within(form).getByLabelText(f.category), "notice");
    await userEvent.selectOptions(within(form).getByLabelText(f.direction), "incoming");
    await userEvent.type(within(form).getByLabelText(f.fromOrg), " Gulf ");
    await userEvent.type(within(form).getByLabelText(f.sentFrom), "2027-01-01");
    await userEvent.type(within(form).getByLabelText(f.sentTo), "2027-01-31");
    await userEvent.type(within(form).getByLabelText(f.search), "slab");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));

    await waitFor(() => expect(urls()).toHaveLength(2));
    const query = urls()[1].searchParams;
    expect(Object.fromEntries(query)).toEqual({
      category: "notice",
      direction: "incoming",
      from_org: "Gulf",
      sent_from: "2027-01-01",
      sent_to: "2027-01-31",
      q: "slab",
      limit: "50",
    });

    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.clear }));
    await waitFor(() => expect(urls()).toHaveLength(3));
    expect([...urls()[2].searchParams.keys()]).toEqual(["limit"]);
  });

  it("lists number, subject, organisations, dates and attachments", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [mail({ attachment_count: 2, response_required_by: "2027-04-10" })],
      total: 1,
    });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    const [row] = await screen.findAllByTestId("mail-row");
    const card = within(row).getByRole("link");
    expect(card).toHaveAttribute("href", "/projects/p1/correspondence/m1");
    expect(card).toHaveTextContent("PRJ-COR-0001 · Access to level 3");
    expect(card).toHaveTextContent("Gulf Engineering → Acme Contracting, Riyadh PMC");
    expect(card).toHaveTextContent(formatDual("2027-01-04", "en"));
    expect(card).toHaveTextContent(`${en.pmo.mail.columns.replyBy}: ${formatDual("2027-04-10", "en")}`);
    expect(within(row).getByTestId("attachment-count")).toHaveTextContent("2");
  });

  it("reply overdue shown in words", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [
        mail({ id: "late", mail_number: "N-1", response_required_by: "2020-02-01" }),
        mail({
          id: "answered",
          mail_number: "N-2",
          response_required_by: "2020-02-01",
          has_reply: true,
        }),
        mail({ id: "future", mail_number: "N-3", response_required_by: "2027-04-01" }),
        mail({ id: "none", mail_number: "N-4" }),
      ],
      total: 4,
    });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    const rows = await screen.findAllByTestId("mail-row");
    expect(within(rows[0]).getByTestId("reply-overdue")).toHaveTextContent(en.pmo.mail.overdue);
    for (const row of rows.slice(1)) expect(within(row).queryByTestId("reply-overdue")).toBeNull();
  });

  it("a reply-by date of today is not overdue yet", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [mail({ response_required_by: "2027-03-10" })],
      total: 1,
    });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("mail-row");
    await screen.findByTestId("mail-detail");
    expect(screen.queryByTestId("reply-overdue")).toBeNull();
  });

  it("lists the mail as cards in the labelled region, the first mail beside them", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [
        mail({ response_required_by: "2027-03-01" }),
        mail({ id: "m2", mail_number: "PRJ-COR-0002", subject: "Slab pour" }),
      ],
      total: 2,
    });
    const get = mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    const region = await screen.findByRole("region", { name: en.pmo.mail.title });
    const cards = within(region).getAllByRole("link");
    expect(cards).toHaveLength(2);
    // the first mail is shown by default: it looks chosen on wide screens, but is not current
    expect(cards[0]).not.toHaveAttribute("aria-current");
    expect(cards[0]).toHaveClass("lg:border-lapis");
    expect(cards[1]).not.toHaveAttribute("aria-current");
    // choosing another card goes to its address
    expect(cards[1]).toHaveAttribute("href", "/projects/p1/correspondence/m2");

    // the detail: what the mail page showed
    const detail = await screen.findByTestId("mail-detail");
    expect(within(detail).getByRole("heading", { level: 2 })).toHaveTextContent(
      "PRJ-COR-0001 · Access to level 3",
    );
    const f = en.pmo.mail.detail.fields;
    for (const label of [f.category, f.mailType, f.direction, f.from, f.to, f.sent, f.replyBy, f.status]) {
      expect(within(detail).getByText(label)).toBeInTheDocument();
    }
    expect(within(detail).getByTestId("reply-overdue")).toBeInTheDocument();
    expect(within(detail).getByText(en.pmo.mail.detail.noAttachments)).toBeInTheDocument();
    expect(within(detail).getByRole("heading", { name: en.pmo.mail.detail.thread })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 50));
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("m1");
  });

  it("one search box: the server search, in the filter form", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("mail-row");
    const [box] = screen.getAllByRole("searchbox");
    expect(screen.getAllByRole("searchbox")).toHaveLength(1);
    const form = screen.getByRole("form", { name: en.pmo.mail.filters.title });
    expect(within(form).getByRole("searchbox", { name: en.pmo.mail.filters.search })).toBe(box);
    expect(box).toHaveClass("min-h-11");
  });

  it("the filters, search and page live in the address and survive choosing a mail", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence?category=notice&q=slab&offset=50");
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [mail(), mail({ id: "m2", mail_number: "PRJ-COR-0002", subject: "Slab pour" })],
      total: 120,
    });
    mockMailDetails();
    const address = new URLSearchParams("category=notice&q=slab&offset=50");
    const atAddress = (ui: React.ReactElement) => (
      <SearchParamsContext.Provider value={address as never}>{ui}</SearchParamsContext.Provider>
    );
    const view = wrap(atAddress(<PmoCorrespondencePage params={params({ id: "p1" })} />));
    const region = await screen.findByRole("region", { name: en.pmo.mail.title });
    expect(list).toHaveBeenCalledWith("p1", { category: "notice", q: "slab" }, 50);
    const keep = "?category=notice&q=slab&offset=50";
    expect(within(region).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([
      `/projects/p1/correspondence/m1${keep}`,
      `/projects/p1/correspondence/m2${keep}`,
    ]);
    // the form shows what is applied
    const form = screen.getByRole("form", { name: en.pmo.mail.filters.title });
    expect(within(form).getByLabelText(en.pmo.mail.filters.category)).toHaveValue("notice");
    view.unmount();

    // the mail's address, with the same query: the same list beside it, and the way back keeps it
    list.mockClear();
    wrap(atAddress(<PmoMailPage params={params({ id: "p1", mailId: "m2" })} />));
    await screen.findByTestId("mail-detail");
    expect(list).toHaveBeenCalledWith("p1", { category: "notice", q: "slab" }, 50);
    expect(screen.getByRole("link", { name: en.pmo.mail.detail.back })).toHaveAttribute(
      "href",
      `/projects/p1/correspondence${keep}`,
    );
  });

  it("the filter form follows the address on Back and Forward, dropping what was typed", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence?category=notice");
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    mockMailDetails();
    const at = (query: string) => (
      <NextIntlClientProvider locale="en" messages={en}>
        <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
          {withEntitlements(<PmoCorrespondencePage params={params({ id: "p1" })} />)}
        </SearchParamsContext.Provider>
      </NextIntlClientProvider>
    );
    const view = render(at("category=notice"));
    await screen.findAllByTestId("mail-row");
    const f = en.pmo.mail.filters;
    const form = () => screen.getByRole("form", { name: f.title });
    // typed, not applied
    await userEvent.type(within(form()).getByLabelText(f.fromOrg), "Acme");
    await userEvent.selectOptions(within(form()).getByLabelText(f.category), "letter");
    // the address moves (Back): the form shows its filters again
    window.history.replaceState(null, "", "/projects/p1/correspondence?category=instruction");
    view.rerender(at("category=instruction"));
    await waitFor(() =>
      expect(within(form()).getByLabelText(f.category)).toHaveValue("instruction"),
    );
    expect(within(form()).getByLabelText(f.fromOrg)).toHaveValue("");
  });

  it("Apply and Clear keep the form, its focus and what was typed", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence");
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("mail-row");
    const f = en.pmo.mail.filters;
    const form = screen.getByRole("form", { name: f.title });
    await userEvent.type(within(form).getByLabelText(f.fromOrg), "Gulf");
    const apply = within(form).getByRole("button", { name: en.pmo.filters.apply });
    await userEvent.click(apply);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { from_org: "Gulf" }, 0));
    expect(apply).toBeInTheDocument();
    expect(apply).toHaveFocus();
    expect(within(form).getByLabelText(f.fromOrg)).toHaveValue("Gulf");
    const clear = within(form).getByRole("button", { name: en.pmo.filters.clear });
    await userEvent.click(clear);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}, 0));
    expect(clear).toBeInTheDocument();
    expect(clear).toHaveFocus();
    expect(screen.getByRole("form", { name: f.title })).toBe(form);
  });

  it("a failed reload keeps the register under the notice", async () => {
    const list = vi
      .spyOn(pmoApi, "listMail")
      .mockResolvedValueOnce({ items: [mail()], total: 120 })
      .mockRejectedValue(new Error("offline"));
    vi.spyOn(pmoApi, "getMail").mockResolvedValue({ ...mail(), attachments: [], thread: [] });
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("mail-row");
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: en.pmo.mail.title })).getAllByTestId("mail-row"),
    ).toHaveLength(1);
  });

  it("applying a filter or turning the page writes the address, the page back to 1 on a filter", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence");
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 120 });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("mail-row");
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}, 50));
    expect(window.location.search).toBe("?offset=50");
    const form = screen.getByRole("form", { name: en.pmo.mail.filters.title });
    await userEvent.selectOptions(within(form).getByLabelText(en.pmo.mail.filters.category), "notice");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { category: "notice" }, 0));
    expect(window.location.search).toBe("?category=notice");
  });

  it("a mail's address shows the register and that mail together", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [mail(), mail({ id: "m2", mail_number: "PRJ-COR-0002", subject: "Slab pour" })],
      total: 2,
    });
    const get = mockMailDetails();
    wrap(<PmoMailPage params={params({ id: "p1", mailId: "m2" })} />);
    const region = await screen.findByRole("region", { name: en.pmo.mail.title });
    await waitFor(() =>
      expect(within(region).getByRole("link", { current: true })).toHaveAttribute(
        "href",
        "/projects/p1/correspondence/m2",
      ),
    );
    const detail = await screen.findByTestId("mail-detail");
    expect(within(detail).getByRole("heading", { level: 2 })).toHaveTextContent("Slab pour");
    expect(screen.getByRole("link", { name: en.pmo.mail.detail.back })).toHaveAttribute(
      "href",
      "/projects/p1/correspondence",
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("m2");
  });

  it("an empty register shows the empty state and asks for no mail", async () => {
    stubEmptyPages();
    const get = vi.spyOn(pmoApi, "getMail");
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />);
    expect(await screen.findByRole("heading", { name: en.pmo.mail.empty })).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });

  it("replyOverdue compares with the given day", () => {
    const m = mail({ response_required_by: "2027-03-10" });
    expect(replyOverdue(m, "2027-03-10")).toBe(false);
    expect(replyOverdue(m, "2027-03-11")).toBe(true);
    expect(replyOverdue({ ...m, has_reply: true }, "2027-03-11")).toBe(false);
  });

  it("thread in date order", async () => {
    const detail: MailDetail = {
      ...mail({
        id: "m2",
        mail_number: "PRJ-COR-0002",
        subject: "Re: Access to level 3",
        direction: "outgoing",
        from_org: "Acme Contracting",
        to_orgs: ["Gulf Engineering"],
        sent_on: "2027-01-06",
        in_reply_to: "PRJ-COR-0001",
        attachment_count: 1,
      }),
      attachments: [{ document_id: "d1", title: "Reply letter", filename: "PRJ-COR-0002.pdf" }],
      thread: [
        {
          id: "m3",
          mail_number: "PRJ-COR-0003",
          subject: "Re: Re: Access",
          sent_on: "2027-01-09",
          direction: "incoming",
        },
        {
          id: "m1",
          mail_number: "PRJ-COR-0001",
          subject: "Access to level 3",
          sent_on: "2027-01-04",
          direction: "incoming",
        },
        {
          id: "m2",
          mail_number: "PRJ-COR-0002",
          subject: "Re: Access to level 3",
          sent_on: "2027-01-06",
          direction: "outgoing",
        },
      ],
    };
    vi.spyOn(pmoApi, "getMail").mockResolvedValue(detail);
    mockRegister();
    wrap(<PmoMailPage params={params({ id: "p1", mailId: "m2" })} />);
    const items = await within(await screen.findByTestId("mail-thread")).findAllByTestId(
      "thread-item",
    );
    expect(items.map((i) => i.textContent?.match(/PRJ-COR-\d+/)?.[0])).toEqual([
      "PRJ-COR-0001",
      "PRJ-COR-0002",
      "PRJ-COR-0003",
    ]);
    expect(items[1]).toHaveAttribute("aria-current", "true");
    expect(within(items[1]).queryByRole("link")).toBeNull();
    expect(within(items[0]).getByRole("link", { name: "PRJ-COR-0001" })).toHaveAttribute(
      "href",
      "/projects/p1/correspondence/m1",
    );
    expect(items[0]).toHaveTextContent(formatDual("2027-01-04", "en"));
    expect(items[1]).toHaveTextContent(en.pmo.directions.outgoing);

    // the fields and the PDF, which opens in the document viewer
    expect(screen.getByText(en.pmo.mail.detail.fields.inReplyTo).nextSibling).toHaveTextContent(
      "PRJ-COR-0001",
    );
    expect(screen.getByRole("link", { name: "Reply letter" })).toHaveAttribute(
      "href",
      "/documents/d1",
    );
  });

  it("the mail page marks an unanswered mail overdue", async () => {
    vi.spyOn(pmoApi, "getMail").mockResolvedValue({
      ...mail({ response_required_by: "2027-03-01" }),
      attachments: [],
      thread: [],
    });
    mockRegister();
    wrap(<PmoMailPage params={params({ id: "p1", mailId: "m1" })} />);
    expect(await screen.findByTestId("reply-overdue")).toHaveTextContent(en.pmo.mail.overdue);
    expect(screen.getByText(en.pmo.mail.detail.noAttachments)).toBeInTheDocument();
  });

  it("a mail of another project is not shown under this one", async () => {
    vi.spyOn(pmoApi, "getMail").mockResolvedValue({
      ...mail({ project_id: "p2", subject: "Elsewhere" }),
      attachments: [],
      thread: [],
    });
    mockRegister();
    wrap(<PmoMailPage params={params({ id: "p1", mailId: "m1" })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(en.pmo.mail.detail.notFound);
    expect(screen.queryByText("Elsewhere")).toBeNull();
  });

  it("the project id compares without regard to case", async () => {
    vi.spyOn(pmoApi, "getMail").mockResolvedValue({
      ...mail({ project_id: "AB12-CD", subject: "Ours" }),
      attachments: [],
      thread: [],
    });
    mockRegister();
    wrap(<PmoMailPage params={params({ id: "ab12-cd", mailId: "m1" })} />);
    expect(await screen.findByText("PRJ-COR-0001 · Ours")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("the not-in-this-project notice clears on the next mail", async () => {
    vi.spyOn(pmoApi, "getMail").mockImplementation(async (id) => ({
      ...mail({
        id,
        project_id: id === "m-other" ? "p2" : "p1",
        subject: id === "m-other" ? "Elsewhere" : "Ours",
      }),
      attachments: [],
      thread: [],
    }));
    mockRegister();
    const ui = (mailId: string) => (
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(<PmoMailPage params={params({ id: "p1", mailId })} />)}
      </NextIntlClientProvider>
    );
    const { rerender } = render(ui("m-other"));
    expect(await screen.findByRole("alert")).toHaveTextContent(en.pmo.mail.detail.notFound);
    rerender(ui("m-ours"));
    expect(await screen.findByText("PRJ-COR-0001 · Ours")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("arabic layout is rtl", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({
      items: [mail({ response_required_by: "2020-02-01" })],
      total: 1,
    });
    mockMailDetails();
    wrap(<PmoCorrespondencePage params={params({ id: "p1" })} />, "ar");
    const [row] = await screen.findAllByTestId("mail-row");
    expect(screen.getByTestId("mail-list")).toHaveAttribute("dir", "rtl");
    // the arrow points the way Arabic reads, and the list uses the Arabic comma
    expect(row).toHaveTextContent("Gulf Engineering ← Acme Contracting، Riyadh PMC");
    expect(row).toHaveTextContent(formatDual("2027-01-04", "ar"));
    expect(within(row).getByTestId("reply-overdue")).toHaveTextContent(ar.pmo.mail.overdue);
    expect(row).toHaveTextContent(ar.pmo.mail.columns.replyBy);
    expect(screen.getByRole("option", { name: ar.pmo.directions.incoming })).toBeInTheDocument();
  });
});

/** The value beside a field's label in a detail's field list. */
const value = (scope: HTMLElement, label: string) =>
  within(scope).getByText(label).nextElementSibling as HTMLElement;

const record = (over: Partial<ChangeRecordView> = {}): ChangeRecordView => ({
  id: "r1",
  project_id: "p1",
  bp_type: "Change Order",
  category: "change_order",
  record_number: "CO-001",
  title: "Extra rebar at core",
  status_raw: "Approved",
  created_on: "2027-02-01",
  due_on: "2027-02-15",
  amount: "125000.50",
  approved_amount: "120000.00",
  currency: "SAR",
  cost_code: "03-200",
  references: ["PRJ-COR-0003"],
  aconex_mail_ref: null,
  ...over,
});

describe("PMO change records", () => {
  it("filters by type, category and status", async () => {
    const urls = stubEmptyPages();
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    expect(await screen.findByText(en.pmo.changes.empty)).toBeInTheDocument();
    expect(urls()[0].pathname).toBe("/api/projects/p1/pmo/change-records");

    const form = screen.getByRole("form", { name: en.pmo.changes.filters.title });
    const f = en.pmo.changes.filters;
    await userEvent.type(within(form).getByLabelText(f.bpType), "Change Order");
    await userEvent.selectOptions(within(form).getByLabelText(f.category), "variation");
    await userEvent.type(within(form).getByLabelText(f.status), "Approved");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));

    await waitFor(() => expect(urls()).toHaveLength(2));
    expect(Object.fromEntries(urls()[1].searchParams)).toEqual({
      bp_type: "Change Order",
      category: "variation",
      status: "Approved",
      limit: "50",
    });
  });

  it("shows amounts as money and the category in words", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7", category: "variation" })],
      total: 2,
    });
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />, "ar");
    const region = await screen.findByRole("region", { name: ar.pmo.changes.title });
    const cards = within(region).getAllByRole("listitem");
    const money = (v: number) =>
      new Intl.NumberFormat("ar-u-nu-latn", { style: "currency", currency: "SAR" }).format(v);
    expect(cards[0]).toHaveTextContent(ar.pmo.bpCategories.change_order);
    expect(cards[1]).toHaveTextContent(ar.pmo.bpCategories.variation);
    // the first record's fields beside the list, as the table's columns showed them
    const detail = screen.getByTestId("change-record-detail");
    const c = ar.pmo.changes.columns;
    expect(value(detail, c.amount).textContent).toBe(money(125000.5));
    expect(value(detail, c.approved).textContent).toBe(money(120000));
    expect(value(detail, c.created)).toHaveTextContent(formatDual("2027-02-01", "ar"));
    expect(detail).toHaveTextContent(ar.pmo.bpCategories.change_order);
  });

  it("lists the records as cards, the first one's fields beside them", async () => {
    const list = vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7", title: "Slab", status_raw: "Open" })],
      total: 2,
    });
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    const region = await screen.findByRole("region", { name: en.pmo.changes.title });
    const cards = within(region).getAllByRole("link");
    expect(cards[0]).toHaveTextContent("CO-001 · Extra rebar at core");
    expect(cards[0]).toHaveTextContent("Approved");
    // shown by default: looks chosen on wide screens, but is not current
    expect(cards[0]).not.toHaveAttribute("aria-current");
    expect(cards[0]).toHaveClass("lg:border-lapis");
    expect(cards[1]).not.toHaveAttribute("aria-current");
    // choosing another card selects it on the same page
    expect(cards[1]).toHaveAttribute("href", "/projects/p1/change-records?record=r2");

    const detail = screen.getByTestId("change-record-detail");
    expect(within(detail).getByRole("heading", { level: 2 })).toHaveTextContent(
      "CO-001 · Extra rebar at core",
    );
    const c = en.pmo.changes.columns;
    for (const label of [c.bpType, c.created, c.due, c.amount, c.approved]) {
      expect(within(detail).getByText(label)).toBeInTheDocument();
    }
    expect(value(detail, c.bpType)).toHaveTextContent("Change Order");
    expect(value(detail, c.due)).toHaveTextContent(formatDual("2027-02-15", "en"));
    expect(detail).toHaveTextContent("Approved");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("?record= selects that record and shows the way back to the list", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7", title: "Slab" })],
      total: 2,
    });
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        <SearchParamsContext.Provider value={new URLSearchParams("record=r2") as never}>
          {withEntitlements(<PmoChangeRecordsPage params={params({ id: "p1" })} />)}
        </SearchParamsContext.Provider>
      </NextIntlClientProvider>,
    );
    const region = await screen.findByRole("region", { name: en.pmo.changes.title });
    expect(within(region).getByRole("link", { current: true })).toHaveTextContent("V-7 · Slab");
    expect(
      within(screen.getByTestId("change-record-detail")).getByRole("heading", { level: 2 }),
    ).toHaveTextContent("V-7 · Slab");
    expect(screen.getByRole("link", { name: en.pmo.changes.backToList })).toHaveAttribute(
      "href",
      "/projects/p1/change-records",
    );
  });

  it("one search box: the server search, in the filter form", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({ items: [record()], total: 1 });
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("change-row");
    expect(screen.getAllByRole("searchbox")).toHaveLength(1);
    const form = screen.getByRole("form", { name: en.pmo.changes.filters.title });
    expect(within(form).getByRole("searchbox", { name: en.pmo.changes.filters.search })).toHaveClass(
      "min-h-11",
    );
  });

  /** The page at an address: the query in Next's search params and in the window's location. */
  function atAddress(query: string) {
    window.history.replaceState(null, "", `/projects/p1/change-records?${query}`);
    return wrap(
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        <PmoChangeRecordsPage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
  }

  it("the filters, search and page live in the address, and cards keep them", async () => {
    const list = vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7", title: "Slab" })],
      total: 120,
    });
    atAddress("bp_type=Change+Order&q=rebar&offset=50&record=r2");
    const region = await screen.findByRole("region", { name: en.pmo.changes.title });
    expect(list).toHaveBeenCalledWith("p1", { bp_type: "Change Order", q: "rebar" }, 50);
    expect(within(region).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([
      "/projects/p1/change-records?bp_type=Change+Order&q=rebar&offset=50&record=r1",
      "/projects/p1/change-records?bp_type=Change+Order&q=rebar&offset=50&record=r2",
    ]);
    expect(within(region).getByRole("link", { current: true })).toHaveTextContent("V-7");
    expect(screen.getByRole("link", { name: en.pmo.changes.backToList })).toHaveAttribute(
      "href",
      "/projects/p1/change-records?bp_type=Change+Order&q=rebar&offset=50",
    );
    const form = screen.getByRole("form", { name: en.pmo.changes.filters.title });
    expect(within(form).getByLabelText(en.pmo.changes.filters.bpType)).toHaveValue("Change Order");
  });

  it("the record filter form follows the address on Back and Forward", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({ items: [record()], total: 1 });
    const at = (query: string) => (
      <NextIntlClientProvider locale="en" messages={en}>
        <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
          {withEntitlements(<PmoChangeRecordsPage params={params({ id: "p1" })} />)}
        </SearchParamsContext.Provider>
      </NextIntlClientProvider>
    );
    window.history.replaceState(null, "", "/projects/p1/change-records?status=Open");
    const view = render(at("status=Open"));
    await screen.findAllByTestId("change-row");
    const f = en.pmo.changes.filters;
    const form = () => screen.getByRole("form", { name: f.title });
    const status = () => within(form()).getByLabelText(f.status, { exact: false });
    const search = () => within(form()).getByRole("searchbox", { name: f.search });
    expect(status()).toHaveValue("Open");
    // typed, not applied
    await userEvent.clear(status());
    await userEvent.type(status(), "Closed");
    await userEvent.type(search(), "rebar");
    // the address moves (Forward): the form shows its filters again
    window.history.replaceState(null, "", "/projects/p1/change-records?status=Approved");
    view.rerender(at("status=Approved"));
    await waitFor(() => expect(status()).toHaveValue("Approved"));
    expect(search()).toHaveValue("");
  });

  it("Apply and Clear keep the record filter form, its focus and what was typed", async () => {
    window.history.replaceState(null, "", "/projects/p1/change-records");
    const list = vi
      .spyOn(pmoApi, "listChangeRecords")
      .mockResolvedValue({ items: [record()], total: 1 });
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("change-row");
    const f = en.pmo.changes.filters;
    const form = screen.getByRole("form", { name: f.title });
    const status = within(form).getByLabelText(f.status, { exact: false });
    await userEvent.type(status, "Open");
    const apply = within(form).getByRole("button", { name: en.pmo.filters.apply });
    await userEvent.click(apply);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { status: "Open" }, 0));
    expect(apply).toBeInTheDocument();
    expect(apply).toHaveFocus();
    expect(status).toHaveValue("Open");
    const clear = within(form).getByRole("button", { name: en.pmo.filters.clear });
    await userEvent.click(clear);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}, 0));
    expect(clear).toBeInTheDocument();
    expect(clear).toHaveFocus();
    expect(screen.getByRole("form", { name: f.title })).toBe(form);
  });

  it("a chosen record not on this page is said, with no card current and a way to clear it", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7" })],
      total: 2,
    });
    atAddress("status=Open&record=gone");
    const notice = await screen.findByTestId("record-not-on-page");
    expect(notice).toHaveTextContent(en.pmo.changes.notOnPage);
    expect(screen.queryByTestId("change-record-detail")).toBeNull();
    const region = screen.getByRole("region", { name: en.pmo.changes.title });
    expect(within(region).queryByRole("link", { current: true })).toBeNull();
    for (const card of within(region).getAllByRole("link")) {
      expect(card).not.toHaveClass("lg:border-lapis");
    }
    expect(within(notice).getByRole("link", { name: en.pmo.changes.backToList })).toHaveAttribute(
      "href",
      "/projects/p1/change-records?status=Open",
    );
  });

  it("applying a filter or turning the page drops the chosen record", async () => {
    const list = vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record(), record({ id: "r2", record_number: "V-7" })],
      total: 120,
    });
    atAddress("record=r2");
    await screen.findByTestId("change-record-detail");
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}, 50));
    expect(window.location.search).toBe("?offset=50");

    window.history.replaceState(null, "", "/projects/p1/change-records?record=r2&offset=50");
    const form = screen.getByRole("form", { name: en.pmo.changes.filters.title });
    await userEvent.type(within(form).getByLabelText(en.pmo.changes.filters.status), "Open");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { status: "Open" }, 0));
    expect(window.location.search).toBe("?status=Open");
  });

  it("with a record chosen and nothing listed, the filters stay reachable", async () => {
    stubEmptyPages();
    atAddress("status=Nope&record=r2");
    expect(await screen.findByRole("heading", { name: en.pmo.changes.empty })).toBeInTheDocument();
    const form = screen.getByRole("form", { name: en.pmo.changes.filters.title });
    expect(form.parentElement).not.toHaveClass("hidden");
  });

  it("announces loading beside the skeleton", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockReturnValue(new Promise(() => {}));
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    expect(await screen.findByRole("status")).toHaveTextContent(en.pmo.changes.loading);
  });

  it("a failed reload keeps the list under the notice", async () => {
    const list = vi
      .spyOn(pmoApi, "listChangeRecords")
      .mockResolvedValueOnce({ items: [record()], total: 120 })
      .mockRejectedValue(new Error("offline"));
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    await screen.findAllByTestId("change-row");
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getAllByTestId("change-row")).toHaveLength(1);
  });

  it("an empty list shows the empty state", async () => {
    stubEmptyPages();
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    expect(await screen.findByRole("heading", { name: en.pmo.changes.empty })).toBeInTheDocument();
    expect(screen.queryByTestId("change-record-detail")).toBeNull();
  });

  it("pages through the records", async () => {
    const list = vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({
      items: [record()],
      total: 120,
    });
    wrap(<PmoChangeRecordsPage params={params({ id: "p1" })} />);
    expect(await screen.findByText("1–50 of 120")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", {}, 50));
  });
});

describe("correspondence cards", () => {
  const registerMock = () =>
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
  const summaryMock = () => vi.spyOn(pmoApi, "getMailSummary").mockResolvedValue(SUMMARY);

  it("shows the four figures, and asks for them with only category, from_org and q", async () => {
    window.history.replaceState(
      null,
      "",
      "/projects/p1/correspondence?category=notice&from_org=Gulf&q=slab&status=awaiting&offset=50",
    );
    registerMock();
    mockMailDetails();
    const cards = summaryMock();
    const address = new URLSearchParams(
      "category=notice&from_org=Gulf&q=slab&status=awaiting&offset=50",
    );
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
    const strip = await screen.findByRole("region", { name: en.pmo.mail.summaryLabel });
    const buttons = await within(strip).findAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual([
      `${en.summary.mail.awaiting}5`,
      `${en.summary.mail.due7d}2`,
      `${en.summary.mail.inMonth}7`,
      `${en.summary.mail.outMonth}3`,
    ]);
    expect(cards).toHaveBeenCalledWith("p1", { category: "notice", from_org: "Gulf", q: "slab" });
    // the filter the address carries marks its card
    expect(buttons[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("the requests of the summary carry only category, from_org and q", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence");
    const urls = stubEmptyPages();
    window.history.replaceState(null, "", "/projects/p1/correspondence?category=notice&status=awaiting&q=x");
    const address = new URLSearchParams("category=notice&status=awaiting&q=x");
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
    await waitFor(() => expect(urls.summary()).toHaveLength(1));
    expect(urls.summary()[0].pathname).toBe("/api/projects/p1/pmo/mail/summary");
    expect(Object.fromEntries(urls.summary()[0].searchParams)).toEqual({ category: "notice", q: "x" });
    await waitFor(() => expect(urls()).toHaveLength(1));
    expect(Object.fromEntries(urls()[0].searchParams)).toEqual({
      category: "notice",
      status: "awaiting",
      q: "x",
      limit: "50",
    });
  });

  it("clicking Waiting for our reply sets ?status=awaiting and drops the page", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence?q=slab&offset=50&direction=incoming");
    const list = registerMock();
    mockMailDetails();
    summaryMock();
    const address = new URLSearchParams("q=slab&offset=50&direction=incoming");
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
    const card = await screen.findByRole("button", { name: new RegExp(en.summary.mail.awaiting) });
    await userEvent.click(card);
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith("p1", { q: "slab", status: "awaiting" }, 0),
    );
    const now = new URLSearchParams(window.location.search);
    expect(now.get("status")).toBe("awaiting");
    expect(now.has("offset")).toBe(false);
    expect(now.has("direction")).toBe(false);
    expect(card).toHaveAttribute("aria-pressed", "true");
    // clicking again lifts it
    await userEvent.click(card);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { q: "slab" }, 0));
    expect(new URLSearchParams(window.location.search).has("status")).toBe(false);
  });

  it("the month cards set the direction and the month's days", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence?offset=50");
    const list = registerMock();
    mockMailDetails();
    summaryMock();
    const address = new URLSearchParams("offset=50");
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: new RegExp(en.summary.mail.outMonth) }),
    );
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith(
        "p1",
        { direction: "outgoing", sent_from: "2027-03-01", sent_to: "2027-03-31" },
        0,
      ),
    );
    expect(new URLSearchParams(window.location.search).has("offset")).toBe(false);
  });

  it("ignores a status or due the address does not allow", async () => {
    window.history.replaceState(null, "", "/projects/p1/correspondence?status=bogus&due=3d");
    const list = registerMock();
    mockMailDetails();
    summaryMock();
    const address = new URLSearchParams("status=bogus&due=3d");
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
    await screen.findAllByTestId("mail-row");
    expect(list).toHaveBeenCalledWith("p1", {}, 0);
  });
});

describe("change record cards", () => {
  const listMock = () =>
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({ items: [record()], total: 1 });
  const summaryMock = () =>
    vi.spyOn(pmoApi, "getChangeRecordSummary").mockResolvedValue(RECORD_SUMMARY);
  const at = (query: string) => {
    window.history.replaceState(null, "", `/projects/p1/change-records${query}`);
    return new URLSearchParams(query);
  };
  const open = (address: URLSearchParams, locale: Locale = "en") =>
    wrap(
      <SearchParamsContext.Provider value={address as never}>
        <PmoChangeRecordsPage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
      locale,
    );

  it("shows open and overdue as buttons and the two amounts display-only", async () => {
    listMock();
    summaryMock();
    open(at(""));
    const strip = await screen.findByRole("region", { name: en.pmo.changes.summaryLabel });
    await within(strip).findByText(en.summary.changes.open);
    const buttons = within(strip).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual([
      `${en.summary.changes.open}6`,
      `${en.summary.changes.overdue}2`,
    ]);
    for (const label of [en.summary.changes.claimed, en.summary.changes.approved]) {
      const card = within(strip).getByText(label).parentElement as HTMLElement;
      expect(card.closest("button")).toBeNull();
      expect(card.closest("[aria-pressed]")).toBeNull();
    }
    const money = (v: number, c: string) =>
      new Intl.NumberFormat("en-u-nu-latn", { style: "currency", currency: c }).format(v);
    expect(strip.textContent).toContain(money(1250000.5, "SAR"));
    expect(strip.textContent).toContain(money(1000000, "SAR"));
    expect(strip.textContent).toContain(money(5000, "USD"));
  });

  it("clicking Overdue sets ?overdue=1, drops the page and presses the card", async () => {
    const list = listMock();
    summaryMock();
    open(at("?q=slab&offset=50&open=1"));
    const card = await screen.findByRole("button", { name: new RegExp(en.summary.changes.overdue) });
    await userEvent.click(card);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { q: "slab", overdue: "1" }, 0));
    const now = new URLSearchParams(window.location.search);
    expect(now.get("overdue")).toBe("1");
    expect(now.has("offset")).toBe(false);
    expect(now.has("open")).toBe(false);
    expect(card).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(card);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { q: "slab" }, 0));
    expect(new URLSearchParams(window.location.search).has("overdue")).toBe(false);
  });

  it("a new filter shows the cards loading, not the previous figures, until its summary is in", async () => {
    listMock();
    let finish!: (s: typeof RECORD_SUMMARY) => void;
    vi.spyOn(pmoApi, "getChangeRecordSummary")
      .mockResolvedValueOnce(RECORD_SUMMARY)
      .mockReturnValueOnce(new Promise((res) => (finish = res)));
    open(at(""));
    const strip = await screen.findByRole("region", { name: en.pmo.changes.summaryLabel });
    await within(strip).findByText(en.summary.changes.open);
    const f = en.pmo.changes.filters;
    const form = screen.getByRole("form", { name: f.title });
    await userEvent.type(within(form).getByRole("searchbox", { name: f.search }), "slab");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));
    await waitFor(() => expect(within(strip).getByTestId("skeleton-cards")).toBeInTheDocument());
    expect(within(strip).queryAllByRole("button")).toHaveLength(0);
    finish({ ...RECORD_SUMMARY, open: 1 });
    const card = await within(strip).findByRole("button", {
      name: new RegExp(en.summary.changes.open),
    });
    expect(card).toHaveTextContent(`${en.summary.changes.open}1`);
  });

  it("clicking Open sets ?open=1", async () => {
    const list = listMock();
    summaryMock();
    open(at("?offset=50"));
    const card = await screen.findByRole("button", { name: new RegExp(en.summary.changes.open) });
    await userEvent.click(card);
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { open: "1" }, 0));
    expect(new URLSearchParams(window.location.search).has("offset")).toBe(false);
    expect(card).toHaveAttribute("aria-pressed", "true");
  });

  it("a fresh link shows its filtered list and the pressed card", async () => {
    const list = listMock();
    const cards = summaryMock();
    open(at("?overdue=1&created_from=2027-01-01&created_to=2027-02-28&bp_type=Variation%20Order"));
    const card = await screen.findByRole("button", { name: new RegExp(en.summary.changes.overdue) });
    expect(card).toHaveAttribute("aria-pressed", "true");
    expect(list).toHaveBeenCalledWith(
      "p1",
      {
        bp_type: "Variation Order",
        overdue: "1",
        created_from: "2027-01-01",
        created_to: "2027-02-28",
      },
      0,
    );
    // the cards follow the other filters, not the card's own
    expect(cards).toHaveBeenCalledWith("p1", {
      bp_type: "Variation Order",
      created_from: "2027-01-01",
      created_to: "2027-02-28",
    });
  });

  it("ignores values the address may not carry", async () => {
    const list = listMock();
    summaryMock();
    open(at("?overdue=yes&created_from=soon&created_to=2027-02-30"));
    await screen.findAllByTestId("change-row");
    expect(list).toHaveBeenCalledWith("p1", {}, 0);
  });

  it("ignores a date range whose start is after its end", async () => {
    const list = listMock();
    summaryMock();
    open(at("?created_from=2027-03-01&created_to=2027-02-01"));
    await screen.findAllByTestId("change-row");
    expect(list).toHaveBeenCalledWith("p1", {}, 0);
  });

  it("the date range is a filter of the form", async () => {
    const urls = stubEmptyPages();
    open(at(""));
    const form = await screen.findByRole("form", { name: en.pmo.changes.filters.title });
    await userEvent.type(within(form).getByLabelText(en.pmo.changes.filters.createdFrom), "2027-01-01");
    await userEvent.type(within(form).getByLabelText(en.pmo.changes.filters.createdTo), "2027-01-31");
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));
    await waitFor(() => expect(urls()).toHaveLength(2));
    expect(Object.fromEntries(urls()[1].searchParams)).toEqual({
      created_from: "2027-01-01",
      created_to: "2027-01-31",
      limit: "50",
    });
  });

  it("in Arabic the figures use Latin digits", async () => {
    listMock();
    summaryMock();
    open(at(""), "ar");
    const strip = await screen.findByRole("region", { name: ar.pmo.changes.summaryLabel });
    const buttons = await within(strip).findAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual([
      `${ar.summary.changes.open}6`,
      `${ar.summary.changes.overdue}2`,
    ]);
    expect(strip.textContent).not.toMatch(/[٠-٩]/);
  });

  it("an empty project shows zeros, not a blank strip", async () => {
    vi.spyOn(pmoApi, "listChangeRecords").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(pmoApi, "getChangeRecordSummary").mockResolvedValue({
      open: 0,
      overdue: 0,
      claimed: [],
      approved: [],
    });
    open(at(""));
    const strip = await screen.findByRole("region", { name: en.pmo.changes.summaryLabel });
    const buttons = await within(strip).findAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual([
      `${en.summary.changes.open}0`,
      `${en.summary.changes.overdue}0`,
    ]);
    expect(within(strip).getAllByText("0")).toHaveLength(4);
  });

  it("junk values in the address never reach the list or the cards", async () => {
    const list = listMock();
    const cards = summaryMock();
    open(
      at(
        "?category=foo&open=2&overdue=yes&created_from=2026-13-40&created_to=bad&bp_type=Variation%20Order&status=Open",
      ),
    );
    await screen.findAllByTestId("change-row");
    expect(list).toHaveBeenCalledWith("p1", { bp_type: "Variation Order", status: "Open" }, 0);
    expect(cards).toHaveBeenCalledWith("p1", { bp_type: "Variation Order" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("drops a reversed created range", async () => {
    const list = listMock();
    summaryMock();
    open(at("?created_from=2027-03-01&created_to=2027-01-01&q=slab"));
    await screen.findAllByTestId("change-row");
    expect(list).toHaveBeenCalledWith("p1", { q: "slab" }, 0);
  });

  it("a real status Open is the exact status, apart from the Open card", async () => {
    const list = listMock();
    summaryMock();
    open(at("?status=open"));
    const card = await screen.findByRole("button", { name: new RegExp(en.summary.changes.open) });
    expect(list).toHaveBeenCalledWith("p1", { status: "open" }, 0);
    expect(card).toHaveAttribute("aria-pressed", "false");
  });
});

describe("correspondence junk links and status", () => {
  const openAt = (query: string) => {
    window.history.replaceState(null, "", `/projects/p1/correspondence${query}`);
    return wrap(
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        <PmoCorrespondencePage params={params({ id: "p1" })} />
      </SearchParamsContext.Provider>,
    );
  };

  it("junk values never reach the list or the cards", async () => {
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    const cards = vi.spyOn(pmoApi, "getMailSummary").mockResolvedValue(SUMMARY);
    mockMailDetails();
    openAt("?category=foo&direction=sideways&sent_from=2026-13-40&sent_to=x&status=maybe&due=9d&q=slab");
    await screen.findAllByTestId("mail-row");
    expect(list).toHaveBeenCalledWith("p1", { q: "slab" }, 0);
    expect(cards).toHaveBeenCalledWith("p1", { q: "slab" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("drops a reversed sent range", async () => {
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    vi.spyOn(pmoApi, "getMailSummary").mockResolvedValue(SUMMARY);
    mockMailDetails();
    openAt("?sent_from=2027-03-01&sent_to=2027-01-01");
    await screen.findAllByTestId("mail-row");
    expect(list).toHaveBeenCalledWith("p1", {}, 0);
  });

  it("the status select reaches Replied", async () => {
    const list = vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    vi.spyOn(pmoApi, "getMailSummary").mockResolvedValue(SUMMARY);
    mockMailDetails();
    openAt("");
    await screen.findAllByTestId("mail-row");
    const f = en.pmo.mail.filters;
    const form = screen.getByRole("form", { name: f.title });
    await userEvent.selectOptions(within(form).getByLabelText(f.status), f.statusReplied);
    await userEvent.click(within(form).getByRole("button", { name: en.pmo.filters.apply }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", { status: "replied" }, 0));
    expect(new URLSearchParams(window.location.search).get("status")).toBe("replied");
  });

  it("shows no card buttons until the summary is in", async () => {
    vi.spyOn(pmoApi, "listMail").mockResolvedValue({ items: [mail()], total: 1 });
    vi.spyOn(pmoApi, "getMailSummary").mockReturnValue(new Promise(() => {}));
    mockMailDetails();
    openAt("");
    await screen.findAllByTestId("mail-row");
    const strip = screen.getByRole("region", { name: en.pmo.mail.summaryLabel });
    expect(within(strip).queryAllByRole("button")).toHaveLength(0);
  });
});
