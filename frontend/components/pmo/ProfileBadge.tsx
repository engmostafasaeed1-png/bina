"use client";

import { useTranslations } from "next-intl";

import type { ProfileView } from "@/lib/pmo-api";

/** "Draft — verify with a real file" on a mapping profile not yet checked against real exports. */
export function ProfileBadge({ profile }: { profile: Pick<ProfileView, "status"> | undefined }) {
  const t = useTranslations("pmo");
  if (profile?.status !== "draft") return null;
  return (
    <span
      data-testid="profile-draft"
      className="inline-block rounded-sm border border-line bg-concrete px-2 py-0.5 text-xs font-medium"
    >
      {t("profileDraft")}
    </span>
  );
}
