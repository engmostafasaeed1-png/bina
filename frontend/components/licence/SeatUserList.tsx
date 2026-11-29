"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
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

  const columns: Column<SeatUser>[] = [
    {
      key: "name",
      header: t("users.name"),
      cell: (user) => <span dir="auto">{user.name}</span>,
      sortValue: (user) => user.name,
    },
    {
      key: "email",
      header: t("users.email"),
      cell: (user) => <span dir="ltr">{user.email}</span>,
      sortValue: (user) => user.email,
    },
    {
      key: "roles",
      header: t("users.roles"),
      cell: (user) => user.roles.join(", "),
      sortValue: (user) => user.roles.join(", "),
    },
    {
      key: "seats",
      header: t("users.seats"),
      cell: (user) => (
        <div className="space-y-1">
          {!user.in_directory ? (
            <p className="text-sm text-muted">{t("notInDirectory")}</p>
          ) : (
            !user.needs_seat && <p className="text-sm text-muted">{t("viewerNoSeat")}</p>
          )}
          {keysFor(user).map((key) => {
            const held = user.seats.includes(key);
            const blocked = !held && (overBy.get(key) ?? 0) > 0;
            return (
              <Button
                key={key}
                kind="ghost"
                role="switch"
                aria-checked={held}
                aria-label={t("seatToggle", { name: user.name, module: keyName(key) })}
                disabled={busy || blocked}
                onClick={() => onToggle(user, key, !held)}
                className="w-full justify-start text-sm"
              >
                <span aria-hidden="true">{held ? "☑" : "☐"}</span>
                <span>{keyName(key)}</span>
              </Button>
            );
          })}
        </div>
      ),
    },
  ];
  return (
    <Card
      as="section"
      data-testid="seat-users"
      aria-labelledby="seat-users-title"
      className="overflow-hidden"
    >
      <div className="p-6 pb-3">
        <h2 id="seat-users-title" className="font-display text-lg font-semibold">
          {t("users.title")}
        </h2>
        {seats.users.length === 0 && <EmptyState compact title={t("users.empty")} />}
      </div>
      {seats.users.length > 0 && (
        <DataTable
          caption={t("users.title")}
          columns={columns}
          rows={seats.users}
          rowKey={(user) => user.user_id}
          rowTestId={(user) => `seat-user-${user.user_id}`}
        />
      )}
    </Card>
  );
}
