"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { GATE_ID, getPatterns } from "@/lib/api";
import { fmtDuration, fmtMinOfDay } from "@/lib/format";
import type { PatternsResponse } from "@/lib/types";
import styles from "./patterns.module.css";

const DAY = "Mon Tue Wed Thu Fri Sat Sun".split(" ");

export default function PatternsPage() {
  const [data, setData] = useState<PatternsResponse | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    getPatterns(GATE_ID, controller.signal)
      .then(setData)
      .catch(() => setError(true));
    return () => controller.abort();
  }, []);

  // Roll up to one row per hour across all days (dow=7 = ALL, train_type=ALL).
  const byHour = new Map<number, { perHour: number; p50: number; p90: number; n: number }>();
  for (const p of data?.patterns ?? []) {
    if (p.train_type !== "ALL" || p.dow !== 7) continue;
    byHour.set(p.hour, {
      perHour: p.closures_per_hour ?? 0,
      p50: p.p50_duration_s,
      p90: p.p90_duration_s,
      n: p.sample_n,
    });
  }
  const hours = Array.from({ length: 24 }, (_, h) => h);
  const maxPerHour = Math.max(1, ...Array.from(byHour.values()).map((v) => v.perHour));
  const hasData = byHour.size > 0;

  return (
    <main className={styles.main}>
      <header className={styles.header}>
        <Link href="/" className={styles.back}>
          ← Live
        </Link>
        <h1 className={styles.title}>Usual patterns · {GATE_ID}</h1>
      </header>

      {error && <p className={styles.note}>Couldn’t load patterns.</p>}

      {!hasData ? (
        <p className={styles.note}>
          Not enough history yet. Patterns appear once the gate sensor (or crowd
          reports) have recorded closures over several days.
        </p>
      ) : (
        <>
          <section className={styles.card}>
            <h2 className={styles.h2}>Closures per hour</h2>
            <div className={styles.bars}>
              {hours.map((h) => {
                const v = byHour.get(h);
                const pct = v ? (v.perHour / maxPerHour) * 100 : 0;
                return (
                  <div key={h} className={styles.barCol} title={`${h}:00 — ${v?.perHour ?? 0}/hr`}>
                    <div className={styles.barTrack}>
                      <div className={styles.barFill} style={{ height: `${pct}%` }} />
                    </div>
                    {h % 3 === 0 && <span className={styles.barLabel}>{h}</span>}
                  </div>
                );
              })}
            </div>
            <p className={styles.axis}>Hour of day (IST)</p>
          </section>

          <section className={styles.card}>
            <h2 className={styles.h2}>Typical closure length</h2>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Hour</th>
                  <th>Per hr</th>
                  <th>Typical</th>
                  <th>Up to</th>
                  <th>Seen</th>
                </tr>
              </thead>
              <tbody>
                {hours
                  .filter((h) => byHour.has(h))
                  .map((h) => {
                    const v = byHour.get(h)!;
                    return (
                      <tr key={h}>
                        <td>{h}:00</td>
                        <td>{v.perHour}</td>
                        <td>{fmtDuration(v.p50)}</td>
                        <td>{fmtDuration(v.p90)}</td>
                        <td>{v.n}</td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </section>
        </>
      )}

      {(data?.unscheduled?.length ?? 0) > 0 && (
        <section className={styles.card}>
          <h2 className={styles.h2}>Unscheduled (freight) slots</h2>
          <p className={styles.note}>
            Recurring closures with no matching passenger train — likely goods,
            fuel or maintenance movements invisible to public timetables.
          </p>
          <ul className={styles.slots}>
            {data!.unscheduled.map((s, i) => (
              <li key={i}>
                <strong>
                  {fmtMinOfDay(s.start_min)}–{fmtMinOfDay(s.end_min)}
                </strong>
                {s.frequency != null && (
                  <span className={styles.freq}>
                    {s.frequency >= 1
                      ? `about ${Math.round(s.frequency * 10) / 10} a day`
                      : `about 1 day in ${Math.max(2, Math.round(1 / s.frequency))}`}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <p className={styles.footer}>
        Days of week: {DAY.join(" · ")}. Bands are P50 (typical) and P90 (worst
        case) from recorded closures.
      </p>
    </main>
  );
}
