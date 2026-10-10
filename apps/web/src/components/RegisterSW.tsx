"use client";

import { useEffect } from "react";
import { registerServiceWorker } from "@/lib/sw-register";

/** Registers the service worker once on the client (no visible UI). */
export function RegisterSW() {
  useEffect(() => {
    registerServiceWorker();
  }, []);
  return null;
}
