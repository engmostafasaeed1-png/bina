import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LicencePage from "@/app/[locale]/(portal)/admin/licence/page";
import { localeDirection } from "@/i18n/routing";
import { formatDual } from "@/lib/hijri";
import type { LicenceStatusView, LicenceView, SeatsView } from "@/lib/licence-api";
import { summariseLicence } from "@/lib/summaries/licence";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const NOTICES = "notices_claims";

function licenceView(over: Partial<LicenceView> = {}): LicenceView {
  return {
    licence_id: "L-1",
    customer_name: "Acme Builders",
    edition: "saas",
    seat_mode: "pooled",
    modules: [NOTICES, "tender_analysis"],
    seats: 5,
    starts_on: "2026-01-01",
    ends_on: "2026-12-31",
    grace_days: 30,
    issued_at: "2025-12-20T08:00:00Z",
    notes: "",
    accepted_at: "2025-12-21T08:00:00Z",
    warnings: [],
    ...over,
  };
}

function statusView(over: Partial<LicenceStatusView> = {}): LicenceStatusView {
  return {
    status: "active",
    days_left: 37,
    grace_ends_on: null,
    current: licenceView(),
    pending: [],
    history: [],
    dev_licence: false,
    ...over,
  };
}

function seatsView(over: Partial<SeatsView> = {}): SeatsView {
  return {
    seat_mode: "pooled",
    usage: [{ seat_key: "pooled", used: 2, allowed: 5, over_by: 0 }],
    users: [
      {
        user_id: "u-sara",
        name: "Sara Engineer",
        email: "sara@acme.test",
        roles: ["engineer"],
        needs_seat: true,
        seats: ["pooled"],
        in_directory: true,
      },
      {
        user_id: "u-omar",
        name: "Omar Reader",
        email: "omar@acme.test",
        roles: ["viewer"],
        needs_seat: false,
        seats: [],
        in_directory: true,
      },
      {
        user_id: "u-lina",
        name: "Lina Planner",
        email: "lina@acme.test",
        roles: ["engineer"],
        needs_seat: true,
        seats: [],
        in_directory: true,
      },
      {
        user_id: "u-gone",
        name: "u-gone",
        email: "",
        roles: [],
        needs_seat: false,
        seats: ["pooled"],
        in_directory: false,
      },
    ],
    ...over,
  };
}

type Reply = { status?: number; body?: unknown };
type Replies = { licence: Reply; seats: Reply; assign: Reply; upload: Reply };
const calls: { method: string; path: string }[] = [];

function mockApi(over: Partial<Replies> = {}) {
  const replies: Replies = {
    licence: { body: statusView() },
    seats: { body: seatsView() },
    assign: { status: 204 },
    upload: { status: 201, body: licenceView() },
    ...over,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const path = url.replace(/^\/api/, "");
      calls.push({ method, path });
      let reply: Reply = { status: 200, body: {} };
      if (path === "/licence" && method === "GET") reply = replies.licence;
      else if (path === "/licence" && method === "POST") reply = replies.upload;
      else if (path === "/licence/seats") reply = replies.seats;
      else if (path.startsWith("/licence/seats/")) reply = replies.assign;
      const status = reply.status ?? 200;
      return new Response(status === 204 ? null : JSON.stringify(reply.body ?? {}), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
}

function screenFor(locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <div lang={locale} dir={localeDirection(locale)} data-testid="frame">
        {withEntitlements(<LicencePage />)}
      </div>
    </NextIntlClientProvider>,
  );
}

async function loaded() {
  await screen.findByTestId("licence-summary");
  await screen.findByTestId("seat-usage");
  await screen.findByTestId("seat-users");
}

const refreshed = () => calls.some((c) => c.path === "/me/entitlements");

beforeEach(() => {
  calls.length = 0;
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("licence screen", () => {
  it("shows used over allowed per module", async () => {
    mockApi({
      licence: {
        body: statusView({
          current: licenceView({
            seat_mode: "per_module",
            seats: { [NOTICES]: 5, tender_analysis: 3 },
          }),
        }),
      },
      seats: {
        body: seatsView({
          seat_mode: "per_module",
          usage: [
            { seat_key: NOTICES, used: 2, allowed: 5, over_by: 0 },
            { seat_key: "tender_analysis", used: 3, allowed: 3, over_by: 0 },
          ],
          users: [],
        }),
      },
    });
    screenFor();
    await loaded();
    const rows = within(screen.getByTestId("seat-usage")).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Notices and claims");
    expect(rows[1]).toHaveTextContent("2 / 5");
    expect(rows[2]).toHaveTextContent("Tender analysis");
    expect(rows[2]).toHaveTextContent("3 / 3");
  });

  it("shows a single pooled row, the summary and both calendars", async () => {
    mockApi();
    screenFor();
    await loaded();
    const summary = screen.getByTestId("licence-summary");
    expect(summary).toHaveTextContent("Acme Builders");
    expect(summary).toHaveTextContent("Pooled seats");
    expect(summary).toHaveTextContent("Active");
    expect(summary).toHaveTextContent(formatDual("2026-01-01", "en"));
    expect(summary).toHaveTextContent(formatDual("2026-12-31", "en"));
    const rows = within(screen.getByTestId("seat-usage")).getAllByRole("row");
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent("2 / 5");
  });

  it("over limit disables new seat toggles and shows free N", async () => {
    mockApi({
      seats: {
        body: seatsView({ usage: [{ seat_key: "pooled", used: 7, allowed: 5, over_by: 2 }] }),
      },
    });
    screenFor();
    await loaded();
    expect(screen.getByTestId("seat-usage")).toHaveTextContent("Over limit — free 2 seats");
    const sara = screen.getByRole("switch", { name: /Sara Engineer/ });
    const lina = screen.getByRole("switch", { name: /Lina Planner/ });
    expect(lina).toBeDisabled(); // would add a seat
    expect(sara).toBeEnabled(); // frees one
  });

  it("toggle calls assign then refreshes", async () => {
    mockApi();
    screenFor();
    await loaded();
    await userEvent.click(screen.getByRole("switch", { name: /Lina Planner/ }));
    await waitFor(() =>
      expect(calls).toContainEqual({ method: "PUT", path: "/licence/seats/u-lina/pooled" }),
    );
    await waitFor(() => expect(refreshed()).toBe(true));
    const put = calls.findIndex((c) => c.method === "PUT");
    expect(calls.findIndex((c) => c.path === "/me/entitlements")).toBeGreaterThan(put);
  });

  it("freeing a seat calls delete then refreshes", async () => {
    mockApi();
    screenFor();
    await loaded();
    await userEvent.click(screen.getByRole("switch", { name: /Sara Engineer/ }));
    await waitFor(() =>
      expect(calls).toContainEqual({ method: "DELETE", path: "/licence/seats/u-sara/pooled" }),
    );
    await waitFor(() => expect(refreshed()).toBe(true));
  });

  it("a refused seat change shows the localised code", async () => {
    mockApi({
      assign: { status: 409, body: { detail: "English", code: "seat_limit_reached" } },
    });
    screenFor();
    await loaded();
    await userEvent.click(screen.getByRole("switch", { name: /Lina Planner/ }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(en.licence.admin.errors.seat_limit_reached);
    expect(alert).not.toHaveTextContent("English");
  });

  it("a down directory says so", async () => {
    mockApi({
      seats: { status: 503, body: { detail: "English", code: "directory_unavailable" } },
    });
    screenFor();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      en.licence.admin.errors.directory_unavailable,
    );
  });

  it("upload refusal shows localised wrong_tenant", async () => {
    mockApi({
      upload: { status: 422, body: { detail: "English text", code: "wrong_tenant" } },
    });
    screenFor();
    await loaded();
    const file = new File(["x"], "acme.bina-licence", { type: "application/octet-stream" });
    await userEvent.upload(screen.getByTestId("licence-file"), file);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(en.licence.admin.refusals.wrong_tenant);
    expect(alert).not.toHaveTextContent("English text");
  });

  it("a successful upload shows warnings and refreshes", async () => {
    mockApi({
      upload: { status: 201, body: licenceView({ warnings: ["Unknown module 'foo' ignored"] }) },
    });
    screenFor();
    await loaded();
    await userEvent.upload(
      screen.getByTestId("licence-file"),
      new File(["x"], "acme.bina-licence"),
    );
    expect(await screen.findByTestId("upload-result")).toHaveTextContent("foo");
    await waitFor(() => expect(refreshed()).toBe(true));
  });

  it("viewer row has no toggle", async () => {
    mockApi();
    screenFor();
    await loaded();
    const omar = screen.getByTestId("seat-user-u-omar");
    expect(omar).toHaveTextContent("View only — no seat needed");
    expect(within(omar).queryByRole("switch")).toBeNull();
    const gone = screen.getByTestId("seat-user-u-gone");
    expect(gone).toHaveTextContent("No longer in the directory");
    // it still holds a seat, which an admin can free
    expect(within(gone).getByRole("switch")).toBeChecked();
  });

  it("pending licence shown with start date", async () => {
    mockApi({
      licence: {
        body: statusView({
          pending: [
            licenceView({ licence_id: "L-2", starts_on: "2027-01-01", ends_on: "2027-12-31" }),
          ],
        }),
      },
    });
    screenFor();
    await loaded();
    const pending = screen.getByTestId("licence-pending");
    expect(pending).toHaveTextContent("Starts");
    expect(pending).toHaveTextContent(formatDual("2027-01-01", "en"));
  });

  it("has one h1; the seat usage, people and history tables carry captions", async () => {
    mockApi({
      licence: { body: statusView({ history: [licenceView({ licence_id: "L-0" })] }) },
    });
    screenFor();
    await loaded();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.licence.admin.title);
    expect(screen.getAllByRole("table")).toHaveLength(3);
    for (const table of screen.getAllByRole("table")) {
      expect(table.querySelector("caption")?.textContent).toBeTruthy();
    }
    expect(screen.getByRole("table", { name: en.licence.admin.usage.title })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: en.licence.admin.users.title })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: en.licence.admin.history.title })).toBeInTheDocument();
  });

  it("history lists earlier licences", async () => {
    mockApi({
      licence: {
        body: statusView({
          history: [licenceView({ licence_id: "L-0", customer_name: "Old Acme" })],
        }),
      },
    });
    screenFor();
    await loaded();
    expect(screen.getByTestId("licence-history")).toHaveTextContent("L-0");
  });

  it("a non-admin sees the localised forbidden message", async () => {
    mockApi({
      licence: { status: 403, body: { detail: "English", code: "forbidden" } },
      seats: { status: 403, body: { detail: "English", code: "forbidden" } },
    });
    screenFor();
    const alerts = await screen.findAllByRole("alert");
    expect(alerts[0]).toHaveTextContent(en.documents.errors.codes.forbidden);
    await waitFor(() => expect(calls.filter((c) => c.method === "GET")).toHaveLength(2));
    expect(screen.queryByTestId("licence-file")).toBeNull();
    expect(screen.queryByTestId("seat-users")).toBeNull();
  });

  it("arabic layout is rtl", async () => {
    mockApi();
    screenFor("ar");
    await loaded();
    expect(screen.getByTestId("frame")).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(ar.licence.admin.title);
    expect(screen.getByTestId("seat-user-u-omar")).toHaveTextContent(ar.licence.admin.viewerNoSeat);
    expect(screen.getByTestId("licence-summary")).toHaveTextContent(formatDual("2026-12-31", "ar"));
  });
});

describe("licence cards", () => {
  const sevenOfTen = () =>
    seatsView({ usage: [{ seat_key: "pooled", used: 7, allowed: 10, over_by: 0 }] });
  const strip = (messages: typeof en | typeof ar = en) =>
    screen.getByRole("region", { name: messages.licence.admin.cardsLabel });
  const card = (name: string) => within(strip()).getByText(name).closest("div")!.parentElement!;

  it("summarises 7 of 10 seats, 12 days ahead and 2 modules", () => {
    expect(summariseLicence(statusView({ days_left: 12 }), sevenOfTen())).toEqual({
      used: 7,
      free: 3,
      daysLeft: 12,
      modulesOn: 2,
    });
  });

  it("counts days from the end date, negative once ended, null without a licence", () => {
    expect(summariseLicence(statusView({ days_left: 0 }), sevenOfTen()).daysLeft).toBe(0);
    expect(summariseLicence(statusView({ days_left: -3 }), sevenOfTen()).daysLeft).toBe(-3);
    expect(summariseLicence(statusView({ current: null }), sevenOfTen())).toEqual({
      used: 7,
      free: 3,
      daysLeft: null,
      modulesOn: 0,
    });
  });

  it("adds the rows of a per-module licence and never reports negative free seats", () => {
    const seats = seatsView({
      usage: [
        { seat_key: NOTICES, used: 6, allowed: 5, over_by: 1 },
        { seat_key: "tender_analysis", used: 1, allowed: 3, over_by: 0 },
      ],
    });
    expect(summariseLicence(statusView(), seats)).toMatchObject({ used: 7, free: 2 });
  });

  it("the page shows 7, 3, 12 and 2, display-only", async () => {
    mockApi({ licence: { body: statusView({ days_left: 12 }) }, seats: { body: sevenOfTen() } });
    screenFor();
    await loaded();
    expect(card(en.summary.licence.used)).toHaveTextContent("7");
    expect(card(en.summary.licence.free)).toHaveTextContent("3");
    expect(card(en.summary.licence.daysLeft)).toHaveTextContent("12");
    expect(card(en.summary.licence.modules)).toHaveTextContent("2");
    expect(within(strip()).queryAllByRole("button")).toHaveLength(0);
    expect(within(strip()).queryAllByRole("link")).toHaveLength(0);
  });

  it("says the licence has ended instead of showing a bare negative figure", async () => {
    mockApi({ licence: { body: statusView({ days_left: -3 }) }, seats: { body: sevenOfTen() } });
    screenFor();
    await loaded();
    expect(card(en.summary.licence.daysLeft)).toHaveTextContent(en.summary.licence.ended);
  });

  it("follows the backend's days left, not the browser's clock", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2031-06-01T12:00:00"));
    try {
      mockApi({ licence: { body: statusView({ days_left: 5 }) }, seats: { body: sevenOfTen() } });
      screenFor();
      await loaded();
      expect(card(en.summary.licence.daysLeft)).toHaveTextContent("5");
      expect(card(en.summary.licence.daysLeft)).not.toHaveTextContent(en.summary.licence.ended);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says the licence ends today when 0 days are left", async () => {
    mockApi({ licence: { body: statusView({ days_left: 0 }) }, seats: { body: sevenOfTen() } });
    screenFor();
    await loaded();
    expect(card(en.summary.licence.daysLeft)).toHaveTextContent(en.summary.licence.endsToday);
    expect(card(en.summary.licence.daysLeft)).not.toHaveTextContent(en.summary.licence.ended);
  });

  it("shows Latin digits in Arabic", async () => {
    mockApi({ licence: { body: statusView({ days_left: 12 }) }, seats: { body: sevenOfTen() } });
    screenFor("ar");
    await loaded();
    const text = strip(ar).textContent ?? "";
    expect(text).toMatch(/12/);
    expect(text).not.toMatch(/[٠-٩]/);
  });
});
