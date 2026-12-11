import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PmoProjectContext, type PmoProjectState } from "@/components/pmo/usePmoProject";
import { StatusSummary } from "@/components/overview/StatusSummary";
import { statusSummaryApi, type SummaryDetail, type SummaryItem } from "@/lib/status-summary-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

const roles = vi.hoisted(() => ({ value: ["contracts_manager"] as string[] | null }));
vi.mock("@/lib/notices-api", async (orig) => ({
  ...(await orig<typeof import("@/lib/notices-api")>()),
  useRoles: () => roles.value,
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const ITEM: SummaryItem = {
  id: "s1",
  status: "done",
  error_code: null,
  created_at: "2026-12-01T09:00:00Z",
  finished_at: "2026-12-01T09:01:00Z",
  headline: "at_risk",
  needs_review: false,
  arabic_style: "msa",
};

const DETAIL: SummaryDetail = {
  ...ITEM,
  sections: {
    headline: { en: "The project is at risk.", ar: "المشروع معرض للخطر.", available: true },
    schedule_cost: { en: "SPI is 0.91.", ar: "مؤشر الجدول ٠٫٩١.", available: true },
    contract: { en: "Not available.", ar: "غير متاح.", available: false },
    changes: { en: "Three changes pending.", ar: "ثلاثة تغييرات معلقة.", available: true },
  },
  decisions: [
    { figure: "contract.deadlines_due_7", en: "Answer the notice.", ar: "الرد على الإشعار." },
  ],
  freshness: [{ source: "earned_value", as_of: "2026-11-27" }],
  unmatched: [],
  withheld: false,
};

function renderCard(locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <StatusSummary projectId="p1" />
    </NextIntlClientProvider>,
  );
}

const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  roles.value = ["contracts_manager"];
});

describe("StatusSummary", () => {
  it("shows write button only for decide role", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    const { unmount } = renderCard();
    expect(await screen.findByRole("button", { name: "Write status summary" })).toBeEnabled();
    unmount();

    roles.value = ["viewer"];
    renderCard();
    await screen.findByText("At risk");
    expect(screen.queryByRole("button", { name: "Write status summary" })).toBeNull();
  });

  it("opens a summary with English and Arabic side by side", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    const get = vi.spyOn(statusSummaryApi, "get").mockResolvedValue(DETAIL);
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    expect(await screen.findByText("SPI is 0.91.")).toHaveAttribute("dir", "ltr");
    const arabic = screen.getByText("مؤشر الجدول ٠٫٩١.");
    expect(arabic).toHaveAttribute("dir", "rtl");
    expect(arabic).toHaveAttribute("lang", "ar");
    expect(get).toHaveBeenCalledWith("p1", "s1");
    expect(screen.getByText("Answer the notice.")).toBeInTheDocument();
    expect(screen.getByText("Figure: Deadlines due within 7 days")).toBeInTheDocument();
    expect(screen.queryByText(/contract\.deadlines_due_7/)).toBeNull();
    expect(screen.getByText("Earned value")).toBeInTheDocument();
    for (const grid of screen.getAllByText("Answer the notice.").map((p) => p.parentElement)) {
      expect(grid).toHaveAttribute("dir", "ltr");
    }
    expect(screen.getByText("SPI is 0.91.").parentElement).toHaveAttribute("dir", "ltr");
  });

  it("shows an unknown freshness source as its code and keeps duplicates apart", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({
      ...DETAIL,
      freshness: [
        { source: "cost_budget", as_of: "2026-11-27" },
        { source: "mystery", as_of: null },
        { source: "mystery", as_of: null },
      ],
      decisions: [
        { figure: "a.b", en: "One.", ar: "واحد." },
        { figure: "a.b", en: "Two.", ar: "اثنان." },
      ],
    });
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    expect(await screen.findByText("Cost budget")).toBeInTheDocument();
    expect(screen.getAllByText("mystery")).toHaveLength(2);
    // a figure key with no label shows no figure line, never the raw key
    expect(screen.queryByText(/^Figure:/)).toBeNull();
    expect(screen.queryByText(/a\.b/)).toBeNull();
    expect(errors).not.toHaveBeenCalled();
  });

  it("prints the project name and title as a print-only heading, without a second date", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue(DETAIL);
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        <PmoProjectContext.Provider
          value={{ project: { name: "Tower A" } } as unknown as PmoProjectState}
        >
          <StatusSummary projectId="p1" />
        </PmoProjectContext.Provider>
      </NextIntlClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    const heading = await screen.findByTestId("status-summary-print-heading");
    expect(within(heading).getByText("Tower A")).toBeInTheDocument();
    expect(heading).toHaveClass("hidden", "print:block");
    expect(within(heading).getByRole("heading", { name: "Status summary" })).toBeInTheDocument();
    expect(within(heading).queryByText(/2026/)).toBeNull(); // the date shows once, beside the label
  });

  it("labels a status reason figure in Arabic", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({
      ...DETAIL,
      decisions: [{ figure: "status.because.0", en: "Act on it.", ar: "تصرّف." }],
    });
    renderCard("ar");
    fireEvent.click(await screen.findByRole("button", { name: /في خطر/ }));
    expect(await screen.findByText("المؤشر: سبب الحالة")).toBeInTheDocument();
    expect(screen.queryByText(/status\.because/)).toBeNull();
  });

  it("clears an error when another summary is opened", async () => {
    const other = { ...ITEM, id: "s2" };
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM, other]);
    vi.spyOn(statusSummaryApi, "get")
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValue({ ...DETAIL, id: "s2" });
    renderCard();
    const rows = await screen.findAllByRole("button", { name: /At risk/ });
    fireEvent.click(rows[0]);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    fireEvent.click(rows[1]);
    await screen.findByText("SPI is 0.91.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("marks needs review and lists unmatched numbers", async () => {
    const item = { ...ITEM, needs_review: true };
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([item]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({
      ...DETAIL,
      needs_review: true,
      unmatched: ["0.93", "92%"],
    });
    renderCard();
    expect((await screen.findAllByText("Needs review")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /At risk/ }));
    const notice = await screen.findByRole("note", { name: "Needs review" });
    expect(within(notice).getByText("Unmatched figures")).toBeInTheDocument();
    expect(within(notice).getByText("0.93")).toBeInTheDocument();
    expect(within(notice).getByText("92%")).toBeInTheDocument();
  });

  it("viewer sees withheld notice and no section text", async () => {
    roles.value = ["viewer"];
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({
      ...DETAIL,
      sections: null,
      decisions: [],
      withheld: true,
    });
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    expect(await screen.findByText(en.statusSummary.withheld)).toBeInTheDocument();
    expect(screen.queryByText("SPI is 0.91.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Print" })).not.toBeNull();
  });

  it("does not list unmatched figures to a withheld viewer", async () => {
    roles.value = ["viewer"];
    const item = { ...ITEM, needs_review: true };
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([item]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({
      ...DETAIL,
      needs_review: true,
      sections: null,
      decisions: [],
      unmatched: [],
      withheld: true,
    });
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    await screen.findByText(en.statusSummary.withheld);
    expect(screen.queryByText("Unmatched figures")).toBeNull();
    expect(screen.queryByRole("note", { name: "Needs review" })).toBeNull();
    expect(screen.getAllByText("Needs review").length).toBeGreaterThan(0); // the pill stays
  });

  it("print button calls window.print", async () => {
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue(DETAIL);
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Print" }));
    expect(print).toHaveBeenCalledTimes(1);
  });

  it("polls while running, disables the button, and stops after it finished and on unmount", async () => {
    vi.useFakeTimers();
    const running: SummaryItem = { ...ITEM, status: "running", headline: null, finished_at: null };
    const list = vi
      .spyOn(statusSummaryApi, "list")
      .mockResolvedValueOnce([running])
      .mockResolvedValueOnce([running])
      .mockResolvedValue([ITEM]);
    const { unmount } = renderCard();
    await tick(0);
    expect(screen.getByRole("button", { name: "Write status summary" })).toBeDisabled();
    expect(list).toHaveBeenCalledTimes(1);
    await tick(3000);
    expect(list).toHaveBeenCalledTimes(2);
    await tick(3000);
    expect(list).toHaveBeenCalledTimes(3);
    expect(screen.getByRole("button", { name: "Write status summary" })).toBeEnabled();
    await tick(9000);
    expect(list).toHaveBeenCalledTimes(3); // finished: no more polling

    unmount();
    list.mockClear();
    list.mockResolvedValue([{ ...ITEM, status: "running", headline: null }]);
    const second = renderCard();
    await tick(0);
    await tick(3000);
    expect(list).toHaveBeenCalledTimes(2); // polling while running
    second.unmount();
    await tick(9000);
    expect(list).toHaveBeenCalledTimes(2); // unmounted: no more polling
  });

  it("says a failed summary could not be written, with its code", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([
      { ...ITEM, status: "failed", error_code: "bad_answer", headline: null },
    ]);
    renderCard();
    expect(await screen.findByText(/could not be written/)).toBeInTheDocument();
    expect(screen.getByText(/bad_answer/)).toBeInTheDocument();
  });

  it("queues a summary on click", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([]);
    const request = vi
      .spyOn(statusSummaryApi, "request")
      .mockResolvedValue({ ...ITEM, status: "queued", headline: null });
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Write status summary" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("p1", "msa"));
  });

  it("queues a summary in the Arabic style picked", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([]);
    const request = vi
      .spyOn(statusSummaryApi, "request")
      .mockResolvedValue({ ...ITEM, status: "queued", headline: null, arabic_style: "saudi" });
    renderCard();
    const style = await screen.findByLabelText("Arabic style");
    expect(
      within(style)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Formal Arabic", "Saudi Arabic", "Egyptian Arabic"]);
    fireEvent.change(style, { target: { value: "saudi" } });
    fireEvent.click(screen.getByRole("button", { name: "Write status summary" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("p1", "saudi"));
  });

  it("hides the Arabic style picker from readers", async () => {
    roles.value = ["viewer"];
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([]);
    renderCard();
    expect(await screen.findByText(en.statusSummary.none)).toBeInTheDocument();
    expect(screen.queryByLabelText("Arabic style")).toBeNull();
  });

  it("shows an Egyptian summary's style and marks its Arabic as ar-EG", async () => {
    const item: SummaryItem = { ...ITEM, arabic_style: "egyptian" };
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([item]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue({ ...DETAIL, arabic_style: "egyptian" });
    renderCard();
    const row = await screen.findByRole("button", { name: /At risk/ });
    expect(within(row).getByText("Egyptian Arabic")).toBeInTheDocument();
    fireEvent.click(row);
    const arabic = await screen.findByText("المشروع معرض للخطر.");
    expect(arabic).toHaveAttribute("lang", "ar-EG");
    expect(screen.getByText(/العربية · Egyptian Arabic/)).toBeInTheDocument();
  });

  it("shows no style note on a formal summary row", async () => {
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    renderCard();
    const row = await screen.findByRole("button", { name: /At risk/ });
    expect(within(row).queryByText("Formal Arabic")).toBeNull();
  });
});
