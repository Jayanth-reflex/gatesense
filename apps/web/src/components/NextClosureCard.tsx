"use client";

import { useEffect, useState } from "react";
import type { ClosureWindow } from "@/lib/types";
import { fmtCountdown, fmtDuration, fmtTime } from "@/lib/format";
import { ConfidenceBadge } from "./ConfidenceBadge";
import styles from "./NextClosureCard.module.css";

export interface NextClosureCardProps {
  window: ClosureWindow | null;
  /** Closure data has not arrived yet. */
  loading?: boolean;
  /** Closure data could not be loaded; absence of a window means nothing. */
  unavailable?: boolean;
}

export function NextClosureCard({ window: w, loading, unavailable }: NextClosureCardProps) {
  const [now, setNow] = useState<number>(() => Date.now());

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(id);
  }, []);

  if (!w) {
    return (
      <section className={`card ${styles.card}`}>
        <p className="card-label">Next closure</p>
        <p className={styles.none}>
          {loading
            ? "Checking upcoming trains…"
            : unavailable
              ? "Closure times aren’t available right now."
              : "No closures expected in the next couple of hours."}
        </p>
      </section>
    );
  }

  const closeMs = new Date(w.predicted_close).getTime();
  const openMs = new Date(w.predicted_open).getTime();
  const closing = now >= closeMs && now < openMs;

  const trains = w.train_numbers.map((num, i) => {
    const name = w.train_names[i];
    return name ? `${name} (${num})` : num;
  });

  return (
    <section className={`card ${styles.card}`}>
      <div className={styles.topRow}>
        <p className="card-label">Next closure</p>
        <ConfidenceBadge level={w.confidence} tooltip="Prediction confidence for this closure" />
      </div>

      <div className={styles.headline}>
        {closing ? "Closed now" : "Closes"}{" "}
        <span className={`${styles.time} tnum`}>~{fmtTime(w.predicted_close)}</span>
      </div>

      <p className={styles.sub}>
        for <strong>~{fmtDuration(w.duration_s)}</strong>
        {" · opens again "}
        <span className="tnum">~{fmtTime(w.predicted_open)}</span>
        {w.p90_open && (
          <span className="faint"> (up to ~{fmtTime(w.p90_open)})</span>
        )}
      </p>

      <div className={styles.countdown} data-closing={closing || undefined}>
        {closing ? "open again " : ""}
        {closing ? fmtCountdown(w.predicted_open, now) : fmtCountdown(w.predicted_close, now)}
      </div>

      {w.merged_count > 1 && (
        <div className={styles.backToBack}>
          {w.merged_count} trains back-to-back
        </div>
      )}

      {trains.length > 0 && (
        <p className={styles.trains}>{trains.join(" · ")}</p>
      )}
    </section>
  );
}
