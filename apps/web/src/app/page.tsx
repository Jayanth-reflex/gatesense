"use client";

import Link from "next/link";
import { useGateData } from "@/lib/useGateData";
import { GATE_ID } from "@/lib/api";
import { fmtTime } from "@/lib/format";
import { GateStatusCard } from "@/components/GateStatusCard";
import { NextClosureCard } from "@/components/NextClosureCard";
import { UsualPatternCard } from "@/components/UsualPatternCard";
import { CrowdReportButton } from "@/components/CrowdReportButton";
import { NotifyOptIn } from "@/components/NotifyOptIn";
import { InstallPrompt } from "@/components/InstallPrompt";
import { AdSlot } from "@/components/AdSlot";
import styles from "./page.module.css";

export default function Home() {
  const { config, status, closures, patterns, error, lastUpdated } = useGateData();
  const nextClosure = status?.next_closure ?? closures?.[0] ?? null;
  const gateId = config?.primary_gate_id ?? GATE_ID;

  return (
    <main className={styles.main}>
      <header className={styles.header}>
        <div className={styles.brand}>
          <span className={styles.mark} aria-hidden>
            ⛒
          </span>
          <div>
            <h1 className={styles.title}>GateSense</h1>
            <p className={styles.subtitle}>Bolarum · {gateId}</p>
          </div>
        </div>
        <Link href="/patterns" className={styles.patternsLink}>
          Patterns →
        </Link>
      </header>

      <InstallPrompt />

      {error && !status && (
        <div className={styles.offline} role="status">
          Can’t reach the server. Showing last known info when available.
        </div>
      )}

      <GateStatusCard status={status} loading={!status && !error} />
      <NextClosureCard
        window={nextClosure}
        loading={closures === null && !error}
        unavailable={closures === null && error}
      />
      <UsualPatternCard patterns={patterns} />

      <CrowdReportButton />
      <NotifyOptIn config={config} />

      <AdSlot />

      <footer className={styles.footer}>
        {lastUpdated && (
          <span>Updated {fmtTime(new Date(lastUpdated))} IST</span>
        )}
        <span className={styles.disclaimer}>
          Predictions are best-effort. Freight and maintenance trains may close the
          gate without warning.
        </span>
      </footer>
    </main>
  );
}
