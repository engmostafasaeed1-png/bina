"use client";

import { useLocale, useTranslations } from "next-intl";

import { isReadable } from "@/lib/entitlements";
import { formatDual } from "@/lib/hijri";

import { useEntitlements } from "./EntitlementsProvider";

const BANNER =
  "flex items-center gap-2 border-b border-line px-6 py-2 text-sm font-medium text-text";

function Banner({ kind, icon, text }: { kind: string; icon: string; text: string }) {
  return (
    <p role="status" data-testid="licence-banner" data-kind={kind} className={BANNER}>
      <span aria-hidden="true">{icon}</span>
      <span>{text}</span>
    </p>
  );
}

/** The licence state on every portal page: said in words with an icon, never colour alone. */
export function LicenceBanner() {
  const t = useTranslations("licence.banner");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const ent = useEntitlements().data;
  if (!ent) return null;

  let status: React.ReactNode = null;
  if (ent.status === "active" && ent.days_left !== null && ent.days_left <= 30) {
    status = <Banner kind="ends_soon" icon="⚠" text={t("endsSoon", { n: ent.days_left })} />;
  } else if (ent.status === "grace") {
    const date = ent.grace_ends_on ? formatDual(ent.grace_ends_on, locale) : "";
    status = <Banner kind="grace" icon="⚠" text={t("grace", { date })} />;
  } else if (ent.status === "read_only") {
    status = <Banner kind="read_only" icon="⛔" text={t("readOnly")} />;
  } else if (ent.status === "none" && ent.is_admin) {
    status = <Banner kind="none" icon="ⓘ" text={t("none")} />;
  }
  // A renewal dropped Notices and claims: its data stays readable, but say plainly that a
  // deadline arising from now on is not tracked. Read-only copy already says so.
  const noticesDropped =
    !ent.read_only &&
    isReadable(ent, "notices_claims") &&
    !ent.modules.some((m) => m.key === "notices_claims" && m.licensed);
  return (
    <>
      {status}
      {noticesDropped && <Banner kind="notices_dropped" icon="⚠" text={t("noticesDropped")} />}
      {ent.dev_licence && <Banner kind="dev" icon="⚙" text={t("dev")} />}
    </>
  );
}
