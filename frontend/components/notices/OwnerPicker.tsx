"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError } from "@/lib/api";
import { noticesApi, useEventError, type DirectoryUser } from "@/lib/notices-api";

type Props = {
  id: string;
  value: string;
  onChange: (userId: string) => void;
  /** Whether owners can be chosen; false while loading and when the user list is unavailable. */
  onAvailable: (available: boolean) => void;
  className: string;
};

/** Picks a deadline owner from the company's users (GET /directory/users). */
export function OwnerPicker({ id, value, onChange, onAvailable, className }: Props) {
  const t = useTranslations("events.form");
  const toNotice = useEventError();
  const [users, setUsers] = useState<DirectoryUser[] | null>(null);
  const [problem, setProblem] = useState<ErrorNotice | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    onAvailable(false);
    noticesApi
      .listDirectoryUsers()
      .then((list) => {
        if (cancelled) return;
        setUsers(list);
        setProblem(null);
        onAvailable(list.length > 0);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setUsers(null);
        // The directory is down (503) or the call failed: the owner can't be checked.
        const unavailable = err instanceof ApiError && err.code === "directory_unavailable";
        setProblem(
          unavailable ? { text: t("usersUnavailable"), signInAgain: false } : toNotice(err),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [attempt, onAvailable, t, toNotice]);

  const retry = useCallback(() => {
    setProblem(null);
    setAttempt((n) => n + 1);
  }, []);

  if (problem) {
    return (
      <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-on-red">
        <span>{problem.text}</span>
        {problem.signInAgain && <SignInAgainButton />}
        <button
          type="button"
          onClick={retry}
          className="rounded-sm border border-line px-2 py-0.5 text-xs text-text hover:border-ink focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {t("retry")}
        </button>
      </p>
    );
  }
  if (users === null) return <p className="text-xs text-muted">{t("ownersLoading")}</p>;
  if (users.length === 0) return <p className="text-xs text-on-red">{t("noUsers")}</p>;
  return (
    <select
      id={id}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      aria-invalid={value === ""}
      className={className}
    >
      <option value="">{t("chooseOwner")}</option>
      {users.map((u) => (
        <option key={u.user_id} value={u.user_id}>
          {u.email ? `${u.name} (${u.email})` : u.name}
        </option>
      ))}
    </select>
  );
}
