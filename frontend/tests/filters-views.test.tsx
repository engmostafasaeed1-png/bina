import { fireEvent, render, screen, within } from "@testing-library/react";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { filterLetters } from "@/components/notices/ProjectLetters";
import { TileChooser } from "@/components/overview/TileChooser";
import { filterActivities } from "@/components/pmo/CriticalPath";
import { DataTable, nextSort, parseSort, sortRows, type Column } from "@/components/ui/DataTable";
import { SavedViews } from "@/components/ui/SavedViews";
import type { LetterSummary } from "@/lib/notices-api";
import type { ActivityView } from "@/lib/pmo-api";
import { applyView, deleteView, loadViews, pickQuery, saveView } from "@/lib/saved-views";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

beforeEach(() => window.localStorage.removeItem("manara.views.test"));
afterEach(() => window.history.replaceState(null, "", "/"));

function inEnglish(ui: React.ReactNode, query = "") {
  return render(
    <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
      <NextIntlClientProvider locale="en" messages={en}>
        {ui}
      </NextIntlClientProvider>
    </SearchParamsContext.Provider>,
  );
}

describe("sorting rows", () => {
  const rows = [
    { name: "item 10", n: 3 },
    { name: "Item 2", n: null },
    { name: "item 1", n: 1 },
    { name: "", n: 2 },
  ];

  it("orders words as a reader expects, with empty values last both ways", () => {
    const up = sortRows(rows, (r) => r.name, false, "en").map((r) => r.name);
    const down = sortRows(rows, (r) => r.name, true, "en").map((r) => r.name);
    expect(up).toEqual(["item 1", "Item 2", "item 10", ""]);
    expect(down).toEqual(["item 10", "Item 2", "item 1", ""]);
  });

  it("orders numbers as numbers and keeps equal rows in their order", () => {
    const byN = sortRows(rows, (r) => r.n, false, "en").map((r) => r.n);
    expect(byN).toEqual([1, 2, 3, null]);
    const ties = [
      { k: "a", v: 1 },
      { k: "b", v: 1 },
      { k: "c", v: 0 },
    ];
    expect(sortRows(ties, (r) => r.v, false, "en").map((r) => r.k)).toEqual(["c", "a", "b"]);
  });

  it("reads the address's sort only for a sortable column, and cycles up, down, off", () => {
    expect(parseSort("-name", ["name"])).toEqual({ key: "name", desc: true });
    expect(parseSort("secret", ["name"])).toBeNull();
    expect(parseSort(undefined, ["name"])).toBeNull();
    expect(nextSort(null, "name")).toEqual({ key: "name", desc: false });
    expect(nextSort({ key: "name", desc: false }, "name")).toEqual({ key: "name", desc: true });
    expect(nextSort({ key: "name", desc: true }, "name")).toBeNull();
    expect(nextSort({ key: "code", desc: true }, "name")).toEqual({ key: "name", desc: false });
  });
});

describe("a sortable table", () => {
  type Row = { id: string; name: string; size: number };
  const columns: Column<Row>[] = [
    { key: "name", header: "Name", cell: (r) => r.name, sortValue: (r) => r.name },
    { key: "size", header: "Size", cell: (r) => r.size, sortValue: (r) => r.size },
    { key: "note", header: "Note", cell: () => "-" },
  ];
  const rows: Row[] = [
    { id: "1", name: "Beta", size: 2 },
    { id: "2", name: "Alpha", size: 3 },
    { id: "3", name: "Gamma", size: 1 },
  ];
  const names = () =>
    screen.getAllByTestId("row").map((tr) => within(tr).getAllByRole("cell")[0].textContent);

  it("sorts by a clicked header, keeps it in the address, and says so to screen readers", () => {
    window.history.replaceState(null, "", "/list?page=x");
    inEnglish(
      <DataTable
        caption="Things"
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        rowTestId="row"
      />,
    );
    expect(names()).toEqual(["Beta", "Alpha", "Gamma"]);
    const header = screen.getByRole("columnheader", { name: /name/i });
    expect(header).toHaveAttribute("aria-sort", "none");
    // A column without a sort value has no button and no aria-sort.
    expect(screen.getByRole("columnheader", { name: "Note" })).not.toHaveAttribute("aria-sort");

    fireEvent.click(within(header).getByRole("button"));
    expect(names()).toEqual(["Alpha", "Beta", "Gamma"]);
    expect(header).toHaveAttribute("aria-sort", "ascending");
    expect(window.location.search).toBe("?page=x&sort=name");

    fireEvent.click(within(header).getByRole("button"));
    expect(names()).toEqual(["Gamma", "Beta", "Alpha"]);
    expect(window.location.search).toBe("?page=x&sort=-name");

    fireEvent.click(within(header).getByRole("button"));
    expect(names()).toEqual(["Beta", "Alpha", "Gamma"]);
    expect(window.location.search).toBe("?page=x");
  });

  it("opens sorted as the address says, under its own key", () => {
    inEnglish(
      <DataTable
        caption="Things"
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        rowTestId="row"
        sortParam="thingSort"
      />,
      "thingSort=-size&sort=name",
    );
    expect(names()).toEqual(["Alpha", "Beta", "Gamma"]);
  });
});

describe("saved views", () => {
  it("keeps only the view's keys, and brings them back without touching the rest", () => {
    expect(pickQuery("?q=pump&status=open&record=7", ["status", "q"])).toBe("status=open&q=pump");
    expect(applyView("?record=7&status=closed&offset=50", ["status", "q"], "status=open&q=x")).toBe(
      "?record=7&status=open&q=x",
    );
    expect(applyView("?status=closed", ["status"], "evil=1")).toBe("");
  });

  it("saves, replaces by name, lists the newest first and deletes", () => {
    saveView("test", "  Open pumps  ", "status=open");
    saveView("test", "Late", "late=1");
    saveView("test", "Open pumps", "status=open&q=pump");
    expect(loadViews("test")).toEqual([
      { name: "Open pumps", query: "status=open&q=pump" },
      { name: "Late", query: "late=1" },
    ]);
    expect(saveView("test", "   ", "x=1")).toHaveLength(2);
    expect(deleteView("test", "Late")).toEqual([
      { name: "Open pumps", query: "status=open&q=pump" },
    ]);
  });

  it("ignores a broken stored list", () => {
    window.localStorage.setItem("manara.views.test", "{not json");
    expect(loadViews("test")).toEqual([]);
    window.localStorage.setItem("manara.views.test", JSON.stringify([{ name: 3 }, "x"]));
    expect(loadViews("test")).toEqual([]);
  });

  it("saves the current filters under a name and opens a saved view in one click", () => {
    saveView("test", "Closed", "status=closed");
    window.history.replaceState(null, "", "/list?status=open&tab=a");
    inEnglish(<SavedViews screen="test" keys={["status"]} />, "status=open&tab=a");

    fireEvent.click(screen.getByRole("button", { name: "Save this view" }));
    fireEvent.change(screen.getByLabelText("Name of the view"), { target: { value: "Open" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(loadViews("test")[0]).toEqual({ name: "Open", query: "status=open" });
    expect(screen.getByRole("button", { name: "Open" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Closed" }));
    expect(window.location.search).toBe("?tab=a&status=closed");

    fireEvent.click(screen.getByRole("button", { name: "Delete the view Closed" }));
    expect(loadViews("test").map((v) => v.name)).toEqual(["Open"]);
  });

  it("shows nothing when there is nothing to save or open", () => {
    inEnglish(<SavedViews screen="test" keys={["status"]} />);
    expect(screen.queryByTestId("saved-views")).toBeNull();
  });
});

describe("screen filters", () => {
  const letter = (over: Partial<LetterSummary>): LetterSummary =>
    ({
      id: "l",
      title: "Notice of delay",
      contract_id: "c1",
      reading_status: "done",
      event_count: 0,
      proposed_count: 0,
      created_at: "2026-01-01T00:00:00Z",
      ...over,
    }) as LetterSummary;

  it("keeps the letters that match the title, contract, reading and events to decide", () => {
    const letters = [
      letter({ id: "a" }),
      letter({ id: "b", title: "Variation request", contract_id: "c2", proposed_count: 2 }),
      letter({ id: "c", title: "Delay update", reading_status: "failed" }),
    ];
    const ids = (f: Parameters<typeof filterLetters>[1]) =>
      filterLetters(letters, f).map((l) => l.id);
    expect(ids({})).toEqual(["a", "b", "c"]);
    expect(ids({ q: " DELAY " })).toEqual(["a", "c"]);
    expect(ids({ contract: "c2" })).toEqual(["b"]);
    expect(ids({ status: "failed" })).toEqual(["c"]);
    expect(ids({ decide: "1" })).toEqual(["b"]);
    expect(ids({ q: "delay", status: "done" })).toEqual(["a"]);
  });

  it("keeps the activities that match the search and the path chosen", () => {
    const act = (over: Partial<ActivityView>): ActivityView =>
      ({
        id: "x",
        code: "A100",
        name: "Pour slab",
        driving_path: false,
        is_critical: false,
        ...over,
      }) as ActivityView;
    const list = [
      act({ id: "1", driving_path: true, is_critical: true }),
      act({ id: "2", code: "B200", name: "Install pumps", is_critical: true }),
      act({ id: "3", code: "C300", name: "Paint" }),
    ];
    const ids = (f: Parameters<typeof filterActivities>[1]) =>
      filterActivities(list, f).map((a) => a.id);
    expect(ids({ q: "b2" })).toEqual(["2"]);
    expect(ids({ q: "pump" })).toEqual(["2"]);
    expect(ids({ path: "driving" })).toEqual(["1"]);
    expect(ids({ path: "critical" })).toEqual(["1", "2"]);
  });
});

describe("the overview's tile chooser", () => {
  const tiles = [
    { name: "cost", title: "Cost" },
    { name: "deadlines", title: "Deadlines" },
  ];

  it("hides a tile, keeps the last one shown, and shows them all again", () => {
    const onChange = vi.fn();
    const { rerender } = inEnglish(<TileChooser tiles={tiles} hidden={[]} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Tiles (2 of 2)" }));
    fireEvent.click(screen.getByLabelText("Cost"));
    expect(onChange).toHaveBeenLastCalledWith(["cost"]);

    rerender(
      <SearchParamsContext.Provider value={new URLSearchParams() as never}>
        <NextIntlClientProvider locale="en" messages={en}>
          <TileChooser tiles={tiles} hidden={["cost"]} onChange={onChange} />
        </NextIntlClientProvider>
      </SearchParamsContext.Provider>,
    );
    expect(screen.getByLabelText("Deadlines")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Show all tiles" }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
});
