/**
 * Dates in both calendars, exactly as the backend's `app.notices.calendar.format_dual` writes
 * them: "3 Mar 2027 (24 Ramadan 1448)" / "3 مارس 2027م (24 رمضان 1448هـ)".
 *
 * Hijri is Umm al-Qura. The conversion uses the same month table as the backend (the
 * `hijridate` package), not `Intl.DateTimeFormat("…-u-ca-islamic-umalqura")`: ICU's Umm al-Qura
 * data differs from the official table by a day around many month starts (for example
 * 11 Aug 2029 is 1 Rabiʻ al-Akhir 1451 officially, 30 Rabiʻ al-Awwal in ICU), and the backend is
 * the source of truth. Month names are the backend's too (ICU writes "Rabiʻ II" for
 * "Rabiʻ al-Akhir"). Digits are always Latin. Like the backend, dates outside the table
 * (1924-08-01 to 2077-11-16) are an error.
 */

export type DualLocale = "en" | "ar";

// prettier-ignore
const GREGORIAN_EN = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
// prettier-ignore
const GREGORIAN_AR = [
  "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];
// prettier-ignore
const HIJRI_EN = [
  "Muharram", "Safar", "Rabiʻ al-Awwal", "Rabiʻ al-Akhir", "Jumada al-Ula",
  "Jumada al-Akhirah", "Rajab", "Shaʻban", "Ramadan", "Shawwal", "Dhu al-Qaʻdah",
  "Dhu al-Hijjah",
];
// prettier-ignore
const HIJRI_AR = [
  "محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة",
  "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
];

/** 1 Muharram 1343 = 1924-08-01, in days since 1970-01-01. */
const FIRST_DAY = -16589;
const FIRST_YEAR = 1343;
/**
 * Umm al-Qura month lengths from 1 Muharram 1343 to 30 Dhu al-Hijjah 1500, one digit per month
 * (length − 28; a few early months of the official table have 28 or 31 days). Generated from the
 * backend's `hijridate` table: month starts `Hijri(y, m, 1).to_gregorian()`.
 */
const MONTH_LENGTHS = [
  "212212220222112121212121212131202212112212211221112212212211",
  "212121221130212121222032121211212212212121112212212121212121",
  "212212122112121212212121212121212212112121221121212121212122",
  "221211211221222121121121212121212122212121212121212121212121",
  "212121212122212121202221212121212122212121212121212121212121",
  "212121212122212121221221212121212121212112121222121212112122",
  "121212121212212121221122212121211221121122212121211212122122",
  "212121212121121212121212212121212121212212112121212212211212",
  "121221212121212121212121212211212221221121212122112121212122",
  "122121212121212121212122212121221211212121212122112121212122",
  "212111212122212121211221212212112121212221211212121221212121",
  "212121221212121212121221221211212122121212112121222121211212",
  "122212121121122122212112112212212121212121212212121212121212",
  "212121211212212212121121212221212112121221221211211221222121",
  "121122122122112112122212121211212212212121211212212122121211",
  "212122212121121212212212121121222212112111222212211211122212",
  "212121121212212212112121212212122121121212212212112121221221",
  "211211222122121121122122122112121212122121212112122212121211",
  "212212212121121212212211212121212212121212121212212211212112",
  "212221121121212221212112121222121211212122122121121212122121",
  "212121212122121221121212122212112112122212211211212221212121",
  "121221221212112121221221212112121221221211212121222121121212",
  "122211212121122212121212112212122121211212122212121121122122",
  "212112112212221211211221221212121122121221212121212121212212",
  "121121221221212112121222121211211222212121121212212212112121",
  "212212121212112212212211211221212221121121221221212121121221",
  "212212112121221221211212121222121121121222122112112122122211",
  "211212212212121121212212122112121212122122121121212212212112",
  "112212221211211221221221121122121222112121212122121212112122",
  "122121211212122212121121212212212112121212212122112121212212",
  "211212112212221121121212221212112121222121211212122122112121",
  "212122121212121212121221221121121222",
].join("");

let monthStarts: number[] | undefined;

/** Day number (since 1970-01-01) of every month start, plus the day after the last month. */
function starts(): number[] {
  if (!monthStarts) {
    monthStarts = [FIRST_DAY];
    for (const digit of MONTH_LENGTHS) {
      monthStarts.push(monthStarts[monthStarts.length - 1] + 28 + Number(digit));
    }
  }
  return monthStarts;
}

type Ymd = { year: number; month: number; day: number };

/** Parses "YYYY-MM-DD" (a calendar date, no time zone); throws for anything else. */
export function parseIsoDate(isoDate: string): Ymd {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  if (!m) throw new RangeError(`Not an ISO date: ${isoDate}`);
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const d = new Date(Date.UTC(year, month - 1, day));
  if (d.getUTCFullYear() !== year || d.getUTCMonth() !== month - 1 || d.getUTCDate() !== day) {
    throw new RangeError(`No such date: ${isoDate}`);
  }
  return { year, month, day };
}

/** The Umm al-Qura date of a Gregorian calendar date ("YYYY-MM-DD"). */
export function toHijri(isoDate: string): Ymd {
  const { year, month, day } = parseIsoDate(isoDate);
  const n = Date.UTC(year, month - 1, day) / 86_400_000;
  const s = starts();
  if (n < s[0] || n >= s[s.length - 1]) {
    throw new RangeError(`${isoDate} is outside the supported Umm al-Qura range`);
  }
  let lo = 0;
  let hi = s.length - 2; // index of the last month
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (s[mid] <= n) lo = mid;
    else hi = mid - 1;
  }
  return { year: FIRST_YEAR + Math.floor(lo / 12), month: (lo % 12) + 1, day: n - s[lo] + 1 };
}

/** "3 Mar 2027 (24 Ramadan 1448)" in English, "3 مارس 2027م (24 رمضان 1448هـ)" in Arabic. */
export function formatDual(isoDate: string, locale: DualLocale): string {
  const g = parseIsoDate(isoDate);
  const h = toHijri(isoDate);
  if (locale === "ar") {
    return (
      `${g.day} ${GREGORIAN_AR[g.month - 1]} ${g.year}م ` +
      `(${h.day} ${HIJRI_AR[h.month - 1]} ${h.year}هـ)`
    );
  }
  return `${g.day} ${GREGORIAN_EN[g.month - 1]} ${g.year} (${h.day} ${HIJRI_EN[h.month - 1]} ${h.year})`;
}

/** "6 Jumada al-Akhirah" in English, "6 جمادى الآخرة" in Arabic: the Hijri day and month only. */
export function formatHijriDayMonth(isoDate: string, locale: DualLocale): string {
  const h = toHijri(isoDate);
  return `${h.day} ${(locale === "ar" ? HIJRI_AR : HIJRI_EN)[h.month - 1]}`;
}

/** A timestamp's calendar day where the user is, in both calendars. */
export function formatDualTimestamp(timestamp: string, locale: DualLocale): string {
  const d = new Date(timestamp);
  if (Number.isNaN(d.getTime())) throw new RangeError(`Not a timestamp: ${timestamp}`);
  const pad = (n: number) => String(n).padStart(2, "0");
  return formatDual(`${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, locale);
}

/**
 * A timestamp's day (both calendars) and time ("HH:MM", 24-hour, Latin digits) in `timeZone`,
 * an IANA zone such as the tenant's "Asia/Riyadh".
 */
export function formatDualDateTimeInZone(
  timestamp: string,
  locale: DualLocale,
  timeZone: string,
): string {
  const d = new Date(timestamp);
  if (Number.isNaN(d.getTime())) throw new RangeError(`Not a timestamp: ${timestamp}`);
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(d)
      .map((p) => [p.type, p.value]),
  );
  const day = formatDual(`${parts.year}-${parts.month}-${parts.day}`, locale);
  return `${day} ${parts.hour}:${parts.minute}`;
}
