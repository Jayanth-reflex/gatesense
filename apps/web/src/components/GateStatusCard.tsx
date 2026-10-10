import type { GateStatus, StatusSource } from "@/lib/types";
import { fmtTime } from "@/lib/format";
import { ConfidenceBadge } from "./ConfidenceBadge";
import styles from "./GateStatusCard.module.css";

const STATE_WORD = {
  OPEN: "OPEN",
  CLOSED: "CLOSED",
  UNKNOWN: "UNKNOWN",
} as const;

const SOURCE_LABEL: Record<StatusSource, string> = {
  sensor: "gate sensor",
  crowd: "people at the gate",
  prediction: "timetable prediction",
  none: "no signal yet",
};

export interface GateStatusCardProps {
  status: GateStatus | null;
  loading?: boolean;
}

export function GateStatusCard({ status, loading }: GateStatusCardProps) {
  if (!status) {
    return (
      <section className={`card ${styles.card}`} data-state="UNKNOWN" aria-busy={loading}>
        <p className="card-label">Gate right now</p>
        <div className={styles.state}>{loading ? "…" : "UNKNOWN"}</div>
        <p className="muted">{loading ? "Checking the gate…" : "No data available."}</p>
      </section>
    );
  }

  const { state, confidence, source, last_confirmed_at, sensor_online, detail } = status;

  return (
    <section className={`card ${styles.card}`} data-state={state}>
      <div className={styles.topRow}>
        <p className="card-label">Gate right now</p>
        <ConfidenceBadge level={confidence} source={source} />
      </div>

      <div className={styles.state} role="status" aria-live="polite">
        {STATE_WORD[state]}
      </div>

      {detail && <p className={styles.detail}>{detail}</p>}

      <div className={styles.meta}>
        <span className="tnum">
          {last_confirmed_at
            ? `Last confirmed ${fmtTime(last_confirmed_at)}`
            : "Not yet confirmed"}
        </span>
        <span className={styles.dotSep} aria-hidden="true">
          ·
        </span>
        <span>{SOURCE_LABEL[source]}</span>
      </div>

      {!sensor_online && (
        <div className={styles.sensorPill} title="The gate sensor hasn't checked in recently">
          <span className={styles.pillDot} aria-hidden="true" /> Sensor offline — using{" "}
          {source === "crowd" ? "crowd reports" : "predictions"}
        </div>
      )}
    </section>
  );
}
