// GateSense ESP32 gate-boom sensor (milestone M8).
//
// Senses the level-crossing boom angle (MPU6050) and approaching-train vibration
// (SW-420), and publishes DOWN / UP / TRAIN_PASS events plus a periodic heartbeat
// to MQTT. Events carry the shared GateEventIn shape the backend accepts on both
// the MQTT topic and the /webhook/sensor endpoint.
//
// Transmits events only — never video or continuous telemetry — per claude.md §6.

#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <WiFiManager.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ArduinoOTA.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <time.h>

#include "config.h"
#include "secrets.h"

// ── Globals ─────────────────────────────────────────────────────────────────
Adafruit_MPU6050 mpu;
// Managed brokers (HiveMQ Cloud) only accept TLS, on 8883.
#define MQTT_USE_TLS (MQTT_PORT == 8883)
#if MQTT_USE_TLS
WiFiClientSecure net;
#else
WiFiClient net;
#endif
PubSubClient mqtt(net);
bool mqttUsable = true;              // false when TLS is required but unconfigured

char topicEvent[64];
char topicStatus[64];

bool gateDown = false;               // debounced boom state
bool trainPassLatched = false;       // one TRAIN_PASS per closure
unsigned long stateCandidateSince = 0;
bool candidateDown = false;
unsigned long lastLoop = 0;
unsigned long lastHeartbeat = 0;
unsigned long vibWindowStart = 0;
// Counted in an ISR: the SW-420 output chatters far faster than the 500 ms loop
// could sample it.
volatile uint16_t vibPulses = 0;
unsigned long mqttBackoff = MQTT_BACKOFF_MIN_MS;
unsigned long lastMqttAttempt = 0;

// Last event we failed to publish (buffered across a reconnect).
bool haveBufferedEvent = false;
char bufferedPayload[256];

// ── Helpers ─────────────────────────────────────────────────────────────────
void IRAM_ATTR onVibration() { vibPulses++; }

void blinkSOS() {
  // ... --- ...  as a permanent-failure signal.
  const int seq[] = {1, 1, 1, 3, 3, 3, 1, 1, 1};
  for (int i = 0; i < 9; i++) {
    digitalWrite(PIN_LED, HIGH);
    delay(seq[i] == 1 ? 150 : 450);
    digitalWrite(PIN_LED, LOW);
    delay(150);
  }
  delay(700);
}

bool isoTimestamp(char *buf, size_t n) {
  // UTC ISO-8601 with trailing Z. Requires NTP sync; returns false until synced.
  time_t now = time(nullptr);
  if (now < 1700000000) return false;  // not yet synced (before ~2023)
  struct tm tm_utc;
  gmtime_r(&now, &tm_utc);
  strftime(buf, n, "%Y-%m-%dT%H:%M:%SZ", &tm_utc);
  return true;
}

float readPitchDeg() {
  sensors_event_t a, g, temp;
  mpu.getEvent(&a, &g, &temp);
  // Pitch from the accelerometer gravity vector. atan2(x, z): ~90° when the boom
  // (aligned with the device X axis) points up, ~0° when horizontal.
  float pitch = atan2f(fabsf(a.acceleration.x),
                       fabsf(a.acceleration.z)) * 180.0f / PI;
  return pitch;
}

void publishEvent(const char *event, float confidence) {
  char ts[32];
  if (!isoTimestamp(ts, sizeof(ts))) {
    Serial.println(F("[event] skipped: no NTP time yet"));
    return;
  }
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["gate_id"] = GATE_ID;
  doc["event"] = event;
  doc["ts"] = ts;
  doc["confidence"] = confidence;
  doc["battery_pct"] = nullptr;
  doc["token"] = DEVICE_TOKEN;

  char payload[256];
  size_t len = serializeJson(doc, payload, sizeof(payload));

  if (mqtt.connected() && mqtt.publish(topicEvent, payload, false)) {
    Serial.printf("[event] %s\n", payload);
    haveBufferedEvent = false;
  } else {
    // Buffer the most recent event to retry on reconnect (PubSubClient is QoS 0).
    memcpy(bufferedPayload, payload, len + 1);
    haveBufferedEvent = true;
    Serial.printf("[event] buffered (mqtt down): %s\n", payload);
  }
}

void publishHeartbeat() {
  char ts[32];
  if (!isoTimestamp(ts, sizeof(ts))) return;
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["gate_id"] = GATE_ID;
  doc["ts"] = ts;
  doc["battery_pct"] = nullptr;
  doc["fw_version"] = FW_VERSION;
  char payload[192];
  serializeJson(doc, payload, sizeof(payload));
  mqtt.publish(topicStatus, payload, true);  // retained
}

void ensureMqtt() {
  if (!mqttUsable || mqtt.connected()) return;
  unsigned long nowMs = millis();
  if (nowMs - lastMqttAttempt < mqttBackoff) return;
  lastMqttAttempt = nowMs;

  Serial.print(F("[mqtt] connecting... "));
  bool ok = strlen(MQTT_USER) > 0
                ? mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASSWORD)
                : mqtt.connect(DEVICE_ID);
  if (ok) {
    Serial.println(F("connected"));
    mqttBackoff = MQTT_BACKOFF_MIN_MS;
    publishHeartbeat();
    if (haveBufferedEvent) {
      if (mqtt.publish(topicEvent, bufferedPayload, false)) haveBufferedEvent = false;
    }
  } else {
    Serial.printf("failed rc=%d, backoff=%lums\n", mqtt.state(), mqttBackoff);
    mqttBackoff = min(mqttBackoff * 2, MQTT_BACKOFF_MAX_MS);
  }
}

// ── Setup ───────────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_SW420, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_SW420), onVibration, CHANGE);
  pinMode(PIN_REED, INPUT_PULLUP);

  Wire.begin(PIN_SDA, PIN_SCL);
  int tries = 0;
  while (!mpu.begin()) {
    Serial.println(F("[mpu] not found, retrying..."));
    blinkSOS();
    if (++tries > 10) {
      // Nothing useful can run without the boom sensor, and WiFi/OTA are not up
      // yet; a reboot clears a wedged I2C bus, which is the usual cause.
      Serial.println(F("[mpu] still missing after 10 tries — restarting"));
      ESP.restart();
    }
  }
  mpu.setAccelerometerRange(MPU6050_RANGE_4_G);
  mpu.setFilterBandwidth(MPU6050_BAND_21_HZ);

  snprintf(topicEvent, sizeof(topicEvent), TOPIC_EVENT_FMT, STATION_CODE, GATE_ID);
  snprintf(topicStatus, sizeof(topicStatus), TOPIC_STATUS_FMT, STATION_CODE, GATE_ID);

  // WiFiManager: opens the "GateSense-Setup" AP portal if no stored creds.
  WiFiManager wm;
  wm.setConfigPortalTimeout(180);
  if (!wm.autoConnect("GateSense-Setup")) {
    Serial.println(F("[wifi] portal timed out; restarting"));
    ESP.restart();
  }
  Serial.printf("[wifi] connected: %s\n", WiFi.localIP().toString().c_str());

  configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);  // UTC; we format Z timestamps

#if MQTT_USE_TLS
  if (strlen(MQTT_ROOT_CA) > 0) {
    net.setCACert(MQTT_ROOT_CA);
  } else if (MQTT_TLS_INSECURE) {
    Serial.println(F("[mqtt] WARNING: broker certificate is NOT verified"));
    net.setInsecure();
  } else {
    // Connecting unverified would hand the device token to anyone on the path.
    Serial.println(F("[mqtt] TLS broker but MQTT_ROOT_CA is empty — not connecting"));
    mqttUsable = false;
  }
#endif
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setKeepAlive(15);
  mqtt.setBufferSize(512);

  ArduinoOTA.setHostname(DEVICE_ID);
  ArduinoOTA.begin();

  // Initialise gate state from the current angle so we don't emit a spurious
  // event on the first real reading.
  gateDown = readPitchDeg() < PITCH_DOWN_DEG;
  candidateDown = gateDown;
  Serial.printf("[init] gate starts %s\n", gateDown ? "DOWN" : "UP");
}

// ── Loop ────────────────────────────────────────────────────────────────────
void loop() {
  ArduinoOTA.handle();
  ensureMqtt();
  mqtt.loop();

  unsigned long nowMs = millis();
  if (nowMs - lastLoop < LOOP_INTERVAL_MS) return;
  lastLoop = nowMs;

  // ── Boom angle → debounced state ──
  float pitch = readPitchDeg();
  bool reedClosed = digitalRead(PIN_REED) == LOW;  // active-low
  bool rawDown;
  float confidence = 0.95f;
  if (reedClosed) {
    rawDown = true;         // reed is a hard contact: trust it over the angle
    confidence = 0.99f;
  } else if (pitch < PITCH_DOWN_DEG) {
    rawDown = true;
  } else if (pitch > PITCH_UP_DEG) {
    rawDown = false;
  } else {
    rawDown = gateDown;     // hysteresis band: hold previous state
  }

  if (rawDown != candidateDown) {
    candidateDown = rawDown;
    stateCandidateSince = nowMs;
  }
  if (candidateDown != gateDown && (nowMs - stateCandidateSince) >= STATE_HOLD_MS) {
    gateDown = candidateDown;
    publishEvent(gateDown ? "DOWN" : "UP", confidence);
    if (!gateDown) trainPassLatched = false;  // reset latch when the gate reopens
    digitalWrite(PIN_LED, gateDown ? HIGH : LOW);
  }

  // ── Vibration → TRAIN_PASS (only while the gate is down, once per closure) ──
  if (nowMs - vibWindowStart >= VIB_WINDOW_MS) {
    noInterrupts();
    uint16_t pulses = vibPulses;
    vibPulses = 0;
    interrupts();
    if (gateDown && !trainPassLatched && pulses >= VIB_MIN_PULSES) {
      publishEvent("TRAIN_PASS", 0.9f);
      trainPassLatched = true;
    }
    vibWindowStart = nowMs;
  }

  // ── Heartbeat ──
  if (nowMs - lastHeartbeat >= HEARTBEAT_MS) {
    lastHeartbeat = nowMs;
    publishHeartbeat();
  }
}
