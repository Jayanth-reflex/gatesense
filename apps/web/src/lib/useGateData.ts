"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { GATE_ID, getClosures, getConfig, getPatterns, getStatus } from "./api";
import type { AppConfig, ClosureWindow, GateStatus, PatternsResponse } from "./types";

const REFRESH_MS = 30_000;

export interface GateData {
  config: AppConfig | null;
  status: GateStatus | null;
  closures: ClosureWindow[] | null;
  patterns: PatternsResponse | null;
  error: boolean;
  lastUpdated: number | null;
  refresh: () => void;
}

/**
 * Polls status/closures/patterns every 30s for the target gate. Config is fetched
 * once. Failures are tolerated (stale data stays on screen); `error` flips true so
 * the UI can show an "offline / can't reach server" hint.
 */
export function useGateData(gateId: string = GATE_ID): GateData {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [status, setStatus] = useState<GateStatus | null>(null);
  const [closures, setClosures] = useState<ClosureWindow[] | null>(null);
  const [patterns, setPatterns] = useState<PatternsResponse | null>(null);
  const [error, setError] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const [tick, setTick] = useState(0);

  const mounted = useRef(true);

  const refresh = useCallback(() => setTick((t) => t + 1), []);

  // Config once (best-effort).
  useEffect(() => {
    let cancelled = false;
    getConfig()
      .then((c) => {
        if (!cancelled) setConfig(c);
      })
      .catch(() => {
        /* config is optional; page still works with env defaults */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();

    async function load() {
      try {
        const [s, c, p] = await Promise.all([
          getStatus(gateId, controller.signal),
          getClosures(gateId, "2h", controller.signal),
          getPatterns(gateId, controller.signal),
        ]);
        if (!mounted.current) return;
        setStatus(s);
        setClosures(c);
        setPatterns(p);
        setError(false);
        setLastUpdated(Date.now());
      } catch (err) {
        if ((err as Error)?.name === "AbortError") return;
        if (mounted.current) setError(true);
      }
    }

    load();
    const id = setInterval(load, REFRESH_MS);
    return () => {
      mounted.current = false;
      clearInterval(id);
      controller.abort();
    };
  }, [gateId, tick]);

  return { config, status, closures, patterns, error, lastUpdated, refresh };
}
