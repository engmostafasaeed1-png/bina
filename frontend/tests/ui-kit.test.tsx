import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Avatar } from "@/components/ui/Avatar";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Hero } from "@/components/ui/Hero";
import { KpiCard } from "@/components/ui/KpiCard";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { PageHeader } from "@/components/ui/PageHeader";
import { Pill } from "@/components/ui/Pill";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton } from "@/components/ui/Skeleton";
import { ToolTile } from "@/components/ui/ToolTile";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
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
    const palette = ["#0f2430", "#2b59e8", "#5e7480", "#1f6b43", "#8a5a00", "#a8301d"].map((hex) => {
      const probe = document.createElement("span");
      probe.style.backgroundColor = hex;
      return probe.style.backgroundColor;
    });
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
  it("has a 44px touch target", () => {
    render(<Button kind="brass">Save</Button>);
    expect(screen.getByRole("button", { name: "Save" })).toHaveClass("min-h-11");
  });
});

describe("ToolTile", () => {
  it("renders no figure line when figure is absent", () => {
    render(
      <ToolTile href="/t" icon={<span>i</span>} label="Tool" description="Does things" accent="lapis" />,
    );
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", "/t");
    expect(link).toHaveClass("border-s-lapis");
    expect(screen.queryByTestId("tile-figure")).toBeNull();
  });

  it("renders the figure when given", () => {
    render(
      <ToolTile href="/t" icon={<span>i</span>} label="Tool" description="d" figure="3 open" accent="brass" />,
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
    expect(screen.getByRole("heading", { level: 1, name: "Tower A" })).toHaveAttribute("title", "Tower A");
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

describe("Skeleton", () => {
  it("is hidden from assistive tech and renders the requested lines", () => {
    const { container } = render(<Skeleton lines={3} />);
    const root = container.firstChild as HTMLElement;
    expect(root).toHaveAttribute("aria-hidden", "true");
    expect(root.children).toHaveLength(3);
  });
});

describe("MasterDetail", () => {
  it("labels the list region and renders both panes", () => {
    render(<MasterDetail listLabel="Projects" list={<p>list</p>} detail={<p>detail</p>} />);
    expect(within(screen.getByRole("region", { name: "Projects" })).getByText("list")).toBeInTheDocument();
    expect(screen.getByText("detail")).toBeInTheDocument();
  });
});

describe("Card", () => {
  it("renders children with the given class", () => {
    render(<Card className="extra">hi</Card>);
    expect(screen.getByText("hi")).toHaveClass("extra");
  });
});
