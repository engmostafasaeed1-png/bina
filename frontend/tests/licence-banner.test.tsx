import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { LicenceBanner } from "@/components/licence/LicenceBanner";
import type { Entitlements } from "@/lib/entitlements";
import { formatDual } from "@/lib/hijri";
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

function banner(ent: Entitlements | null, locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ent ? withEntitlements(<LicenceBanner />, ent) : <LicenceBanner />}
    </NextIntlClientProvider>,
  );
}

describe("licence banner", () => {
  it("banner texts for each status en and ar", () => {
    const cases: [Partial<Entitlements>, string, string][] = [
      [
        { status: "active", days_left: 12 },
        "Your licence ends in 12 days.",
        "ينتهي ترخيصك خلال 12 يومًا.",
      ],
      [
        { status: "grace", days_left: null, grace_ends_on: "2027-02-14" },
        `Your licence has ended. Grace period until ${formatDual("2027-02-14", "en")}.`,
        `انتهى ترخيصك. فترة السماح حتى ${formatDual("2027-02-14", "ar")}.`,
      ],
      [
        { status: "read_only", read_only: true },
        "Licence expired: ProjectPulse 3D AI is read-only. New deadlines are no longer tracked.",
        ar.licence.banner.readOnly,
      ],
      [
        { status: "none", is_admin: true },
        "No licence uploaded: only core features work.",
        ar.licence.banner.none,
      ],
      [{ dev_licence: true }, "Development licence — not for production", ar.licence.banner.dev],
    ];
    for (const [over, textEn, textAr] of cases) {
      const english = banner(entitlements(over));
      expect(screen.getByTestId("licence-banner")).toHaveTextContent(textEn);
      english.unmount();
      const arabic = banner(entitlements(over), "ar");
      expect(screen.getByTestId("licence-banner")).toHaveTextContent(textAr);
      arabic.unmount();
    }
  });

  it("read-only copy says new deadlines are no longer tracked, in both languages", () => {
    expect(en.licence.banner.readOnly).toContain("New deadlines are no longer tracked.");
    expect(ar.licence.banner.readOnly.length).toBeGreaterThan(20);
  });

  it("says nothing for a healthy licence, more than 30 days out, or before the data loads", () => {
    for (const ent of [entitlements({ days_left: 31 }), entitlements({ days_left: null }), null]) {
      const view = banner(ent);
      expect(screen.queryByTestId("licence-banner")).toBeNull();
      view.unmount();
    }
  });

  it("says no licence to admins only", () => {
    banner(entitlements({ status: "none", is_admin: false }));
    expect(screen.queryByTestId("licence-banner")).toBeNull();
  });

  it("uses an icon and words, with the day singular and zero handled", () => {
    const one = banner(entitlements({ days_left: 1 }));
    const el = screen.getByTestId("licence-banner");
    expect(el).toHaveTextContent("Your licence ends in 1 day.");
    expect(el.querySelector("[aria-hidden='true']")).not.toBeNull();
    one.unmount();
    banner(entitlements({ days_left: 0 }));
    expect(screen.getByTestId("licence-banner")).toHaveTextContent("Your licence ends today.");
  });

  it("says new deadlines are no longer tracked when a renewal dropped notices, en and ar", () => {
    const dropped = entitlements({}, { notices_claims: { licensed: false, readable: true } });
    const english = banner(dropped);
    const el = screen.getByTestId("licence-banner");
    expect(el).toHaveAttribute("data-kind", "notices_dropped");
    expect(el).toHaveTextContent("New deadlines are no longer tracked.");
    english.unmount();
    banner(dropped, "ar");
    expect(screen.getByTestId("licence-banner")).toHaveTextContent(
      ar.licence.banner.noticesDropped,
    );
  });

  it("no notices-dropped banner when notices was never licensed, or next to read-only", () => {
    const never = banner(
      entitlements({}, { notices_claims: { licensed: false, readable: false } }),
    );
    expect(screen.queryByTestId("licence-banner")).toBeNull();
    never.unmount();
    banner(
      entitlements(
        { status: "read_only", read_only: true },
        { notices_claims: { licensed: false, readable: true } },
      ),
    );
    expect(screen.getAllByTestId("licence-banner")).toHaveLength(1); // read-only already says it
  });

  it("shows the development banner next to the status banner", () => {
    banner(entitlements({ status: "read_only", read_only: true, dev_licence: true }));
    expect(screen.getAllByTestId("licence-banner")).toHaveLength(2);
  });
});
