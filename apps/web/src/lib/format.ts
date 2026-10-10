// All backend timestamps are UTC ISO strings. Users stand at a gate in Hyderabad,
// so every wall-clock time is rendered in Asia/Kolkata regardless of device timezone.

export const IST = "Asia/Kolkata";

function toDate(value: string | Date | null | undefined): Date | null {
  if (value == null) return null;
  const d = value instanceof Date ? value : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "14:05" in IST 24h, or "--:--" if unknown. */
export function fmtTime(value: string | Date | null | undefined): string {
  const d = toDate(value);
  if (!d) return "--:--";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: IST,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

/** Seconds -> "12 min" (min 1 min). Rounds to nearest minute. */
export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const mins = Math.max(1, Math.round(seconds / 60));
  return `${mins} min`;
}

/** Whole-minute count for compact rendering, min 1. */
export function durationMin(seconds: number | null | undefined): number | null {
  if (seconds == null || !Number.isFinite(seconds)) return null;
  return Math.max(1, Math.round(seconds / 60));
}

/**
 * Relative countdown from `now` to `target`.
 * Returns "in 23 min", "in 1 h 5 min", "any moment", or "now" for past targets.
 */
export function fmtCountdown(
  target: string | Date | null | undefined,
  now: number = Date.now(),
): string {
  const d = toDate(target);
  if (!d) return "";
  const diffMs = d.getTime() - now;
  if (diffMs <= 0) return "now";
  const totalMin = Math.ceil(diffMs / 60000);
  if (totalMin <= 1) return "in ~1 min";
  if (totalMin < 60) return `in ${totalMin} min`;
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return m === 0 ? `in ${h} h` : `in ${h} h ${m} min`;
}

/** IST hour-of-day and day-of-week for the given instant (weekday: 0=Sun..6=Sat). */
export function istHourDow(now: Date = new Date()): { hour: number; dow: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: IST,
    hour: "numeric",
    hour12: false,
    weekday: "short",
  }).formatToParts(now);
  const hourStr = parts.find((p) => p.type === "hour")?.value ?? "0";
  let hour = parseInt(hourStr, 10);
  if (hour === 24) hour = 0; // en-US can yield "24" at midnight
  const wdStr = parts.find((p) => p.type === "weekday")?.value ?? "Sun";
  const map: Record<string, number> = {
    Sun: 0,
    Mon: 1,
    Tue: 2,
    Wed: 3,
    Thu: 4,
    Fri: 5,
    Sat: 6,
  };
  return { hour, dow: map[wdStr] ?? 0 };
}

/** Minutes-past-midnight (IST) -> "HH:MM". Used for unscheduled/freight slots. */
export function fmtMinOfDay(min: number): string {
  const m = ((min % 1440) + 1440) % 1440;
  const h = Math.floor(m / 60);
  const mm = m % 60;
  return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}
