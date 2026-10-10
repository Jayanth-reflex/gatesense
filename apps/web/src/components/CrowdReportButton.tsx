"use client";

import { useEffect, useState } from "react";
import { ApiError, GATE_ID, postReport } from "@/lib/api";
import { getDeviceId } from "@/lib/deviceId";
import styles from "./CrowdReportButton.module.css";

// Default self-imposed cooldown between reports from one device. The backend
// enforces its own rate limit and returns Retry-After on 429; this is just the
// optimistic client-side value used before/without a server signal.
const DEFAULT_COOLDOWN_S = 90;

type Event = "DOWN" | "UP";

export function CrowdReportButton() {
  const [busy, setBusy] = useState(false);
  const [cooldownEndsAt, setCooldownEndsAt] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (cooldownEndsAt == null) return;
    const id = setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t >= cooldownEndsAt) setCooldownEndsAt(null);
    }, 1000);
    return () => clearInterval(id);
  }, [cooldownEndsAt]);

  const remaining =
    cooldownEndsAt != null ? Math.max(0, Math.ceil((cooldownEndsAt - now) / 1000)) : 0;
  const disabled = busy || remaining > 0;

  async function report(event: Event) {
    if (disabled) return;
    setBusy(true);
    setError(null);
    // Optimistic: disable immediately and start the countdown before the round-trip.
    setCooldownEndsAt(Date.now() + DEFAULT_COOLDOWN_S * 1000);
    setMessage(event === "DOWN" ? "Marked closed — thanks!" : "Marked open — thanks!");
    try {
      const res = await postReport(GATE_ID, getDeviceId(), event);
      const others = Math.max(0, res.confirms_in_window - 1);
      setMessage(
        others > 0
          ? `Thanks — you and ${others} other${others === 1 ? "" : "s"} reported this`
          : "Thanks — you're the first to report this",
      );
    } catch (e) {
      if (e instanceof ApiError && e.status === 429) {
        const secs = e.retryAfterS && e.retryAfterS > 0 ? e.retryAfterS : DEFAULT_COOLDOWN_S;
        setCooldownEndsAt(Date.now() + secs * 1000);
        setMessage("You reported recently — thanks!");
      } else {
        setError("Couldn't send — check your connection and try again.");
        setCooldownEndsAt(null);
        setMessage(null);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={`card ${styles.card}`}>
      <p className="card-label">Standing at the gate?</p>

      <button
        type="button"
        className={styles.primary}
        onClick={() => report("DOWN")}
        disabled={disabled}
        aria-label="Report that the gate is closed right now"
      >
        <span aria-hidden="true">🚧</span> Gate is closed now
      </button>

      <button
        type="button"
        className={styles.secondary}
        onClick={() => report("UP")}
        disabled={disabled}
        aria-label="Report that the gate is open right now"
      >
        <span aria-hidden="true">✅</span> It&apos;s open
      </button>

      <div className={styles.status} role="status" aria-live="polite">
        {error ? (
          <span className={styles.error}>{error}</span>
        ) : remaining > 0 ? (
          <span>
            {message ? `${message} · ` : ""}
            <span className="tnum">report again in {remaining}s</span>
          </span>
        ) : (
          <span className="faint">Your report helps everyone waiting here.</span>
        )}
      </div>
    </section>
  );
}
