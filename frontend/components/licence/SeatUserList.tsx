"use client";

import { useTranslations } from "next-intl";

import type { SeatKey, SeatsView, SeatUser } from "@/lib/licence-api";

type Props = {
  seats: SeatsView;
  /** True while a seat change is in flight: every toggle waits. */
  busy: boolean;
  /** Assigns the seat when `assign`, frees it otherwise. */
  onToggle: (user: SeatUser, seatKey: SeatKey, assign: boolean) => void;
};

/** People with one toggle per seat key; a viewer needs no seat, a departed holder can be freed. */
export function SeatUserList({ seats, busy, onToggle }: Props) {
  const t = useTranslations("licence.admin");
  const keyName = (key: string) => (key === "pooled" ? t("pooledRow") : t(`modules.${key}`));
  const overBy = new Map(seats.usage.map((u) => [u.seat_key, u.over_by]));

  function keysFor(user: SeatUser): SeatKey[] {
    if (!user.needs_seat && user.seats.length === 0) return [];
    const all = seats.usage.map((u) => u.seat_key);
    return [...all, ...user.seats.filter((k) => !all.includes(k))];
  }

  return (
    <section
      data-testid="seat-users"
      aria-labelledby="seat-users-title"
      className="space-y-3 rounded-sm bg-surface p-6"
    >
      <h2 id="seat-users-title" className="font-display text-lg font-medium">
        {t("users.title")}
      </h2>
      {seats.users.length === 0 ? (
        <p className="text-sm text-muted">{t("users.empty")}</p>
      ) : (
        <table className="w-full text-start">
          <thead>
            <tr>
              {(["name", "email", "roles", "seats"] as const).map((c) => (
                <th key={c} scope="col" className="py-2 text-start font-medium">
                  {t(`users.${c}`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {seats.users.map((user) => (
              <tr
                key={user.user_id}
                data-testid={`seat-user-${user.user_id}`}
                className="border-t border-line align-top"
              >
                <td className="py-2" dir="auto">
                  {user.name}
                </td>
                <td className="py-2" dir="ltr">
                  {user.email}
                </td>
                <td className="py-2">{user.roles.join(", ")}</td>
                <td className="space-y-1 py-2">
                  {!user.in_directory ? (
                    <p className="text-sm text-muted">{t("notInDirectory")}</p>
                  ) : (
                    !user.needs_seat && <p className="text-sm text-muted">{t("viewerNoSeat")}</p>
                  )}
                  {keysFor(user).map((key) => {
                    const held = user.seats.includes(key);
                    const blocked = !held && (overBy.get(key) ?? 0) > 0;
                    return (
                      <button
                        key={key}
                        type="button"
                        role="switch"
                        aria-checked={held}
                        aria-label={t("seatToggle", {
                          name: user.name,
                          module: keyName(key),
                        })}
                        disabled={busy || blocked}
                        onClick={() => onToggle(user, key, !held)}
                        className="flex items-center gap-2 rounded-sm border border-line px-3 py-1 text-sm disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel"
                      >
                        <span aria-hidden="true">{held ? "☑" : "☐"}</span>
                        <span>{keyName(key)}</span>
                      </button>
                    );
                  })}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
