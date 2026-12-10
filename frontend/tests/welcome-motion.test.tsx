import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TimelineDemo, type TimelineText } from "@/components/welcome/TimelineDemo";
import {
  DEMO_FLOORS,
  dayPart,
  demoTimeline,
  revealShare,
  riyadhTime,
  scrollShare,
} from "@/components/welcome/welcomeMotion";

describe("scrollShare", () => {
  it("runs from 0 at the top to 1 at the bottom", () => {
    expect(scrollShare(0, 3000, 1000)).toBe(0);
    expect(scrollShare(1000, 3000, 1000)).toBe(0.5);
    expect(scrollShare(2000, 3000, 1000)).toBe(1);
  });
  it("is 0 for a page shorter than the view, and never leaves 0..1", () => {
    expect(scrollShare(50, 800, 1000)).toBe(0);
    expect(scrollShare(-40, 3000, 1000)).toBe(0);
    expect(scrollShare(5000, 3000, 1000)).toBe(1);
  });
});

describe("revealShare", () => {
  it("is a blueprint low in the view and a photo once risen", () => {
    expect(revealShare(1200, 1000)).toBe(0);
    expect(revealShare(900, 1000)).toBe(0);
    expect(revealShare(625, 1000)).toBeCloseTo(0.5, 2);
    expect(revealShare(350, 1000)).toBe(1);
    expect(revealShare(-200, 1000)).toBe(1);
  });
});

describe("dayPart", () => {
  it.each([
    [4, "night"],
    [5, "dawn"],
    [7, "dawn"],
    [8, "day"],
    [15, "day"],
    [16, "dusk"],
    [18, "dusk"],
    [19, "night"],
    [0, "night"],
  ])("hour %i is %s", (h, part) => {
    expect(dayPart(h)).toBe(part);
  });
});

describe("riyadhTime", () => {
  it("is UTC+3", () => {
    expect(riyadhTime(new Date("2026-12-10T21:30:00Z"))).toEqual({ hour: 0, minute: 30 });
    expect(riyadhTime(new Date("2026-06-01T05:05:00Z"))).toEqual({ hour: 8, minute: 5 });
  });
});

describe("demoTimeline", () => {
  it("starts empty and on time, and ends complete and on time", () => {
    expect(demoTimeline(0)).toMatchObject({ planned: 0, actual: 0, slipDays: 0, floors: 0 });
    expect(demoTimeline(18)).toMatchObject({
      planned: 100,
      actual: 100,
      spi: 1,
      slipDays: 0,
      floors: DEMO_FLOORS,
    });
  });
  it("runs behind in the middle months", () => {
    const mid = demoTimeline(9);
    expect(mid.actual).toBeLessThan(mid.planned);
    expect(mid.spi).toBeLessThan(0.95);
    expect(mid.slipDays).toBeGreaterThan(14);
  });
  it("clamps and rounds the month", () => {
    expect(demoTimeline(-3).month).toBe(0);
    expect(demoTimeline(40).month).toBe(18);
    expect(demoTimeline(4.6).month).toBe(5);
  });
  it("never builds more than it has progressed", () => {
    for (let m = 0; m <= 18; m++) {
      const d = demoTimeline(m);
      expect(d.floors).toBeLessThanOrEqual(DEMO_FLOORS);
      expect(d.actual).toBeLessThanOrEqual(d.planned);
    }
  });
});

const text: TimelineText = {
  slider: "Project month",
  month: "Month {m} of {n}",
  planned: "Planned progress",
  actual: "Actual progress",
  spi: "Schedule index (SPI)",
  cpi: "Cost index (CPI)",
  slip: "Forecast delay",
  days: "{n} days",
  onTime: "On time",
  floors: "Floors built:",
  of: "{n} of {total}",
  demo: "Demo data for illustration, not a real project.",
};

describe("TimelineDemo", () => {
  it("updates the figures as the slider moves", () => {
    render(<TimelineDemo t={text} locale="en" />);
    const slider = screen.getByLabelText("Project month");
    expect(slider).toHaveAttribute("aria-valuetext", "Month 9 of 18");
    expect(screen.getByText(`${demoTimeline(9).slipDays} days`)).toBeInTheDocument();

    fireEvent.change(slider, { target: { value: "18" } });
    expect(slider).toHaveAttribute("aria-valuetext", "Month 18 of 18");
    expect(screen.getByText("On time")).toBeInTheDocument();
    expect(screen.getByRole("img")).toHaveAccessibleName("Month 18 of 18: Floors built: 20 of 20");
  });
});
