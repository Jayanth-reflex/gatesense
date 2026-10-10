// Stable anonymous device identifier for crowd reports and rate-limiting.
// Persisted in localStorage; UUID (36 chars) satisfies the backend 8..64 length bound.

const KEY = "gatesense.deviceId";

function randomId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  // Fallback for older engines: 32 hex chars.
  return Array.from({ length: 32 }, () =>
    Math.floor(Math.random() * 16).toString(16),
  ).join("");
}

export function getDeviceId(): string {
  if (typeof window === "undefined") return "server-no-device";
  try {
    let id = window.localStorage.getItem(KEY);
    if (!id || id.length < 8) {
      id = randomId();
      window.localStorage.setItem(KEY, id);
    }
    return id;
  } catch {
    // localStorage blocked (private mode): ephemeral per-session id.
    return randomId();
  }
}
