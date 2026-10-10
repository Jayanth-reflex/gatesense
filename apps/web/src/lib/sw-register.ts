// Registers the service worker that powers offline caching and push notifications.

export async function registerServiceWorker(): Promise<ServiceWorkerRegistration | null> {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) {
    return null;
  }
  try {
    return await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  } catch (err) {
    // Non-fatal: the app still works online without the SW.
    console.warn("Service worker registration failed", err);
    return null;
  }
}
