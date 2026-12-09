import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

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
};

const DETAIL: SummaryDetail = {
  ...ITEM,
  sections: {
    headline: { en: "The project is at risk.", ar: "المشروع معرض للخطر.", available: true },
    schedule_cost: { en: "SPI is 0.91.", ar: "مؤشر الجدول ٠٫٩١.", available: true },
    contract: { en: "Not available.", ar: "غير متاح.", available: false },
    changes: { en: "Three changes pending.", ar: "ثلاثة تغييرات معلقة.", available: true },
  },
  decisions: [{ figure: "deadlines.d7", en: "Answer the notice.", ar: "الرد على الإشعار." }],
  freshness: [{ source: "schedule", as_of: "2026-11-27" }],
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
    expect(screen.getByText("deadlines.d7")).toBeInTheDocument();
    expect(screen.getByText("schedule")).toBeInTheDocument();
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

  it("print button calls window.print", async () => {
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    vi.spyOn(statusSummaryApi, "list").mockResolvedValue([ITEM]);
    vi.spyOn(statusSummaryApi, "get").mockResolvedValue(DETAIL);
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /At risk/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Print" }));
    expect(print).toHaveBeenCalledTimes(1);
  });

  it("polls while running, disables the button, and stops when finished", async () => {
    const running: SummaryItem = { ...ITEM, status: "running", headline: null, finished_at: null };
    const list = vi
      .spyOn(statusSummaryApi, "list")
      .mockResolvedValueOnce([running])
      .mockResolvedValue([ITEM]);
    renderCard();
    expect(await screen.findByRole("button", { name: "Write status summary" })).toBeDisabled();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2), { timeout: 5000 });
    await screen.findByText("At risk");
    expect(screen.getByRole("button", { name: "Write status summary" })).toBeEnabled();
  }, 10000);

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
    await waitFor(() => expect(request).toHaveBeenCalledWith("p1"));
  });
});
