import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PlatformCompaniesPage from "@/app/[locale]/(portal)/platform/companies/page";
import { platformApi, type CompanyRow } from "@/lib/platform-api";
import { companyStatus, filterCompanies, summariseCompanies } from "@/lib/summaries/companies";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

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

const TODAY = "2026-11-28";
const OWNER = entitlements({ status: "none", is_platform_owner: true, is_admin: false });
const S = en.summary.companies;
const C = en.platform.companies;

const row = (name: string, ends: string | null, users: number | null): CompanyRow => ({
  name,
  tenant_id: `t-${name.toLowerCase().replace(/\s+/g, "-")}`,
  users,
  projects: 1,
  licence_ends_on: ends,
  label: "",
});

// yesterday, today, today+30, today+31, none
const ROWS: CompanyRow[] = [
  row("Ended Co", "2026-11-27", 2),
  row("Today Co", "2026-11-28", 3),
  row("Thirty Co", "2026-12-28", null),
  row("Later Co", "2026-12-29", 4),
  row("Open Co", null, 1),
];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-28T10:00:00") });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function renderAt(rows: CompanyRow[], query = "", locale: "en" | "ar" = "en") {
  vi.spyOn(platformApi, "listCompanies").mockResolvedValue(rows);
  window.history.replaceState(null, "", `/platform/companies${query}`);
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<PlatformCompaniesPage />, OWNER)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
}

const names = () =>
  within(screen.getByRole("table", { name: C.tableCaption }))
    .getAllByRole("row")
    .slice(1)
    .map((r) => r.querySelector("td")?.textContent ?? "");

describe("company summaries", () => {
  it("classes the end date against today", () => {
    expect(ROWS.map((r) => companyStatus(r, TODAY))).toEqual([
      "ended",
      "ending",
      "ending",
      "active",
      null,
    ]);
  });

  it("sums users, skipping the unknown ones", () => {
    expect(summariseCompanies(ROWS, TODAY)).toEqual({ total: 5, ending: 2, ended: 1, users: 10 });
    expect(summariseCompanies([], TODAY)).toEqual({ total: 0, ending: 0, ended: 0, users: 0 });
  });

  it("filters by status and name, and a card can skip its own filter", () => {
    expect(filterCompanies(ROWS, { status: "ending" }, TODAY).map((r) => r.name)).toEqual([
      "Today Co",
      "Thirty Co",
    ]);
    expect(filterCompanies(ROWS, { q: "LATER" }, TODAY).map((r) => r.name)).toEqual(["Later Co"]);
    expect(filterCompanies(ROWS, { status: "ended" }, TODAY, "status")).toHaveLength(5);
  });
});

describe("companies screen", () => {
  it("shows the four cards", async () => {
    renderAt(ROWS);
    const cards = await screen.findByRole("region", { name: C.summaryLabel });
    const card = (label: string) => within(cards).getByText(label).parentElement!;
    expect(card(S.total)).toHaveTextContent("5");
    expect(card(S.ending)).toHaveTextContent("2");
    expect(card(S.ended)).toHaveTextContent("1");
    expect(card(S.users)).toHaveTextContent("10");
    // total and users are display-only
    expect(within(cards).queryByRole("button", { name: new RegExp(S.total) })).toBeNull();
    expect(within(cards).queryByRole("button", { name: new RegExp(S.users) })).toBeNull();
  });

  it("clicking Ending shows as many rows as the card says", async () => {
    const user = userEvent.setup();
    renderAt(ROWS);
    const cards = await screen.findByRole("region", { name: C.summaryLabel });
    const ending = within(cards).getByRole("button", { name: new RegExp(S.ending) });
    await user.click(ending);
    expect(ending).toHaveAttribute("aria-pressed", "true");
    expect(names()).toHaveLength(2);
    expect(ending).toHaveTextContent("2");
    expect(window.location.search).toBe("?status=ending");
  });

  it("opens fresh on ?status=ended with the same rows and the card pressed", async () => {
    renderAt(ROWS, "?status=ended");
    const cards = await screen.findByRole("region", { name: C.summaryLabel });
    expect(within(cards).getByRole("button", { name: new RegExp(S.ended) })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(names()).toEqual(["Ended Co"]);
  });

  it("ignores a bad status and searches by name", async () => {
    renderAt(ROWS, "?status=bogus&q=open");
    await screen.findByRole("region", { name: C.summaryLabel });
    expect(names()).toEqual(["Open Co"]);
  });

  it("with no companies the cards show 0, in Arabic with Latin digits", async () => {
    renderAt([], "", "ar");
    const cards = await screen.findByRole("region", {
      name: ar.platform.companies.summaryLabel,
    });
    expect(within(cards).getAllByText("0")).toHaveLength(4);
    expect(cards.textContent).not.toMatch(/[٠-٩]/);
  });
});
