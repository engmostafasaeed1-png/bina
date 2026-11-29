import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UserChip } from "@/components/shell/UserChip";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

const auth = vi.hoisted(() => ({
  getProfile: vi.fn(),
  signOut: vi.fn(),
}));
vi.mock("@/lib/auth", () => auth);

const guard = vi.hoisted(() => ({ disabled: false }));
vi.mock("@/lib/guard", () => ({ isAuthDisabled: () => guard.disabled }));

function renderChip(locale: "en" | "ar" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(<UserChip />, entitlements({ is_admin: true }))}
    </NextIntlClientProvider>,
  );
}

beforeEach(() => {
  guard.disabled = false;
  auth.getProfile.mockResolvedValue({ name: "Ali Hassan", email: "ali@tenant-a.test" });
  auth.signOut.mockResolvedValue(undefined);
});
afterEach(() => vi.clearAllMocks());

describe("UserChip", () => {
  it("opens a menu with the email and Sign out", async () => {
    renderChip();
    const button = await screen.findByRole("button", { name: "Account: Ali Hassan" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("menu", { name: "Account" })).toHaveTextContent("ali@tenant-a.test");
    expect(screen.getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
  });

  it("signs out in the page's language", async () => {
    renderChip("ar");
    fireEvent.click(await screen.findByRole("button", { name: "الحساب: Ali Hassan" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "تسجيل الخروج" }));
    expect(auth.signOut).toHaveBeenCalledWith("ar");
    expect(screen.getByRole("menuitem")).toBeDisabled();
  });

  it("lets the user try again if signing out fails", async () => {
    auth.signOut.mockRejectedValueOnce(new Error("offline"));
    renderChip();
    fireEvent.click(await screen.findByRole("button", { name: "Account: Ali Hassan" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByRole("menuitem", { name: "Sign out" })).toBeEnabled());
  });

  it("closes on Escape and on a click outside", async () => {
    renderChip();
    const button = await screen.findByRole("button", { name: "Account: Ali Hassan" });
    fireEvent.click(button);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("is a plain label when sign-in is turned off", async () => {
    guard.disabled = true;
    renderChip();
    expect(await screen.findByText("Admin")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(auth.getProfile).not.toHaveBeenCalled();
  });
});
