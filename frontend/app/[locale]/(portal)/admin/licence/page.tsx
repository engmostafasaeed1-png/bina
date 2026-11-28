"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { LicenceCards } from "@/components/licence/LicenceCards";
import { LicenceHistory } from "@/components/licence/LicenceHistory";
import { LicenceSummary } from "@/components/licence/LicenceSummary";
import { LicenceUpload, type UploadOutcome } from "@/components/licence/LicenceUpload";
import { SeatUsageTable } from "@/components/licence/SeatUsageTable";
import { SeatUserList } from "@/components/licence/SeatUserList";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api";
import { todayIso } from "@/lib/pmo-api";
import {
  assignSeat,
  freeSeat,
  getLicence,
  getSeats,
  SEAT_ERROR_CODES,
  UPLOAD_REFUSAL_CODES,
  uploadLicence,
  type LicenceStatusView,
  type SeatKey,
  type SeatsView,
  type SeatUser,
} from "@/lib/licence-api";

/** Admin → Licence & seats: the licence in force, seats in use, people, upload and history. */
export default function LicencePage() {
  const t = useTranslations("licence.admin");
  const toNotice = useErrorNotice();
  const { refresh } = useEntitlements();
  const [licence, setLicence] = useState<LicenceStatusView | null>(null);
  const [seats, setSeats] = useState<SeatsView | null>(null);
  const [loadErrors, setLoadErrors] = useState<ErrorNotice[]>([]);
  const [seatError, setSeatError] = useState<ErrorNotice | null>(null);
  const [outcome, setOutcome] = useState<UploadOutcome>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const latest = useRef({ t, toNotice });
  latest.current = { t, toNotice };

  /** The sentence for a failed call: this screen's own codes first, then the shared ones. */
  const notice = useCallback(
    (err: unknown, codes: readonly string[], group: "refusals" | "errors"): ErrorNotice => {
      if (err instanceof ApiError && err.code && codes.includes(err.code)) {
        return { text: latest.current.t(`${group}.${err.code}`), signInAgain: false };
      }
      return latest.current.toNotice(err);
    },
    [],
  );

  const load = useCallback(async () => {
    const [l, s] = await Promise.allSettled([getLicence(), getSeats()]);
    if (l.status === "fulfilled") setLicence(l.value);
    if (s.status === "fulfilled") setSeats(s.value);
    const failed: ErrorNotice[] = [];
    if (l.status === "rejected") failed.push(notice(l.reason, SEAT_ERROR_CODES, "errors"));
    if (s.status === "rejected") failed.push(notice(s.reason, SEAT_ERROR_CODES, "errors"));
    setLoadErrors(failed.filter((n, i) => failed.findIndex((m) => m.text === n.text) === i));
    setLoaded(true);
  }, [notice]);

  useEffect(() => {
    void load();
  }, [load]);

  async function onToggle(user: SeatUser, seatKey: SeatKey, assign: boolean) {
    setBusy(true);
    setSeatError(null);
    try {
      await (assign ? assignSeat(user.user_id, seatKey) : freeSeat(user.user_id, seatKey));
    } catch (err) {
      setSeatError(notice(err, SEAT_ERROR_CODES, "errors"));
    }
    await load(); // shows what is true now, also after a refusal
    await refresh(); // the seat may be the signed-in admin's own
    setBusy(false);
  }

  async function onFile(file: File) {
    setUploading(true);
    setOutcome(null);
    try {
      const accepted = await uploadLicence(file);
      setOutcome({ warnings: accepted.warnings });
      await load();
      await refresh();
    } catch (err) {
      setOutcome({ error: notice(err, UPLOAD_REFUSAL_CODES, "refusals").text });
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className="max-w-4xl space-y-6">
      <PageHeader title={t("title")} />
      {!loaded && (
        <Card className="p-6">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={5} />
        </Card>
      )}
      {loadErrors.map((e) => (
        <Notice key={e.text} notice={e} />
      ))}
      {licence && seats && <LicenceCards licence={licence} seats={seats} today={todayIso()} />}
      {licence && <LicenceSummary licence={licence} />}
      {seats && <SeatUsageTable seats={seats} />}
      {seatError && <Notice notice={{ ...seatError, signInAgain: false }} />}
      {seats && <SeatUserList seats={seats} busy={busy} onToggle={onToggle} />}
      {licence && <LicenceUpload busy={uploading} outcome={outcome} onFile={onFile} />}
      {licence && <LicenceHistory history={licence.history} />}
    </section>
  );
}
