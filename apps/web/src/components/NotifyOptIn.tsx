"use client";

import { useEffect, useState } from "react";
import { GATE_ID, subscribe } from "@/lib/api";
import { isIosSafari, isStandalone, pushSupported, urlBase64ToUint8Array } from "@/lib/push";
import { registerServiceWorker } from "@/lib/sw-register";
import type { AppConfig } from "@/lib/types";
import styles from "./NotifyOptIn.module.css";

type State = "idle" | "working" | "subscribed" | "denied" | "unsupported";

export interface NotifyOptInProps {
  config: AppConfig | null;
}

export function NotifyOptIn({ config }: NotifyOptInProps) {
  const [state, setState] = useState<State>("idle");
  const vapidKey =
    config?.vapid_public_key ?? process.env.NEXT_PUBLIC_VAPID_PUBLIC_KEY ?? null;
  const telegramBot = config?.telegram_bot ?? process.env.NEXT_PUBLIC_TELEGRAM_BOT ?? null;

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (Notification?.permission === "granted") setState("subscribed");
    else if (!pushSupported()) setState("unsupported");
  }, []);

  const iosNeedsInstall = isIosSafari() && !isStandalone();

  async function enable() {
    if (!vapidKey) {
      setState("unsupported");
      return;
    }
    setState("working");
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setState("denied");
        return;
      }
      const reg = (await registerServiceWorker()) ?? (await navigator.serviceWorker.ready);
      if (!reg) throw new Error("no service worker");
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(vapidKey) as BufferSource,
      });
      const json = sub.toJSON() as { endpoint?: string; keys?: { p256dh: string; auth: string } };
      if (!json.endpoint || !json.keys) throw new Error("bad subscription");
      await subscribe({
        channel: "webpush",
        gate_id: config?.primary_gate_id ?? GATE_ID,
        subscription: { endpoint: json.endpoint, keys: json.keys },
      });
      setState("subscribed");
    } catch {
      setState("idle");
    }
  }

  return (
    <section className={styles.card} aria-label="Alerts">
      <div className={styles.row}>
        <div>
          <h2 className={styles.heading}>Get a heads-up</h2>
          <p className={styles.sub}>Free alert a few minutes before the gate closes.</p>
        </div>
      </div>

      {state === "subscribed" ? (
        <p className={styles.ok}>🔔 Notifications on for this gate.</p>
      ) : iosNeedsInstall ? (
        <p className={styles.hint}>
          On iPhone: tap Share → <strong>Add to Home Screen</strong> first, then open
          GateSense from the icon to enable alerts.
        </p>
      ) : state === "unsupported" ? (
        <p className={styles.hint}>Push notifications aren’t available on this browser.</p>
      ) : (
        <button
          className={styles.btn}
          onClick={enable}
          disabled={state === "working"}
        >
          {state === "working" ? "Enabling…" : "🔔 Enable browser alerts"}
        </button>
      )}

      {state === "denied" && (
        <p className={styles.hint}>
          Notifications were blocked. Enable them in your browser’s site settings.
        </p>
      )}

      {telegramBot && (
        <a
          className={styles.telegram}
          href={`https://t.me/${telegramBot}`}
          target="_blank"
          rel="noreferrer"
        >
          Or get alerts on Telegram →
        </a>
      )}
    </section>
  );
}
