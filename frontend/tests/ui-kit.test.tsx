import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Avatar } from "@/components/ui/Avatar";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable } from "@/components/ui/DataTable";
import { DetailHeader } from "@/components/ui/DetailHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field, FIELD_BASE, FIELD_CLASS, FIELD_TEXTAREA } from "@/components/ui/Field";
import { field as pmoField } from "@/components/pmo/ui";
import { Hero } from "@/components/ui/Hero";
import { KpiCard } from "@/components/ui/KpiCard";
import { LinkTabs, pickTab } from "@/components/ui/LinkTabs";
import { ListCard } from "@/components/ui/ListCard";
import { ListSearch, matchesSearch } from "@/components/ui/ListSearch";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton, SkeletonCards } from "@/components/ui/Skeleton";
import { ToolTile } from "@/components/ui/ToolTile";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
  useRouter: () => ({ push: vi.fn() }),
}));

describe("Segmented", () => {
  it("marks the chosen option and reports clicks", () => {
    const onChange = vi.fn();
    render(
      <Segmented
        label="View"
        value="a"
        options={[
          { value: "a", label: "Alpha" },
          { value: "b", label: "Beta" },
        ]}
        onChange={onChange}
      />,
    );
    expect(screen.getByRole("tablist", { name: "View" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Alpha" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveClass("min-h-11");
    fireEvent.click(screen.getByRole("tab", { name: "Beta" }));
    expect(onChange).toHaveBeenCalledWith("b");
  });

  it("uses a roving tabindex and arrow keys", () => {
    const onChange = vi.fn();
    render(
      <Segmented
        label="View"
        value="a"
        options={[
          { value: "a", label: "Alpha" },
          { value: "b", label: "Beta" },
        ]}
        onChange={onChange}
      />,
    );
    expect(screen.getByRole("tab", { name: "Alpha" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Alpha" }), { key: "ArrowRight" });
    expect(onChange).toHaveBeenLastCalledWith("b");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Alpha" }), { key: "ArrowLeft" });
    expect(onChange).toHaveBeenLastCalledWith("b");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Alpha" }), { key: "End" });
    expect(onChange).toHaveBeenLastCalledWith("b");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Alpha" }), { key: "Home" });
    expect(onChange).toHaveBeenLastCalledWith("a");
  });
});

describe("DataTable", () => {
  type R = { id: string; n: string };
  const columns = [
    { key: "n", header: "Name", cell: (r: R) => r.n },
    { key: "i", header: "Id", cell: (r: R) => r.id, align: "end" as const },
  ];

  it("renders a caption and one body row per row", () => {
    render(
      <DataTable
        caption="People"
        columns={columns}
        rows={[
          { id: "1", n: "Ann" },
          { id: "2", n: "Bo" },
        ]}
        rowKey={(r) => r.id}
      />,
    );
    expect(screen.getByText("People").tagName).toBe("CAPTION");
    expect(screen.getAllByRole("columnheader")).toHaveLength(2);
    expect(within(screen.getAllByRole("rowgroup")[1]).getAllByRole("row")).toHaveLength(2);
  });

  it("links the first cell only when rowHref is given", () => {
    render(
      <DataTable
        caption="People"
        columns={columns}
        rows={[{ id: "1", n: "Ann" }]}
        rowKey={(r) => r.id}
        rowHref={(r) => `/p/${r.id}`}
      />,
    );
    const link = screen.getByRole("link", { name: "Ann" });
    expect(link).toHaveAttribute("href", "/p/1");
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("renders only the header when there are no rows", () => {
    render(<DataTable caption="People" columns={columns} rows={[]} rowKey={(r) => r.id} />);
    expect(screen.getAllByRole("row")).toHaveLength(1);
    expect(screen.getAllByRole("columnheader")).toHaveLength(2);
  });
});

describe("Avatar", () => {
  it("shows initials from the first two words", () => {
    render(<Avatar name="Tower A" />);
    expect(screen.getByText("TA")).toBeInTheDocument();
  });

  it("shows two Arabic initials", () => {
    render(<Avatar name="برج النور" />);
    expect(screen.getByText("با")).toBeInTheDocument();
  });

  it("uses the first two letters of a single word, upper-cased", () => {
    render(<Avatar name="mona" />);
    expect(screen.getByText("MO")).toBeInTheDocument();
  });

  it("picks a stable colour for a name", () => {
    const { container, rerender } = render(<Avatar name="Tower A" />);
    const first = (container.firstChild as HTMLElement).style.backgroundColor;
    rerender(<Avatar name="Tower A" />);
    expect((container.firstChild as HTMLElement).style.backgroundColor).toBe(first);
    const palette = ["#0f2430", "#2b59e8", "#5e7480", "#1f6b43", "#8a5a00", "#a8301d"].map(
      (hex) => {
        const probe = document.createElement("span");
        probe.style.backgroundColor = hex;
        return probe.style.backgroundColor;
      },
    );
    expect(palette).toContain(first);
  });

  it("is exposed as a labelled image", () => {
    render(<Avatar name="Tower A" />);
    expect(screen.getByRole("img", { name: "Tower A" })).toBeInTheDocument();
  });
});

describe("KpiCard", () => {
  it("is a link with href", () => {
    render(<KpiCard label="Open" value="12" dot="green" hint="on track" href="/x" />);
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", "/x");
    expect(link).toHaveTextContent("Open");
    expect(link).toHaveTextContent("12");
    expect(link).toHaveTextContent("on track");
  });

  it("is not a link without href", () => {
    render(<KpiCard label="Open" value="12" dot="red" />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("Open").parentElement?.className).not.toContain("hover:");
  });
});

describe("KpiCard as a filter button", () => {
  it("is a toggle button that reports clicks and its pressed state", () => {
    const onClick = vi.fn();
    const { rerender } = render(
      <KpiCard label="Late" value="2" dot="red" hint="A · B" onClick={onClick} pressed={false} />,
    );
    const button = screen.getByRole("button", { name: /Late/ });
    expect(button).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
    rerender(<KpiCard label="Late" value="2" dot="red" onClick={onClick} pressed />);
    expect(screen.getByRole("button", { name: /Late/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("link")).toBeNull();
  });
});

describe("Button", () => {
  it("is compact and sharp: 36px tall with 8px corners", () => {
    render(<Button kind="brass">Save</Button>);
    expect(screen.getByRole("button", { name: "Save" })).toHaveClass("min-h-9", "rounded-lg");
  });
});

describe("ToolTile", () => {
  it("renders no figure line when figure is absent", () => {
    render(
      <ToolTile
        href="/t"
        icon={<span>i</span>}
        label="Tool"
        description="Does things"
        accent="lapis"
      />,
    );
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", "/t");
    expect(link).toHaveClass("border-s-lapis");
    expect(screen.queryByTestId("tile-figure")).toBeNull();
  });

  it("renders the figure when given", () => {
    render(
      <ToolTile
        href="/t"
        icon={<span>i</span>}
        label="Tool"
        description="d"
        figure="3 open"
        accent="brass"
      />,
    );
    expect(screen.getByText("3 open")).toHaveClass("text-on-amber");
  });
});

describe("Hero", () => {
  it("renders the title and each figure", () => {
    render(
      <Hero
        title="Tower A"
        description="Main works"
        tags={<span>Active</span>}
        figures={[
          { label: "Value", value: "SAR 10M" },
          { label: "Progress", value: "42%" },
        ]}
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Tower A" })).toHaveAttribute(
      "title",
      "Tower A",
    );
    const section = screen.getByRole("heading", { level: 1 }).closest("section") as HTMLElement;
    expect(section.className).toContain("#0e7f8f");
    expect(section.className).not.toContain("#12b5a6");
    expect(screen.getByText("Value").parentElement).toHaveClass("bg-ink/25");
    expect(screen.getByText("Main works")).not.toHaveClass("text-white/85");
    expect(screen.getByText("Value")).toBeInTheDocument();
    expect(screen.getByText("SAR 10M")).toBeInTheDocument();
    expect(screen.getByText("Progress")).toBeInTheDocument();
    expect(screen.getByText("42%")).toBeInTheDocument();
    expect(screen.getByText("Active")).toBeInTheDocument();
  });
});

describe("Pill", () => {
  it("maps tones to tint classes", () => {
    render(<Pill tone="red">Late</Pill>);
    expect(screen.getByText("Late")).toHaveClass("bg-tint-red", "text-on-red");
  });
});

describe("PageHeader", () => {
  it("renders one h1 with sub and actions", () => {
    render(<PageHeader title="Deadlines" sub="All dates" actions={<button>Add</button>} />);
    expect(screen.getByRole("heading", { level: 1, name: "Deadlines" })).toBeInTheDocument();
    expect(screen.getByText("All dates")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
  });
});

describe("EmptyState", () => {
  it("renders title, body and action", () => {
    render(<EmptyState title="Nothing yet" body="Add one." action={<button>Add</button>} />);
    expect(screen.getByText("Nothing yet")).toBeInTheDocument();
    expect(screen.getByText("Add one.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
  });
});

describe("EmptyState without a body", () => {
  it("renders the title alone", () => {
    const { container } = render(<EmptyState title="No mail matches." />);
    expect(screen.getByRole("heading", { name: "No mail matches." })).toBeInTheDocument();
    expect(container.querySelector("p")).toBeNull();
  });
});

describe("Skeleton", () => {
  it("is hidden from assistive tech and renders the requested lines", () => {
    const { container } = render(<Skeleton lines={3} />);
    const root = container.firstChild as HTMLElement;
    expect(root).toHaveAttribute("aria-hidden", "true");
    expect(root.children).toHaveLength(3);
  });
});

describe("SkeletonCards", () => {
  it("stands in for the requested number of cards, hidden from assistive tech", () => {
    render(<SkeletonCards count={2} />);
    const root = screen.getByTestId("skeleton-cards");
    expect(root).toHaveAttribute("aria-hidden", "true");
    expect(root.children).toHaveLength(2);
  });
});

describe("MasterDetail", () => {
  it("labels the list region and renders both panes", () => {
    render(<MasterDetail listLabel="Projects" list={<p>list</p>} detail={<p>detail</p>} />);
    expect(
      within(screen.getByRole("region", { name: "Projects" })).getByText("list"),
    ).toBeInTheDocument();
    expect(screen.getByText("detail")).toBeInTheDocument();
  });
});

describe("MasterDetail on narrow screens", () => {
  it("hides the detail below lg when the list is the narrow pane", () => {
    render(
      <MasterDetail listLabel="Mail" narrow="list" list={<p>list</p>} detail={<p>detail</p>} />,
    );
    expect(screen.getByRole("region", { name: "Mail" })).not.toHaveClass("hidden");
    expect(screen.getByText("detail").parentElement).toHaveClass("hidden", "lg:block");
  });

  it("hides the list below lg and shows the back link when the detail is the narrow pane", () => {
    render(
      <MasterDetail
        listLabel="Mail"
        narrow="detail"
        back={<button type="button">Back to list</button>}
        list={<p>list</p>}
        detail={<p>detail</p>}
      />,
    );
    expect(screen.getByRole("region", { name: "Mail" })).toHaveClass("hidden", "lg:flex");
    const back = screen.getByRole("button", { name: "Back to list" });
    expect(back.parentElement).toHaveClass("lg:hidden");
    expect(screen.getByText("detail").parentElement).not.toHaveClass("hidden");
  });

  it("shows no back link on the list pane", () => {
    render(
      <MasterDetail
        listLabel="Mail"
        narrow="list"
        back={<button type="button">Back to list</button>}
        list={<p>list</p>}
        detail={<p>detail</p>}
      />,
    );
    expect(screen.queryByRole("button", { name: "Back to list" })).toBeNull();
  });
});

describe("ListCard", () => {
  it("is a link with title, sub line and slots, marked current when selected", () => {
    render(
      <ul>
        <ListCard
          href="/mail/m1"
          selected
          testId="card-m1"
          leading={<span>3d</span>}
          title="A very long subject that will not fit"
          sub="Gulf Engineering"
          trailing={<span>2</span>}
        />
        <ListCard href="/mail/m2" title="Other" />
      </ul>,
    );
    const [first, second] = screen.getAllByRole("link");
    expect(first).toHaveAttribute("href", "/mail/m1");
    expect(first).toHaveAttribute("aria-current", "true");
    expect(first).toHaveClass("min-h-11", "border-lapis", "bg-lapis/8");
    expect(first).toHaveTextContent("3d");
    expect(first).toHaveTextContent("Gulf Engineering");
    expect(first).toHaveTextContent("2");
    expect(screen.getByText("A very long subject that will not fit")).toHaveAttribute(
      "title",
      "A very long subject that will not fit",
    );
    expect(screen.getByText("A very long subject that will not fit")).toHaveClass("truncate");
    expect(screen.getByTestId("card-m1").tagName).toBe("LI");
    expect(second).not.toHaveAttribute("aria-current");
    expect(second).toHaveClass("border-line");
    expect(second).not.toHaveClass("border-lapis");
  });

  it("takes a border class when not selected", () => {
    render(
      <ul>
        <ListCard href="/a" title="A" borderClass="border-coral" />
        <ListCard href="/b" title="B" borderClass="border-coral" selected />
      </ul>,
    );
    const [a, b] = screen.getAllByRole("link");
    expect(a).toHaveClass("border-coral");
    expect(b).not.toHaveClass("border-coral");
  });
});

describe("ListCard shown by default on wide screens", () => {
  it("is not current, and looks selected from lg up only", () => {
    render(
      <ul>
        <ListCard href="/a" title="A" selected="wide" />
      </ul>,
    );
    const card = screen.getByRole("link");
    expect(card).not.toHaveAttribute("aria-current");
    expect(card).toHaveClass("border-line", "lg:border-lapis", "lg:bg-lapis/8");
    expect(card).not.toHaveClass("border-lapis");
  });
});

describe("ListSearch", () => {
  it("is a labelled search box that reports what is typed", () => {
    const onChange = vi.fn();
    render(<ListSearch label="Find a deadline" value="" onChange={onChange} />);
    const box = screen.getByRole("searchbox", { name: "Find a deadline" });
    expect(box).toHaveClass("min-h-11");
    expect(box).toHaveAttribute("placeholder", "Find a deadline");
    fireEvent.change(box, { target: { value: "claim" } });
    expect(onChange).toHaveBeenCalledWith("claim");
  });

  it("can show its label, as in a filter form", () => {
    render(<ListSearch label="Number or subject" value="" onChange={() => {}} showLabel />);
    expect(screen.getByText("Number or subject")).not.toHaveClass("sr-only");
    expect(screen.getByRole("searchbox", { name: "Number or subject" })).toBeInTheDocument();
  });

  it("matches any of the card's words, case-insensitively; an empty search keeps all", () => {
    expect(matchesSearch("", "Anything")).toBe(true);
    expect(matchesSearch("  ", null)).toBe(true);
    expect(matchesSearch("GULF", "Access", "Gulf Engineering")).toBe(true);
    expect(matchesSearch("slab", "Access", null, undefined)).toBe(false);
  });
});

describe("DetailHeader", () => {
  it("renders an h2 title with pills, meta and actions in a card", () => {
    render(
      <DetailHeader
        title="Notice of claim"
        titleText="20.2.1 Notice of claim"
        pills={<span>Running</span>}
        meta="Due 30 Mar 2027"
        actions={<button>Mark sent</button>}
      />,
    );
    const h2 = screen.getByRole("heading", { level: 2, name: "Notice of claim" });
    expect(h2).toHaveAttribute("title", "20.2.1 Notice of claim");
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText("Due 30 Mar 2027")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark sent" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });
});

describe("Card", () => {
  it("renders children with the given class", () => {
    render(<Card className="extra">hi</Card>);
    expect(screen.getByText("hi")).toHaveClass("extra");
  });
});

describe("Field", () => {
  it("labels an input and keeps the attributes given", () => {
    render(<Field label="Name" value="x" onChange={() => {}} maxLength={20} />);
    const input = screen.getByLabelText("Name");
    expect(input.tagName).toBe("INPUT");
    expect(input).toHaveAttribute("maxlength", "20");
    expect(input).toHaveClass("min-h-11", "rounded-[var(--radius-ctl)]");
    expect(input).not.toHaveAttribute("aria-invalid");
  });

  it("wires the hint and the error to the control", () => {
    render(<Field label="Code" hint="Short code" error="Required" />);
    const input = screen.getByLabelText("Code");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Short code Required");
  });

  it("renders a select with options and a textarea", () => {
    render(
      <>
        <Field as="select" label="Kind" defaultValue="b">
          <option value="a">A</option>
          <option value="b">B</option>
        </Field>
        <Field as="textarea" label="Notes" rows={3} />
      </>,
    );
    expect(screen.getByLabelText("Kind").tagName).toBe("SELECT");
    expect(screen.getByLabelText("Kind")).toHaveValue("b");
    expect(screen.getByLabelText("Notes").tagName).toBe("TEXTAREA");
  });

  it("keeps a caller's id and describedby", () => {
    render(<Field label="Q" id="q1" aria-describedby="extra" hint="h" />);
    const input = screen.getByLabelText("Q");
    expect(input).toHaveAttribute("id", "q1");
    expect(input.getAttribute("aria-describedby")).toBe("extra q1-hint");
  });
});

describe("LinkTabs", () => {
  const tabs = [
    { key: "a", label: "Alpha" },
    { key: "b", label: "Beta" },
  ] as const;

  it("is a nav of links with the current one marked", () => {
    render(<LinkTabs label="Sections" basePath="/p" tabs={tabs} current="b" />);
    expect(screen.getByRole("navigation", { name: "Sections" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Beta" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Alpha" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "Alpha" })).toHaveAttribute("href", "/p?tab=a");
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.getByRole("link", { name: "Alpha" })).toHaveClass("min-h-11");
  });

  it("links a tab with its own href to that page, the others by ?tab=", () => {
    render(
      <LinkTabs
        label="Settings"
        basePath="/s"
        tabs={[
          { key: "one", label: "One", href: "/s" },
          { key: "two", label: "Two", href: "/s/two" },
          { key: "three", label: "Three" },
        ]}
        current="two"
      />,
    );
    expect(screen.getByRole("link", { name: "One" })).toHaveAttribute("href", "/s");
    expect(screen.getByRole("link", { name: "Two" })).toHaveAttribute("href", "/s/two");
    expect(screen.getByRole("link", { name: "Two" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Three" })).toHaveAttribute("href", "/s?tab=three");
  });

  it("picks the named tab, else the first", () => {
    expect(pickTab(tabs, "b")).toBe("b");
    expect(pickTab(tabs, "zzz")).toBe("a");
    expect(pickTab(tabs, null)).toBe("a");
  });
});

describe("DataTable extras", () => {
  it("renders a footer, row test ids, node headers and cell classes", () => {
    render(
      <DataTable
        caption="Totals"
        columns={[
          { key: "n", header: "Name", cell: (r: { n: string }) => r.n },
          {
            key: "v",
            header: <span className="sr-only">Open</span>,
            cell: () => "x",
            cellClass: "tabular-nums",
          },
        ]}
        rows={[{ n: "Ann" }]}
        rowKey={(r) => r.n}
        rowTestId="r"
        footer={
          <tr data-testid="foot">
            <td>Sum</td>
          </tr>
        }
      />,
    );
    expect(screen.getByTestId("r")).toBeInTheDocument();
    expect(screen.getByTestId("foot").closest("tfoot")).not.toBeNull();
    expect(screen.getByRole("columnheader", { name: "Open" })).toBeInTheDocument();
    expect(screen.getByText("x")).toHaveClass("tabular-nums");
  });
});

describe("buttonClass", () => {
  it("gives a link the look of a button", () => {
    expect(buttonClass("brass")).toContain("min-h-9");
    expect(buttonClass("ghost", "w-full")).toContain("w-full");
  });
});

describe("Card", () => {
  it("passes other attributes through", () => {
    render(
      <Card data-testid="c" className="p-4">
        x
      </Card>,
    );
    expect(screen.getByTestId("c")).toHaveClass("p-4", "border-line");
  });
});

describe("PageHeader extras", () => {
  it("takes a node as its sub line and a title direction", () => {
    render(
      <PageHeader title="Main works" titleDir="auto" sub={<span data-testid="sub">v2</span>} />,
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveAttribute("dir", "auto");
    expect(screen.getByTestId("sub")).toHaveTextContent("v2");
  });
});

describe("Field ref", () => {
  it("hands its ref to the control", () => {
    const ref = { current: null as HTMLInputElement | null };
    render(<Field label="File" type="file" ref={ref} />);
    expect(ref.current).toBe(screen.getByLabelText("File"));
  });
});

describe("DataTable row test ids", () => {
  it("makes a test id from the row", () => {
    render(
      <DataTable
        caption="Rows"
        columns={[{ key: "n", header: "N", cell: (r: { n: string }) => r.n }]}
        rows={[{ n: "a" }, { n: "b" }]}
        rowKey={(r) => r.n}
        rowTestId={(r) => `row-${r.n}`}
      />,
    );
    expect(screen.getByTestId("row-a")).toBeInTheDocument();
    expect(screen.getByTestId("row-b")).toBeInTheDocument();
  });
});

describe("field styling", () => {
  it("shows a focus-visible outline: the outline utilities, never outline-none", () => {
    for (const cls of [FIELD_BASE, FIELD_CLASS, FIELD_TEXTAREA]) {
      expect(cls).toContain("focus-visible:outline-2");
      expect(cls).toContain("focus-visible:outline-lapis");
      expect(cls).toContain("focus-visible:outline-offset-2");
      expect(cls).not.toMatch(/(^|\s)outline-(none|hidden)(\s|$)/);
    }
  });

  it("no kit component combines outline-none with a focus-visible outline", () => {
    const dir = join(process.cwd(), "components", "ui");
    for (const name of readdirSync(dir).filter((n) => n.endsWith(".tsx"))) {
      const src = readFileSync(join(dir, name), "utf8");
      expect(/(^|[\s"'`])outline-none/.test(src) && src.includes("outline-2"), name).toBe(false);
    }
  });

  it("the shared strings carry no invalid styling; only Field with an error is red", () => {
    expect(FIELD_BASE).not.toContain("invalid");
    expect(FIELD_BASE).not.toContain("border-on-red");
    expect(pmoField).not.toContain("border-on-red");
    render(<input aria-label="bare" className={pmoField} aria-invalid="true" />);
    expect(screen.getByLabelText("bare").className).not.toMatch(/on-red|invalid/);
    render(<Field label="With error" error="Required" />);
    expect(screen.getByLabelText("With error")).toHaveClass("border-on-red");
    render(<Field label="Pristine" />);
    expect(screen.getByLabelText("Pristine")).not.toHaveClass("border-on-red");
  });

  it("announces an error, and gives textareas vertical padding", () => {
    render(<Field label="Code" error="Required" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Required");
    render(<Field as="textarea" label="Notes" />);
    expect(screen.getByLabelText("Notes")).toHaveClass("py-2");
    expect(FIELD_TEXTAREA).toContain("py-2");
  });
});

describe("Card as, EmptyState compact, Pill test id", () => {
  it("renders a named section or a list item", () => {
    render(
      <>
        <Card as="section" aria-labelledby="h" id="s">
          <h2 id="h">Heading</h2>
        </Card>
        <ul>
          <Card as="li" data-testid="li">
            x
          </Card>
        </ul>
      </>,
    );
    expect(screen.getByRole("region", { name: "Heading" }).tagName).toBe("SECTION");
    expect(screen.getByTestId("li").tagName).toBe("LI");
  });

  it("a compact empty state is a paragraph with no card and no heading", () => {
    render(<EmptyState compact title="Nothing here." />);
    expect(screen.getByText("Nothing here.").tagName).toBe("P");
    expect(screen.queryByRole("heading")).toBeNull();
    expect(screen.getByText("Nothing here.").parentElement).not.toHaveClass("border");
  });

  it("a pill passes its test id", () => {
    render(
      <Pill tone="lapis" data-testid="p">
        Draft
      </Pill>,
    );
    expect(screen.getByTestId("p")).toHaveTextContent("Draft");
  });
});
