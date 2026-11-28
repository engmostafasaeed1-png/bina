import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LinksPanel } from "@/components/pmo/LinksPanel";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import type { Entitlements } from "@/lib/entitlements";
import {
  PICKER_DEBOUNCE_MS,
  PICKER_LIMIT,
  POLL_LIMIT_MS,
  POLL_MS,
  pmoApi,
  type LinkItem,
  type LinkPage,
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

const link = (over: Partial<LinkItem> = {}): LinkItem => ({
  id: "l1",
  kind: "activity_cost_element",
  status: "proposed",
  basis: "code_match",
  confidence: "high",
  reason: "The activity code A1010 holds the cost code C-100.",
  left: { type: "activity", id: "A1010", label: "A1010 — Pour level 3 slab" },
  right: { type: "cost_element", id: "e1", label: "C-100 — Concrete works" },
  ...over,
});

const LINKS: LinkItem[] = [
  link(),
  link({
    id: "l2",
    basis: "ai",
    confidence: "medium",
    reason: "Both name the level 3 slab.",
    left: { type: "activity", id: "A1020", label: "A1020 — Level 3 slab rebar" },
    right: { type: "cost_element", id: "e2", label: "C-200 — Steel" },
  }),
  link({
    id: "l3",
    kind: "mail_unifier",
    basis: "reference_match",
    confidence: "low",
    reason: null,
    left: { type: "mail", id: "m1", label: "TA-LTR-0042 — Variation request 7" },
    right: { type: "unifier_record", id: "r1", label: "CO-007 — Extra slab works" },
  }),
];

const linkPage = (over: Partial<LinkPage> = {}): LinkPage => ({
  items: LINKS,
  total: LINKS.length,
  proposing: false,
  ai_unavailable: false,
  ai_error: null,
  ai_warning: null,
  ai_pairs_not_sent: null,
  ...over,
});

function mockApi(first: Partial<LinkPage> = {}, later?: Partial<LinkPage>) {
  return vi
    .spyOn(pmoApi, "listLinks")
    .mockResolvedValue(linkPage(later ?? first))
    .mockResolvedValueOnce(linkPage(first));
}

const page = (locale: Locale = "en", ent?: Entitlements) =>
  wrap(<LinksPanel projectId="p1" />, locale, ent);

const t = en.pmo.links;

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockReset();
});

describe("PMO links", () => {
  it("rows show both ends, basis, confidence and reason in words", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    const rows = await screen.findAllByTestId("link-row");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("A1010 — Pour level 3 slab");
    expect(rows[0]).toHaveTextContent("C-100 — Concrete works");
    expect(rows[0]).toHaveTextContent("↔");
    expect(rows[0]).toHaveTextContent(t.basis.code_match);
    expect(rows[0]).toHaveTextContent(t.confidence.high);
    expect(rows[0]).toHaveTextContent("The activity code A1010 holds the cost code C-100.");
    expect(rows[2]).toHaveTextContent(t.basis.reference_match);
    expect(rows[2]).toHaveTextContent(t.confidence.low);
  });

  it("ai rows labelled", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    const rows = await screen.findAllByTestId("link-row");
    expect(within(rows[1]).getByTestId("ai-badge")).toHaveTextContent("Suggested by Claude");
    expect(within(rows[0]).queryByTestId("ai-badge")).toBeNull();
    expect(within(rows[2]).queryByTestId("ai-badge")).toBeNull();
  });

  it("ai rows labelled in Arabic", async () => {
    signedInAs("viewer");
    mockApi();
    page("ar");
    const rows = await screen.findAllByTestId("link-row");
    expect(within(rows[1]).getByTestId("ai-badge")).toHaveTextContent(ar.pmo.links.aiBadge);
  });

  it("tabs and the kind filter ask for that status and kind", async () => {
    signedInAs("viewer");
    const list = mockApi();
    page();
    await screen.findAllByTestId("link-row");
    expect(list).toHaveBeenLastCalledWith("p1", { status: "proposed", kind: "" }, 0);
    expect(screen.getByRole("tab", { name: t.tabs.proposed })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await userEvent.click(screen.getByRole("tab", { name: t.tabs.confirmed }));
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith("p1", { status: "confirmed", kind: "" }, 0),
    );
    await userEvent.selectOptions(
      screen.getByRole("combobox", { name: t.kindFilter }),
      "mail_unifier",
    );
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith("p1", { status: "confirmed", kind: "mail_unifier" }, 0),
    );
    await userEvent.click(screen.getByRole("tab", { name: t.tabs.rejected }));
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith("p1", { status: "rejected", kind: "mail_unifier" }, 0),
    );
  });

  it("bulk confirm sends selected ids", async () => {
    signedInAs("project_user");
    const list = mockApi();
    const confirm = vi
      .spyOn(pmoApi, "confirmLinks")
      .mockResolvedValue({ confirmed: 2, ignored: 0 });
    page();
    const rows = await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(within(rows[0]).getByRole("checkbox"));
    await userEvent.click(within(rows[2]).getByRole("checkbox"));
    expect(screen.getByTestId("bulk-bar")).toHaveTextContent("2 selected");
    // a confirm, not the page's main action: dark, while Propose stays brass
    expect(screen.getByRole("button", { name: t.bulk.confirm })).toHaveClass("bg-nav");
    await userEvent.click(screen.getByRole("button", { name: t.bulk.confirm }));
    expect(confirm).toHaveBeenCalledWith("p1", ["l1", "l3"]);
    expect(await screen.findByTestId("bulk-result")).toHaveTextContent("2 links confirmed.");
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("select all on the page selects every row, and clears them", async () => {
    signedInAs("project_user");
    mockApi();
    const confirm = vi
      .spyOn(pmoApi, "confirmLinks")
      .mockResolvedValue({ confirmed: 2, ignored: 1 });
    page();
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    const all = screen.getByRole("checkbox", { name: t.selectAll });
    await userEvent.click(all);
    expect(screen.getByTestId("bulk-bar")).toHaveTextContent("3 selected");
    await userEvent.click(all);
    expect(screen.queryByTestId("bulk-bar")).toBeNull();
    await userEvent.click(all);
    await userEvent.click(screen.getByRole("button", { name: t.bulk.confirm }));
    expect(confirm).toHaveBeenCalledWith("p1", ["l1", "l2", "l3"]);
    // ids someone else decided first are left alone, and the screen says so
    expect(await screen.findByTestId("bulk-result")).toHaveTextContent(
      "2 links confirmed. 1 link was already decided and is left as it was.",
    );
  });

  it("reject needs reason", async () => {
    signedInAs("project_user");
    mockApi();
    const reject = vi.spyOn(pmoApi, "rejectLinks").mockResolvedValue({ rejected: 1, ignored: 0 });
    page();
    const rows = await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(within(rows[1]).getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: t.bulk.reject }));
    const reason = screen.getByRole("textbox", { name: t.bulk.reason });
    const send = screen.getByRole("button", { name: t.bulk.rejectSend });
    expect(send).toBeDisabled();
    await userEvent.type(reason, "   ");
    expect(send).toBeDisabled();
    expect(reject).not.toHaveBeenCalled();
    await userEvent.clear(reason);
    await userEvent.type(reason, "Rebar is under C-300, not steel.");
    expect(send).toBeEnabled();
    await userEvent.click(send);
    expect(reject).toHaveBeenCalledWith("p1", ["l2"], "Rebar is under C-300, not steel.");
    expect(await screen.findByTestId("bulk-result")).toHaveTextContent("1 link rejected.");
  });

  it("a refused reject says why in words", async () => {
    signedInAs("project_user");
    mockApi();
    vi.spyOn(pmoApi, "rejectLinks").mockRejectedValue(
      new ApiError(422, "Enter why…", "reject_reason_required"),
    );
    page("ar");
    const rows = await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(within(rows[0]).getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: ar.pmo.links.bulk.reject }));
    await userEvent.type(screen.getByRole("textbox", { name: ar.pmo.links.bulk.reason }), "x");
    await userEvent.click(screen.getByRole("button", { name: ar.pmo.links.bulk.rejectSend }));
    expect(await screen.findByRole("alert")).toHaveTextContent(ar.pmo.codes.reject_reason_required);
  });

  it("rejected links can be linked again, and not rejected twice", async () => {
    signedInAs("project_user");
    const list = mockApi({ items: [link({ status: "rejected" })], total: 1 });
    const confirm = vi
      .spyOn(pmoApi, "confirmLinks")
      .mockResolvedValue({ confirmed: 1, ignored: 0 });
    page();
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(screen.getByRole("tab", { name: t.tabs.rejected }));
    const [row] = await screen.findAllByTestId("link-row");
    await userEvent.click(within(row).getByRole("checkbox"));
    const bar = screen.getByTestId("bulk-bar");
    expect(within(bar).queryByRole("button", { name: t.bulk.reject })).toBeNull();
    expect(within(bar).queryByRole("button", { name: t.bulk.confirm })).toBeNull();
    await userEvent.click(within(bar).getByRole("button", { name: t.bulk.relink }));
    expect(confirm).toHaveBeenCalledWith("p1", ["l1"]);
    expect(await screen.findByTestId("bulk-result")).toHaveTextContent("1 link linked again.");
    await waitFor(() => expect(list).toHaveBeenCalledTimes(3));
  });

  it("Link again is said in Arabic", async () => {
    signedInAs("project_user");
    mockApi({ items: [link({ status: "rejected" })], total: 1 });
    vi.spyOn(pmoApi, "confirmLinks").mockResolvedValue({ confirmed: 1, ignored: 0 });
    page("ar");
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(screen.getByRole("tab", { name: ar.pmo.links.tabs.rejected }));
    const [row] = await screen.findAllByTestId("link-row");
    await userEvent.click(within(row).getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: ar.pmo.links.bulk.relink }));
    expect(await screen.findByTestId("bulk-result")).toHaveTextContent("الروابط المعاد ربطها: 1.");
  });

  it.each<[string, string[], Entitlements | undefined]>([
    ["viewer", ["viewer"], undefined],
    [
      "unseated project user (per-module seats)",
      ["project_user"],
      entitlements({ seat_mode: "per_module" }, { pmo: { seated: false, needs_seat: true } }),
    ],
    [
      "project user on a read-only licence",
      ["project_user"],
      entitlements({ read_only: true, status: "read_only" }),
    ],
  ])("viewer sees no confirm (%s)", async (_name, roles, ent) => {
    signedInAs(...roles);
    mockApi();
    page("en", ent);
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: t.bulk.confirm })).toBeNull();
    expect(screen.queryByRole("button", { name: t.propose })).toBeNull();
    expect(screen.queryByTestId("manual-link")).toBeNull();
  });

  it.each<[string, string[], Entitlements | undefined]>([
    ["viewer", ["viewer"], undefined],
    [
      "unseated project user (per-module seats)",
      ["project_user"],
      entitlements({ seat_mode: "per_module" }, { pmo: { seated: false, needs_seat: true } }),
    ],
    [
      "project user on a read-only licence",
      ["project_user"],
      entitlements({ read_only: true, status: "read_only" }),
    ],
  ])("viewer cannot link a rejected pair again (%s)", async (_name, roles, ent) => {
    signedInAs(...roles);
    mockApi({ items: [link({ status: "rejected" })], total: 1 });
    page("en", ent);
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(screen.getByRole("tab", { name: t.tabs.rejected }));
    await screen.findAllByTestId("link-row");
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: t.bulk.relink })).toBeNull();
  });

  it("proposing state", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2027-04-05T09:00:00Z"));
    signedInAs("project_user");
    const list = mockApi({ proposing: false }, { proposing: true });
    const propose = vi.spyOn(pmoApi, "proposeLinks").mockResolvedValue({ proposing: true });
    page();
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    await userEvent.click(screen.getByRole("button", { name: t.propose }));
    expect(propose).toHaveBeenCalledWith("p1");
    const busy = await screen.findByRole("button", { name: t.proposing });
    expect(busy).toBeDisabled();
    expect(busy).toHaveTextContent("Proposing…");

    // while the job runs the screen asks again; when it is done the button comes back
    list.mockResolvedValue(linkPage({ proposing: false }));
    const calls = list.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(calls));
    expect(await screen.findByRole("button", { name: t.propose })).toBeEnabled();
  });

  it("stops asking after the poll limit and says so", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2027-04-05T09:00:00Z"));
    signedInAs("viewer");
    const list = mockApi({ proposing: true });
    page();
    await screen.findAllByTestId("link-row");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("poll-stopped")).toBeNull();
    // the clock jumps past the limit: the next answer is the last one asked for
    vi.setSystemTime(Date.now() + POLL_LIMIT_MS);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    expect(await screen.findByTestId("poll-stopped")).toHaveTextContent(t.pollStopped);
    const asked = list.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    });
    expect(list).toHaveBeenCalledTimes(asked);
  });

  it("a proposal job already running shows Proposing… on load", async () => {
    signedInAs("project_user");
    mockApi({ proposing: true });
    page();
    await screen.findAllByTestId("link-row");
    await rolesSettled();
    expect(screen.getByRole("button", { name: t.proposing })).toBeDisabled();
  });

  it("ai unavailable notice", async () => {
    signedInAs("viewer");
    mockApi({ ai_unavailable: true });
    page();
    expect(await screen.findByTestId("ai-unavailable")).toHaveTextContent(
      "AI suggestions are unavailable right now. Some suggestions may be missing: rule-based " +
        "proposals are shown, with any AI suggestions made before it stopped.",
    );
  });

  it("a run that stopped mid-way does not say only rule-based proposals are shown", () => {
    // AI suggestions from the chunks before the stop are listed too.
    for (const messages of [en, ar]) {
      for (const said of [
        messages.pmo.codes.provider_off,
        messages.pmo.codes.provider_not_passed,
        messages.pmo.links.aiUnavailable,
      ]) {
        expect(said).toMatch(messages === en ? /Some suggestions may be missing/ : /قد تنقص/);
      }
    }
  });

  it.each([
    ["no_ai_key", "en"],
    ["ai_off", "en"],
    ["spend_cap_reached", "en"],
    ["no_ai_key", "ar"],
    ["ai_off", "ar"],
    ["spend_cap_reached", "ar"],
    ["provider_off", "en"],
    ["provider_not_passed", "en"],
    ["provider_off", "ar"],
    ["provider_not_passed", "ar"],
  ] as const)("ai error %s says why (%s)", async (code, locale) => {
    signedInAs("viewer");
    mockApi({ ai_unavailable: true, ai_error: code });
    page(locale);
    const said = (locale === "en" ? en : ar).pmo.codes[code];
    expect(await screen.findByTestId("ai-unavailable")).toHaveTextContent(said);
  });

  it("ai budget reached notice, with the pairs not sent", async () => {
    signedInAs("viewer");
    mockApi({ ai_warning: "ai_budget_reached", ai_pairs_not_sent: 120 });
    page();
    const notice = await screen.findByTestId("ai-warning");
    expect(notice).toHaveTextContent(
      "AI suggestions stopped at the limit for this run. Ask for proposals again to continue.",
    );
    expect(notice).toHaveTextContent("120");
  });

  it("ai budget reached notice in Arabic", async () => {
    signedInAs("viewer");
    mockApi({ ai_warning: "ai_budget_reached", ai_pairs_not_sent: 1 });
    page("ar");
    const notice = await screen.findByTestId("ai-warning");
    expect(notice).toHaveTextContent(ar.pmo.codes.ai_budget_reached);
    expect(notice.textContent).toContain("1");
    expect(screen.queryByTestId("ai-unavailable")).toBeNull();
  });

  describe("manual link", () => {
    function mockPickers() {
      vi.spyOn(pmoApi, "listScheduleUpdates").mockResolvedValue([
        {
          id: "u1",
          number: 1,
          data_date: "2027-01-04T00:00:00",
          finish_date: null,
          finish_change_days: null,
          is_baseline: true,
          activity_count: 2,
          critical_count: 0,
          import_id: "i1",
        },
        {
          id: "u2",
          number: 2,
          data_date: "2027-02-01T00:00:00",
          finish_date: null,
          finish_change_days: null,
          is_baseline: false,
          activity_count: 2,
          critical_count: 0,
          import_id: "i2",
        },
      ]);
      const activities = vi.spyOn(pmoApi, "listActivities").mockResolvedValue({
        items: [
          {
            id: "a9",
            code: "A1030",
            name: "Cure level 3 slab",
            status: "TK_NotStart",
            total_float_days: 4,
            is_critical: false,
            driving_path: null,
            early_start: null,
            early_finish: null,
          },
        ],
        total: 1,
      });
      // the backend searches; this stands in for its "code or name contains q"
      vi.spyOn(pmoApi, "searchCostElements").mockImplementation(async (_p, q) =>
        [
          { cost_element_id: "e1", code: "C-100", name: "Concrete works" },
          { cost_element_id: "e2", code: "C-200", name: "Steel" },
        ].filter((e) => `${e.code} ${e.name}`.toLowerCase().includes(q.toLowerCase())),
      );
      return activities;
    }

    async function pickBoth() {
      const form = await screen.findByTestId("manual-link");
      await userEvent.selectOptions(
        within(form).getByRole("combobox", { name: t.manual.kind }),
        "activity_cost_element",
      );
      await userEvent.type(
        within(form).getByRole("searchbox", { name: t.manual.ends.activity }),
        "slab",
      );
      await userEvent.click(
        await within(form).findByRole("radio", { name: "A1030 — Cure level 3 slab" }),
      );
      await userEvent.type(
        within(form).getByRole("searchbox", { name: t.manual.ends.cost_element }),
        "steel",
      );
      await userEvent.click(await within(form).findByRole("radio", { name: "C-200 — Steel" }));
      expect(within(form).queryByRole("radio", { name: "C-100 — Concrete works" })).toBeNull();
      return form;
    }

    it("takes a kind, then a searchable picker for each side", async () => {
      signedInAs("project_user");
      const list = mockApi();
      const activities = mockPickers();
      const create = vi
        .spyOn(pmoApi, "createLink")
        .mockResolvedValue(link({ id: "l9", basis: "manual", status: "confirmed" }));
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await pickBoth();
      // activities come from the latest update by data date
      expect(activities).toHaveBeenCalledWith("u2", "slab", PICKER_LIMIT);
      await userEvent.click(within(form).getByRole("button", { name: t.manual.create }));
      expect(create).toHaveBeenCalledWith("p1", {
        kind: "activity_cost_element",
        activity_code: "A1030",
        cost_element_id: "e2",
      });
      expect(await within(form).findByRole("status")).toHaveTextContent(t.manual.created);
      await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    });

    it("an existing pair is named with its status", async () => {
      signedInAs("project_user");
      mockApi();
      mockPickers();
      vi.spyOn(pmoApi, "createLink").mockRejectedValue(
        new ApiError(409, "This link already exists.", "link_exists", "l7", "rejected"),
      );
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await pickBoth();
      await userEvent.click(within(form).getByRole("button", { name: t.manual.create }));
      expect(await within(form).findByTestId("link-exists")).toHaveTextContent(
        "These two records are already linked. Status of that link: Rejected.",
      );
    });

    it("the picker searches the backend after a pause, from 2 characters", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      vi.setSystemTime(new Date("2027-04-05T09:00:00Z"));
      signedInAs("project_user");
      mockApi();
      mockPickers();
      const search = vi.mocked(pmoApi.searchCostElements);
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await screen.findByTestId("manual-link");
      await userEvent.selectOptions(
        within(form).getByRole("combobox", { name: t.manual.kind }),
        "unifier_cost_element",
      );
      const box = within(form).getByRole("searchbox", { name: t.manual.ends.cost_element });
      await userEvent.type(box, "s");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(PICKER_DEBOUNCE_MS * 2);
      });
      expect(search).not.toHaveBeenCalled();
      expect(within(form).getAllByText("Type at least 2 characters to search.")).toHaveLength(2);
      await userEvent.type(box, "teel");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(PICKER_DEBOUNCE_MS);
      });
      expect(await within(form).findByRole("radio", { name: "C-200 — Steel" })).toBeInTheDocument();
      // one search, for the whole word: the keys before it were within the pause
      expect(search.mock.calls).toEqual([["p1", "steel", PICKER_LIMIT]]);
    });

    it("the picker says when it shows only the first matches", async () => {
      signedInAs("project_user");
      mockApi();
      mockPickers();
      vi.mocked(pmoApi.searchCostElements).mockResolvedValue(
        Array.from({ length: PICKER_LIMIT }, (_, n) => ({
          cost_element_id: `e${n}`,
          code: `C-${n}`,
          name: "Concrete",
        })),
      );
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await screen.findByTestId("manual-link");
      await userEvent.selectOptions(
        within(form).getByRole("combobox", { name: t.manual.kind }),
        "activity_cost_element",
      );
      await userEvent.type(
        within(form).getByRole("searchbox", { name: t.manual.ends.cost_element }),
        "co",
      );
      expect(await within(form).findByTestId("picker-more")).toHaveTextContent(
        `Showing the first ${PICKER_LIMIT} matches.`,
      );
      expect(within(form).getAllByRole("radio")).toHaveLength(PICKER_LIMIT);
    });

    it("the activity picker says when there is no schedule update", async () => {
      signedInAs("project_user");
      mockApi();
      const activities = mockPickers();
      vi.mocked(pmoApi.listScheduleUpdates).mockResolvedValue([]);
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await screen.findByTestId("manual-link");
      await userEvent.selectOptions(
        within(form).getByRole("combobox", { name: t.manual.kind }),
        "activity_cost_element",
      );
      await userEvent.type(
        within(form).getByRole("searchbox", { name: t.manual.ends.activity }),
        "slab",
      );
      expect(await within(form).findByText(t.manual.noSchedule)).toBeInTheDocument();
      expect(activities).not.toHaveBeenCalled();
    });

    it("a 409 without a status still says the link exists", async () => {
      signedInAs("project_user");
      mockApi();
      mockPickers();
      vi.spyOn(pmoApi, "createLink").mockRejectedValue(
        new ApiError(409, "This link already exists.", "link_exists", "l7"),
      );
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await pickBoth();
      await userEvent.click(within(form).getByRole("button", { name: t.manual.create }));
      expect(await within(form).findByTestId("link-exists")).toHaveTextContent(
        en.pmo.codes.link_exists,
      );
    });

    it("the create button waits for both sides", async () => {
      signedInAs("project_user");
      mockApi();
      mockPickers();
      page();
      await screen.findAllByTestId("link-row");
      await rolesSettled();
      const form = await screen.findByTestId("manual-link");
      expect(within(form).getByRole("button", { name: t.manual.create })).toBeDisabled();
    });
  });

  it("reads the existing link's id and status from a 409 body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              detail: "This link already exists.",
              code: "link_exists",
              existing_link_id: "l7",
              existing_status: "confirmed",
            }),
            { status: 409 },
          ),
      ),
    );
    try {
      const err = await pmoApi
        .createLink("p1", { kind: "mail_unifier", mail_id: "m1", unifier_record_id: "r1" })
        .catch((e) => e);
      expect(err).toBeInstanceOf(ApiError);
      expect((err as ApiError).code).toBe("link_exists");
      expect((err as ApiError).existingId).toBe("l7");
      expect((err as ApiError).existingStatus).toBe("confirmed");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
