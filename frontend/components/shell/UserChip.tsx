"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { Avatar } from "@/components/ui/Avatar";
import { getProfile, type Profile } from "@/lib/auth";
import { isAuthDisabled } from "@/lib/guard";

/** The signed-in user's name and role. Not a menu: the app has no sign-out yet. */
export function UserChip() {
  const t = useTranslations("topbar");
  const { data: ent } = useEntitlements();
  const [profile, setProfile] = useState<Profile | null>(null);

  useEffect(() => {
    if (isAuthDisabled()) return; // no session to read (and no sign-in settings to load)
    let cancelled = false;
    getProfile()
      .then((p) => !cancelled && setProfile(p))
      .catch(() => {}); // no name shown
    return () => {
      cancelled = true;
    };
  }, []);

  const name = profile?.name ?? profile?.email ?? null;
  const role = ent?.is_platform_owner
    ? t("rolePlatformOwner")
    : ent?.is_admin
      ? t("roleAdmin")
      : null;
  if (!name && !role) return null;

  return (
    <div className="flex min-h-11 min-w-0 items-center gap-2 rounded-ctl px-2">
      {name && <Avatar name={name} size={28} />}
      <span className={`min-w-0 text-sm leading-tight ${name ? "hidden sm:block" : ""}`}>
        {name && (
          <span dir="auto" className="block max-w-40 truncate font-medium text-text">
            {name}
          </span>
        )}
        {role && <span className="block text-xs text-muted">{role}</span>}
      </span>
    </div>
  );
}
