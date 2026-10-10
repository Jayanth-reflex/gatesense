// Mirror of apps/api/src/gatesense/schemas/api.py — keep in sync with the backend contract.
// Datetimes arrive as ISO-8601 strings (UTC); format for display in Asia/Kolkata.

export type Confidence = "HIGH" | "MEDIUM" | "LOW";
export type GateState = "OPEN" | "CLOSED" | "UNKNOWN";
export type StatusSource = "sensor" | "crowd" | "prediction" | "none";

export interface AppConfig {
  vapid_public_key: string | null;
  primary_gate_id: string;
  station_code: string;
  telegram_bot: string | null;
}

export interface ClosureWindow {
  gate_id: string;
  predicted_close: string;
  predicted_open: string;
  p90_open: string | null;
  duration_s: number;
  p90_duration_s: number | null;
  train_numbers: string[];
  train_names: string[];
  confidence: Confidence;
  merged_count: number;
}

export interface GateStatus {
  gate_id: string;
  state: GateState;
  confidence: Confidence;
  source: StatusSource;
  last_confirmed_at: string | null;
  sensor_online: boolean;
  detail: string | null;
  next_closure: ClosureWindow | null;
  as_of: string;
}

export interface Pattern {
  gate_id: string;
  hour: number;
  dow: number;
  closures_per_hour: number | null;
  p50_duration_s: number;
  p90_duration_s: number;
  sample_n: number;
  train_type: string;
}

export interface UnscheduledSlot {
  start_min: number;
  end_min: number;
  label: string | null;
  frequency: number | null;
}

export interface PatternsResponse {
  patterns: Pattern[];
  unscheduled: UnscheduledSlot[];
}

export interface CrowdReportResult {
  accepted: boolean;
  confirms_in_window: number;
  threshold: number;
  retry_after_s: number | null;
}

export interface WebPushSubscriptionPayload {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

export interface SubscribeBody {
  channel: "webpush";
  gate_id: string;
  subscription: WebPushSubscriptionPayload;
  quiet_hours_start?: number;
  quiet_hours_end?: number;
}
