"use client";

import { useEffect, useState } from "react";
import type { Pattern, PatternsResponse } from "@/lib/types";
import { durationMin, istHourDow } from "@/lib/format";
import styles from "./UsualPatternCard.module.css";

const MIN_SAMPLES = 3;

/** Pick the most-sampled pattern for the given IST hour, preferring train_type ALL. */
export function pickPatternForHour(patterns: Pattern[], hour: number): Pattern | null {
  const forHour = patterns.filter((p) => p.hour === hour);
  if (forHour.length === 0) return null;
  return forHour
    .slice()
    .sort((a, b) => {
      const at = a.train_type === "ALL" ? 1 : 0;
      const bt = b.train_type === "ALL" ? 1 : 0;
      if (at !== bt) return bt - at;
      return b.sample_n - a.sample_n;
    })[0];
}

export interface UsualPatternCardProps {
  patterns: PatternsResponse | null;
}

export function UsualPatternCard({ patterns }: UsualPatternCardProps) {
  // Compute IST hour on the client to avoid a hydration mismatch.
  const [hour, setHour] = useState<number | null>(null);
  useEffect(() => {
    setHour(istHourDow().hour);
  }, []);

  const hourLabel =
    hour == null ? "" : `${String(hour).padStart(2, "0")}:00–${String((hour + 1) % 24).padStart(2, "0")}:00`;

  const pattern = hour == null || !patterns ? null : pickPatternForHour(patterns.patterns, hour);
  const enough = pattern != null && pattern.sample_n >= MIN_SAMPLES;

  return (
    <section className={`card ${styles.card}`}>
      <div className={styles.topRow}>
        <p className="card-label">Usual pattern</p>
        {hour != null && <span className={styles.hour}>{hourLabel}</span>}
      </div>

      {enough && pattern ? (
        <PatternSummary pattern={pattern} />
      ) : (
        <p className={styles.learning}>
          {patterns
            ? "Learning the pattern for this hour — need more sensor data."
            : "Pattern history isn’t available right now."}
          {pattern != null && (
            <span className="faint"> ({pattern.sample_n} seen so far)</span>
          )}
        </p>
      )}
    </section>
  );
}

function PatternSummary({ pattern }: { pattern: Pattern }) {
  const perHour = pattern.closures_per_hour;
  const p50 = durationMin(pattern.p50_duration_s);
  const p90 = durationMin(pattern.p90_duration_s);
  return (
    <p className={styles.summary}>
      Usually closes{" "}
      {perHour != null ? (
        <>
          <strong>~{Math.round(perHour)}×/hr</strong> here
        </>
      ) : (
        <>a few times</>
      )}
      , <strong>~{p50} min</strong> each
      {p90 != null && p90 > (p50 ?? 0) && <span className="faint"> (up to {p90})</span>}
      <span className={styles.sample}> · from {pattern.sample_n} recorded closures</span>
    </p>
  );
}
