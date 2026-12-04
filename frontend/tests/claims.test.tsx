import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { Suspense } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ContractPage from "@/app/[locale]/(portal)/projects/[id]/contract/page";
import { Launchpad } from "@/components/home/Launchpad";
import { ClaimsList } from "@/components/notices/ClaimsList";
import { ClaimReview } from "@/components/notices/ClaimReview";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { getAccessToken } from "@/lib/auth";
import { formatDual } from "@/lib/hijri";
import {
  noticesApi,
  type ClaimReview as ClaimReviewData,
  type ClaimSummary,
  type DeadlineView,
  type UpdateFigure,
} from "@/lib/notices-api";
import type { ContractRole, PmoProjectView } from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/contract",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

/** A thenable React reads synchronously, so the page does not suspend. */
const thenable = <T,>(value: T) =>
  Object.assign(Promise.resolve(value), { status: "fulfilled", value });

/** An unsigned JWT carrying Keycloak realm roles; the UI only reads the payload. */
function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}
const signedInAs = (...roles: string[]) =>
  vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles(...roles));

function wrap(ui: React.ReactElement, query = "", locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<Suspense fallback={null}>{ui}</Suspense>, entitlements())}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const inProject = (role: ContractRole, ui: React.ReactElement, hasClaims = false) => (
  <PmoProjectContext.Provider
    value={{
      project: {
        id: "p1",
        name: "Al-Rimal Residences",
        code: "AR",
        contract_role: role,
        created_at: "2026-01-01T00:00:00Z",
        has_claims: hasClaims,
      },
      setProject: () => {},
      error: null,
    }}
  >
    {ui}
  </PmoProjectContext.Provider>
);

const claim = (over: Partial<ClaimSummary> = {}): ClaimSummary => ({
  id: "cl1",
  title: "Extension of time for late handover",
  status: "open",
  claimed_days: 14,
  received_on: "2027-03-20",
  aware_on: "2027-03-01",
  limit_date: "2027-03-15",
  late_by_days: 5,
  next_due: "2027-04-10",
  next_due_days: 20,
  ...over,
});

const figure = (over: Partial<UpdateFigure> = {}): UpdateFigure => ({
  update_number: 2,
  data_date: "2027-02-28T00:00:00",
  found: true,
  total_float_days: 5,
  is_critical: false,
  driving_path: false,
  finished: false,
  ...over,
});

const clock = (over: Partial<DeadlineView> = {}): DeadlineView => ({
  id: "k1",
  contract_id: "c1",
  duty_id: "d1",
  clause_ref: "20.2.4",
  title: "Respond to the Contractor's notice",
  kind: "reply_to_received",
  event_id: null,
  parent_clock_id: "k0",
  status: "running",
  start_date: "2027-03-20",
  start_reason: "Their notice received",
  due_date: "2027-04-10",
  owner_user_id: "kc-ali",
  days_left: 20,
  urgency: "later",
  due_dual_en: formatDual("2027-04-10", "en"),
  due_dual_ar: formatDual("2027-04-10", "ar"),
  explanation_en: "notice 20 Mar 2027 + 21 calendar days",
  explanation_ar: "الإشعار 20 مارس 2027م + 21 يومًا تقويميًا",
  falls_on_non_working_day: false,
  ...over,
});

const review = (over: Partial<ClaimReviewData> = {}): ClaimReviewData => ({
  ...claim(),
  contract_id: "c1",
  received_clock_id: "k0",
  activity_codes: ["A1010", "A2020"],
  clocks: [clock()],
  citations: [],
  draft_clock_id: "k1",
  evidence: [
    {
      code: "A1010",
      name: "Foundations",
      before: figure({ total_float_days: 5 }),
      latest: figure({ update_number: 4, total_float_days: -2.5, is_critical: true }),
    },
  ],
  ...over,
});

beforeEach(() => {
  vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
  signedInAs("project_user");
});
afterEach(() => vi.restoreAllMocks());

describe("Claims tab", () => {
  it("the claims tab lists claims with days late, and the late card filters to them", async () => {
    const list = vi
      .spyOn(noticesApi, "listClaims")
      .mockResolvedValue([
        claim(),
        claim({ id: "cl2", title: "Payment delay", late_by_days: -2, next_due_days: 3 }),
        claim({ id: "cl3", title: "Unknown awareness", late_by_days: null, status: "closed" }),
      ]);
    wrap(inProject("employer", <ContractPage params={thenable({ id: "p1" })} />), "tab=claims");
    const table = await screen.findByRole("table");
    expect(list).toHaveBeenCalledWith("p1");
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).getByText("5 days late")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "Payment delay" })).toHaveAttribute(
      "href",
      "/projects/p1/claims/cl2",
    );
    await userEvent.click(screen.getByRole("button", { name: /Notified late/ }));
    const filtered = screen.getByRole("table");
    expect(within(filtered).getAllByRole("row")).toHaveLength(2);
    expect(
      within(filtered).getByRole("link", { name: "Extension of time for late handover" }),
    ).toBeInTheDocument();
    expect(within(filtered).queryByText("Payment delay")).toBeNull();
  });

  it("a contractor project has no claims tab", async () => {
    const list = vi.spyOn(noticesApi, "listClaims").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listProjects").mockResolvedValue([]);
    vi.spyOn(noticesApi, "listContracts").mockResolvedValue([]);
    wrap(inProject("contractor", <ContractPage params={thenable({ id: "p1" })} />), "tab=claims");
    await screen.findByRole("navigation", { name: en.contract.tabs.label });
    expect(screen.queryByRole("link", { name: en.contract.tabs.claims })).toBeNull();
    expect(list).not.toHaveBeenCalled();
  });

  it("a project switched to contractor keeps its claims tab while it has claims", async () => {
    vi.spyOn(noticesApi, "listClaims").mockResolvedValue([claim()]);
    wrap(
      inProject("contractor", <ContractPage params={thenable({ id: "p1" })} />, true),
      "tab=claims",
    );
    expect(await screen.findByRole("link", { name: en.contract.tabs.claims })).toBeInTheDocument();
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("an employer project shows the claims tab", async () => {
    vi.spyOn(noticesApi, "listClaims").mockResolvedValue([]);
    wrap(
      inProject("employer_agent", <ContractPage params={thenable({ id: "p1" })} />),
      "tab=claims",
    );
    expect(await screen.findByRole("link", { name: en.contract.tabs.claims })).toBeInTheDocument();
    expect(await screen.findByText(en.claims.empty)).toBeInTheDocument();
  });
});

describe("Claim review on a supervision project", () => {
  it("the Engineer's evidence line replaces the one that sends the decision to the Engineer, in both languages", async () => {
    for (const locale of ["en", "ar"] as const) {
      for (const role of ["employer_agent", "employer"] as const) {
        vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
        const { unmount } = wrap(
          inProject(role, <ClaimReview projectId="p1" claimId="cl1" />),
          "",
          locale,
        );
        const words = (locale === "ar" ? ar : en).claims.review;
        const line = await screen.findByTestId("claim-evidence-line");
        expect(line).toHaveTextContent(
          role === "employer_agent" ? words.evidenceLineEngineer : words.evidenceLine,
        );
        expect(line.textContent).not.toMatch(VERDICTS);
        unmount();
        vi.restoreAllMocks();
        vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
      }
    }
    expect(en.claims.review.evidenceLineEngineer).toBe(
      "Dates and float are evidence. As the Engineer, you make the determination under the contract.",
    );
  });
});

describe("Claim review", () => {
  it('the review shows the timing, the evidence per update and the evidence line, never "time-barred"', async () => {
    for (const locale of ["en", "ar"] as const) {
      vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
      const { unmount } = wrap(<ClaimReview projectId="p1" claimId="cl1" />, "", locale);
      const words = locale === "ar" ? ar.claims : en.claims;
      expect(await screen.findByText(words.review.evidenceLine)).toBeInTheDocument();
      expect(screen.getByText(formatDual("2027-03-20", locale))).toBeInTheDocument();
      const rows = screen.getAllByTestId("claim-activity");
      expect(rows).toHaveLength(1);
      // before: float 5 (update 2); latest: float -2.5 (update 4)
      expect(within(rows[0]).getByText(/(?<![\d.-])5(?![\d.])/)).toBeInTheDocument();
      expect(within(rows[0]).getByText(/-2\.5/)).toBeInTheDocument();
      expect(screen.queryByText(/time-barred/i)).toBeNull();
      expect(screen.queryByText(/rejected|\bvalid\b/i)).toBeNull();
      // the five panels, in order
      const panels = screen.getAllByRole("region").map((r) => r.getAttribute("aria-labelledby"));
      expect(panels).toEqual([
        "claim-timing",
        "claim-clocks",
        "claim-evidence",
        "claim-basis",
        "claim-response",
      ]);
      expect(screen.getByRole("link", { name: words.review.openDraft })).toHaveAttribute(
        "href",
        "/notices/k1?tab=draft",
      );
      unmount();
      vi.restoreAllMocks();
      vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    }
  });

  it("a missing activity and no schedule are stated", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(
      review({
        draft_clock_id: null,
        evidence: [
          {
            code: "A1010",
            name: null,
            before: figure({ found: false, total_float_days: null }),
            latest: figure({ found: false, update_number: 4, total_float_days: null }),
          },
          { code: "A2020", name: null, before: null, latest: null },
        ],
      }),
    );
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    expect(await screen.findByText("This activity is not in update 2.")).toBeInTheDocument();
    expect(screen.getByText("This activity is not in update 4.")).toBeInTheDocument();
    expect(screen.getAllByText(en.claims.evidence.noSchedule)).toHaveLength(2);
    expect(screen.getByText(en.claims.review.noResponseClock)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: en.claims.review.openDraft })).toBeNull();
  });

  it("an unknown awareness date shows not stated and no days-late figure", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(
      review({
        aware_on: null,
        limit_date: null,
        late_by_days: null,
        evidence: [{ code: "A1010", name: null, before: null, latest: figure() }],
      }),
    );
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    await screen.findByText(en.claims.review.evidenceLine);
    expect(screen.getAllByText(en.claims.notStated).length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByText(/days late/)).toBeNull();
    expect(screen.getByText(en.claims.evidence.noAwareDate)).toBeInTheDocument();
  });

  it("only a contracts manager sees the status control", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
    const patch = vi
      .spyOn(noticesApi, "updateClaim")
      .mockResolvedValue(review({ status: "under_review" }));

    signedInAs("project_user");
    const first = wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    await screen.findByText(en.claims.review.evidenceLine);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByLabelText(en.claims.edit.status)).toBeNull();
    first.unmount();

    signedInAs("contracts_manager");
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    const select = await screen.findByLabelText(en.claims.edit.status);
    await userEvent.selectOptions(select, "under_review");
    await userEvent.click(screen.getByRole("button", { name: en.claims.edit.save }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("cl1", { status: "under_review" }));
  });

  it("a contracts manager corrects the activity codes, and the evidence is read again", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
    const patch = vi.spyOn(noticesApi, "updateClaim").mockResolvedValue(
      review({
        activity_codes: ["A1010", "B3030", "C4040"],
        evidence: [
          { code: "A1010", name: "Foundations", before: figure(), latest: figure() },
          { code: "B3030", name: "Roof slab", before: figure(), latest: figure() },
          { code: "C4040", name: null, before: null, latest: null },
        ],
      }),
    );
    signedInAs("contracts_manager");
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    const field = await screen.findByLabelText(en.claims.edit.codes);
    expect(field).toHaveValue("A1010, A2020");
    expect(screen.getByRole("button", { name: en.claims.edit.save })).toBeDisabled();

    await userEvent.clear(field);
    await userEvent.type(field, " A1010,B3030  C4040, ,");
    await userEvent.click(screen.getByRole("button", { name: en.claims.edit.save }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith("cl1", { activity_codes: ["A1010", "B3030", "C4040"] }),
    );
    expect(await screen.findByText("Roof slab")).toBeInTheDocument();
    expect(screen.getAllByTestId("claim-activity")).toHaveLength(3);
  });

  it("unchanged codes are not sent with another change", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
    const patch = vi
      .spyOn(noticesApi, "updateClaim")
      .mockResolvedValue(review({ claimed_days: 20 }));
    signedInAs("admin");
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    const days = await screen.findByLabelText(en.claims.edit.days);
    await userEvent.clear(days);
    await userEvent.type(days, "20");
    await userEvent.click(screen.getByRole("button", { name: en.claims.edit.save }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("cl1", { claimed_days: 20 }));
  });

  it("a response due on a proposed clock asks for it to be confirmed first", async () => {
    for (const locale of ["en", "ar"] as const) {
      vi.spyOn(noticesApi, "getClaim").mockResolvedValue(
        review({ draft_clock_id: null, next_due: "2027-04-10", next_due_days: 20 }),
      );
      const { unmount } = wrap(<ClaimReview projectId="p1" claimId="cl1" />, "", locale);
      const words = locale === "ar" ? ar.claims : en.claims;
      expect(await screen.findByText(words.review.confirmFirst)).toBeInTheDocument();
      expect(screen.getByText(words.review.noResponseClock)).toBeInTheDocument();
      unmount();
    }
  });

  it("no hint to confirm when nothing is due or the draft can be opened", async () => {
    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(
      review({ draft_clock_id: null, next_due: null, next_due_days: null }),
    );
    const first = wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    await screen.findByText(en.claims.review.noResponseClock);
    expect(screen.queryByTestId("claim-confirm-first")).toBeNull();
    first.unmount();

    vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review());
    wrap(<ClaimReview projectId="p1" claimId="cl1" />);
    await screen.findByRole("link", { name: en.claims.review.openDraft });
    expect(screen.queryByTestId("claim-confirm-first")).toBeNull();
  });
});

const VERDICTS = /time-barred|rejected|\bvalid\b|ساقط|سقوط الحق|مرفوض|مرفوضة|صحيحة|باطلة/i;

describe("Arabic day counts and wording", () => {
  const cases: [number, string][] = [
    [-2, "قبل نهاية المهلة بيومين"],
    [0, "في آخر يوم من المهلة"],
    [9, "تأخر 9 أيام"],
  ];

  it("the list says days before the limit with the absolute number", async () => {
    for (const [late, text] of cases) {
      vi.spyOn(noticesApi, "listClaims").mockResolvedValue([claim({ late_by_days: late })]);
      const { unmount } = wrap(<ClaimsList projectId="p1" />, "", "ar");
      const table = await screen.findByRole("table");
      const cell = within(table).getAllByRole("row")[1].querySelectorAll("td")[2];
      expect(cell.textContent?.trim()).toBe(text);
      expect(screen.queryByText(VERDICTS)).toBeNull();
      unmount();
      vi.restoreAllMocks();
    }
  });

  it("the review says days before the limit with the absolute number", async () => {
    vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    for (const [late, text] of cases) {
      vi.spyOn(noticesApi, "getClaim").mockResolvedValue(review({ late_by_days: late }));
      const { unmount } = wrap(<ClaimReview projectId="p1" claimId="cl1" />, "", "ar");
      const fact = (await screen.findByText(ar.claims.review.late)).parentElement as HTMLElement;
      expect(fact.querySelector("dd")?.textContent?.trim()).toBe(text);
      expect(screen.queryByText(VERDICTS)).toBeNull();
      unmount();
      vi.restoreAllMocks();
      vi.spyOn(noticesApi, "listDirectoryUsers").mockResolvedValue([]);
    }
  });

  it("the due card counts only open and under review claims", async () => {
    vi.spyOn(noticesApi, "listClaims").mockResolvedValue([
      claim({ next_due_days: 3 }),
      claim({ id: "b", status: "under_review", next_due_days: 5 }),
      claim({ id: "c", status: "closed", next_due_days: 2 }),
      claim({ id: "d", status: "responded", next_due_days: 2 }),
    ]);
    wrap(<ClaimsList projectId="p1" />);
    const card = await screen.findByRole("button", { name: /Responses due in 7 days/ });
    expect(card).toHaveTextContent("2");
    await userEvent.click(card);
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(3);
  });
});

describe("Launchpad claims function", () => {
  const project = (id: string, role: ContractRole, hasClaims = false): PmoProjectView => ({
    id,
    name: `Project ${id}`,
    code: id,
    contract_role: role,
    created_at: "2026-01-01T00:00:00Z",
    has_claims: hasClaims,
  });
  const links = () =>
    screen.queryAllByRole("link").filter((a) => a.getAttribute("href")?.includes("tab=claims"));

  it("is hidden on a contractor project and shown on an employer project", async () => {
    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p1"]));
    const { unmount } = wrap(
      <Launchpad ent={entitlements()} projects={[project("p1", "contractor")]} />,
    );
    await userEvent.click(await screen.findByTestId("module-contract"));
    await screen.findByRole("link", { name: en.home.functions.contract.letters });
    expect(links()).toHaveLength(0);
    unmount();

    wrap(<Launchpad ent={entitlements()} projects={[project("p1", "employer")]} />);
    await userEvent.click(await screen.findByTestId("module-contract"));
    await screen.findByRole("link", { name: en.home.functions.contract.letters });
    expect(links()).toHaveLength(1);
  });

  it("stays on a contractor project that already has claims", async () => {
    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p1"]));
    wrap(<Launchpad ent={entitlements()} projects={[project("p1", "contractor", true)]} />);
    await userEvent.click(await screen.findByTestId("module-contract"));
    await screen.findByRole("link", { name: en.home.functions.contract.letters });
    expect(links()).toHaveLength(1);
  });

  it("is shown on an employer agent (supervision) project", async () => {
    window.localStorage.setItem("manara.recentProjects", JSON.stringify(["p1"]));
    wrap(<Launchpad ent={entitlements()} projects={[project("p1", "employer_agent")]} />);
    await userEvent.click(await screen.findByTestId("module-contract"));
    await screen.findByRole("link", { name: en.home.functions.contract.letters });
    expect(links()).toHaveLength(1);
  });
});

describe("claims words", () => {
  it("the claims words exist in both languages", () => {
    const keys = (value: unknown, prefix = ""): string[] =>
      value !== null && typeof value === "object"
        ? Object.entries(value).flatMap(([k, v]) => keys(v, `${prefix}${k}.`))
        : [prefix];
    expect(keys(ar.claims).sort()).toEqual(keys(en.claims).sort());
    expect(keys(en.claims).length).toBeGreaterThan(50);
    for (const k of Object.keys(en.charts.titles).filter((k) => k.startsWith("claims"))) {
      expect(ar.charts.titles).toHaveProperty(k);
    }
    expect(ar.contract.tabs.claims).toBeTruthy();
  });
});
