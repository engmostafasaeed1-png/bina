import { render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthGuard } from "@/components/shell/AuthGuard";
import { guardDecision } from "@/lib/guard";

const auth = vi.hoisted(() => ({
  hasSession: vi.fn(),
  signIn: vi.fn(),
}));
vi.mock("@/lib/auth", () => auth);
vi.mock("@/i18n/navigation", () => ({ usePathname: () => "/documents" }));

function renderGuard() {
  return render(
    <NextIntlClientProvider locale="ar" messages={{}}>
      <AuthGuard>
        <p>secret</p>
      </AuthGuard>
    </NextIntlClientProvider>,
  );
}

describe("guardDecision", () => {
  it("redirects without a session", () => {
    expect(guardDecision({ disabled: false, hasSession: false })).toBe("redirect");
  });
  it("renders with a session", () => {
    expect(guardDecision({ disabled: false, hasSession: true })).toBe("render");
  });
  it("renders only when explicitly disabled", () => {
    expect(guardDecision({ disabled: true, hasSession: false })).toBe("render");
  });
});

describe("AuthGuard", () => {
  beforeEach(() => {
    vi.unstubAllEnvs();
    auth.hasSession.mockReset();
    auth.signIn.mockReset().mockResolvedValue(undefined);
  });

  it("starts sign-in with locale and return path and renders nothing without a session", async () => {
    auth.hasSession.mockResolvedValue(false);
    renderGuard();
    await waitFor(() =>
      expect(auth.signIn).toHaveBeenCalledWith({ locale: "ar", returnTo: "/documents" }),
    );
    expect(screen.queryByText("secret")).toBeNull();
  });

  it("renders children once a session exists", async () => {
    auth.hasSession.mockResolvedValue(true);
    renderGuard();
    expect(await screen.findByText("secret")).toBeInTheDocument();
    expect(auth.signIn).not.toHaveBeenCalled();
  });

  it("can be disabled explicitly for local UI work", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DISABLED", "true");
    renderGuard();
    expect(await screen.findByText("secret")).toBeInTheDocument();
    expect(auth.hasSession).not.toHaveBeenCalled();
  });
});
