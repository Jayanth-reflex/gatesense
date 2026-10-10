#pragma once
// GateSense ESP32 firmware — compile-time configuration.
// Device-specific secrets live in secrets.h (copy from secrets.h.example).

// ── Identity ───────────────────────────────────────────────────────────────
#define GATE_ID       "LC-250"
#define STATION_CODE  "BMO"
#define FW_VERSION    "1.0.0"

// ── Pins ───────────────────────────────────────────────────────────────────
#define PIN_SDA       21    // MPU6050 I2C
#define PIN_SCL       22
#define PIN_SW420     27    // vibration sensor digital out
#define PIN_REED      26    // reed switch, INPUT_PULLUP, active-low when closed
#define PIN_LED        2    // onboard status LED

// ── Boom-angle thresholds (degrees of pitch) ───────────────────────────────
// Boom vertical (raised/open) ≈ 90°, horizontal (lowered/closed) ≈ 0°.
// Hysteresis pair prevents chatter around a single threshold.
#define PITCH_DOWN_DEG   30.0f   // below this => boom considered DOWN
#define PITCH_UP_DEG     60.0f   // above this => boom considered UP

// ── Debounce / timing ──────────────────────────────────────────────────────
#define STATE_HOLD_MS       3000UL   // angle must hold new state this long before flip
#define LOOP_INTERVAL_MS     500UL
#define VIB_WINDOW_MS       5000UL    // rolling window for vibration integration
#define VIB_MIN_PULSES         8      // signal edges within the window => train rumble
#define HEARTBEAT_MS       60000UL

// ── MQTT topics (printf templates: station, gate) ──────────────────────────
#define TOPIC_EVENT_FMT   "gatesense/%s/%s/event"
#define TOPIC_STATUS_FMT  "gatesense/%s/%s/status"

// ── Time ───────────────────────────────────────────────────────────────────
#define TZ_OFFSET_SEC     19800   // IST = UTC+5:30 (used only for local logging)
#define NTP_SERVER_1      "pool.ntp.org"
#define NTP_SERVER_2      "time.google.com"

// ── MQTT reconnect backoff ─────────────────────────────────────────────────
#define MQTT_BACKOFF_MIN_MS   1000UL
#define MQTT_BACKOFF_MAX_MS  60000UL
