import type { Confidence, StatusSource } from "@/lib/types";
import styles from "./ConfidenceBadge.module.css";

const LABEL: Record<Confidence, string> = {
  HIGH: "HIGH",
  MEDIUM: "MEDIUM",
  LOW: "LOW",
};

/** Human tooltip explaining WHY we have this confidence, from the status source. */
export function confidenceTooltip(
  confidence: Confidence,
  source?: StatusSource,
  crowdCount?: number,
): string {
  if (source === "sensor") return "Confirmed by the gate sensor";
  if (source === "crowd") {
    const n = crowdCount ?? 0;
    return n > 0
      ? `${n} ${n === 1 ? "person" : "people"} reported this`
      : "Reported by people at the gate";
  }
  if (source === "prediction") return "Predicted from the train timetable";
  if (confidence === "LOW") return "Best guess — no recent confirmation";
  return "Confidence in the current reading";
}

export interface ConfidenceBadgeProps {
  level: Confidence;
  source?: StatusSource;
  crowdCount?: number;
  tooltip?: string;
}

export function ConfidenceBadge({ level, source, crowdCount, tooltip }: ConfidenceBadgeProps) {
  const title = tooltip ?? confidenceTooltip(level, source, crowdCount);
  return (
    <span
      className={styles.badge}
      data-level={level}
      title={title}
      aria-label={`Confidence ${LABEL[level]}. ${title}`}
    >
      <span className={styles.dot} aria-hidden="true" />
      {LABEL[level]}
    </span>
  );
}
