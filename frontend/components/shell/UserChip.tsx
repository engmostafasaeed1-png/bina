"use client";

import { ChevronDown, LogOut } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { Avatar } from "@/components/ui/Avatar";
import { getProfile, signOut, type Profile } from "@/lib/auth";
import { isAuthDisabled } from "@/lib/guard";

/** The signed-in user's name and role; it opens a menu with Sign out. */
export function UserChip() {
  const t = useTranslations("topbar");
  const locale = useLocale();
  const { data: ent } = useEntitlements();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [open, setOpen] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menuId = useId();
  const authOff = isAuthDisabled();

  useEffect(() => {
    if (authOff) return; // no session to read (and no sign-in settings to load)
    let cancelled = false;
    getProfile()
      .then((p) => !cancelled && setProfile(p))
      .catch(() => {}); // no name shown
    return () => {
      cancelled = true;
    };
  }, [authOff]);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [open]);

  const name = profile?.name ?? profile?.email ?? null;
  const role = ent?.is_platform_owner
    ? t("rolePlatformOwner")
    : ent?.is_admin
      ? t("roleAdmin")
      : null;
  if (!name && !role) return null;

  const label = (
    <>
      {name && <Avatar name={name} size={28} />}
      <span className={`min-w-0 text-start text-sm leading-tight ${name ? "hidden sm:block" : ""}`}>
        {name && (
          <span dir="auto" className="block max-w-40 truncate font-medium text-text">
            {name}
          </span>
        )}
        {role && <span className="block text-xs text-muted">{role}</span>}
      </span>
    </>
  );

  // Without sign-in (local test runs) there is nothing to sign out of: the chip stays plain.
  if (authOff) {
    return <div className="flex min-h-11 min-w-0 items-center gap-2 rounded-ctl px-2">{label}</div>;
  }

  const leave = () => {
    setLeaving(true);
    signOut(locale).catch(() => setLeaving(false));
  };

  return (
    <div ref={root} className="relative min-w-0">
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={name ? t("accountOf", { name }) : t("account")}
        onClick={() => setOpen((o) => !o)}
        className="flex min-h-11 min-w-0 items-center gap-2 rounded-ctl px-2 hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-lapis"
      >
        {label}
        <ChevronDown size={14} aria-hidden="true" className="shrink-0 text-muted" />
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={t("account")}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              setOpen(false);
              button.current?.focus();
            }
          }}
          className="absolute end-0 top-full z-30 mt-1 w-56 max-w-[calc(100vw-2rem)] overflow-hidden rounded-ctl border border-line bg-surface py-1 shadow-hover"
        >
          {profile?.email && (
            <p
              dir="auto"
              className="truncate border-b border-line px-3 pb-2 pt-1 text-xs text-muted"
            >
              {profile.email}
            </p>
          )}
          <button
            type="button"
            role="menuitem"
            autoFocus
            disabled={leaving}
            onClick={leave}
            className="flex min-h-11 w-full items-center gap-2 px-3 text-start text-sm text-text hover:bg-tint-lapis focus-visible:bg-tint-lapis focus-visible:outline-none disabled:opacity-60"
          >
            <LogOut size={16} aria-hidden="true" className="shrink-0 text-muted rtl:-scale-x-100" />
            {leaving ? t("signingOut") : t("signOut")}
          </button>
        </div>
      )}
    </div>
  );
}
