# GateSense ESP32 gate-boom sensor

Ground-truth sensor for one level-crossing boom. Detects when the gate goes
**down / up** (MPU6050 boom angle) and when a **train passes** (SW-420 vibration),
and publishes those events over MQTT. This is the single highest-confidence signal
in GateSense and the **only** way to see freight, fuel and maintenance trains that
appear in no public timetable (see [`../../claude.md`](../../claude.md) §6).

## Bill of materials

See `claude.md` §6 for the full table (~₹2,000–3,500). Core parts:

| Part | Purpose | Pin |
|------|---------|-----|
| ESP32 DevKit | MCU + WiFi | — |
| MPU6050 | boom angle (down/up) | SDA 21 / SCL 22 |
| SW-420 | approaching-train vibration | GPIO 27 |
| Reed switch + magnet | confirms boom closed (active-low) | GPIO 26 |
| 2× 18650 + TP4056 + 6V solar | off-grid power | — |
| IP65 enclosure | weatherproofing | — |

## Wiring

- **MPU6050** mounts *on the boom arm* so its X axis runs along the arm: ~90° pitch
  when the boom is raised, ~0° when lowered. I2C to SDA 21 / SCL 22, VCC 3V3, GND.
- **SW-420** mounts near the rail (senses the approaching train's rumble). DO → GPIO 27.
- **Reed switch** (optional but recommended) at the boom's fully-lowered rest
  position with the magnet on the boom; wired GPIO 26 → GND, using the internal
  pull-up (reads LOW when closed). The reed overrides the angle when they disagree.

## Flash

```bash
cp include/secrets.h.example include/secrets.h   # then edit real values
pio run                 # compile
pio run -t upload       # flash over USB
pio device monitor      # 115200 baud
```

## Provisioning (WiFi)

On first boot with no stored credentials the device opens a captive-portal WiFi
AP named **`GateSense-Setup`**. Connect to it with a phone, choose your network and
enter the password; the ESP32 stores it in NVS and reconnects automatically after.
The `WIFI_SSID`/`WIFI_PASSWORD` in `secrets.h` are only a fallback.

## Minting the device token

Each device authenticates with a token whose sha256 hash is stored server-side:

```bash
cd ../../apps/api
uv run python -m gatesense.scripts.mint_device_token \
    --device-id esp32-lc250-01 --gate-id LC-250
```

Copy the printed raw token into `DEVICE_TOKEN` in `secrets.h`. It is sent as the
`token` field in every event payload. The backend drops events whose token does
not match, events from devices that were never minted a token, and events for a
gate other than the one the device was minted for.

## TLS brokers

With `MQTT_PORT 8883` (HiveMQ Cloud and most hosted brokers) the firmware
connects over TLS. Paste the broker's root CA into `MQTT_ROOT_CA` in `secrets.h`;
without it the device refuses to connect rather than send its token over an
unverified link. `MQTT_TLS_INSECURE 1` disables verification for bench testing.

## Calibration

1. Flash, open the serial monitor.
2. Watch the reported pitch with the boom **up** and **down** (add a temporary
   `Serial.println(readPitchDeg())` if needed).
3. Set `PITCH_DOWN_DEG` / `PITCH_UP_DEG` in `config.h` to a clean hysteresis pair
   between the two observed angles (defaults 30° / 60° suit a typical boom).
4. Tune `VIB_MIN_PULSES` (signal edges counted per 5 s window, via interrupt) so
   a passing train reliably crosses the threshold but road traffic does not.

## MQTT topics & payloads

Event → `gatesense/BMO/LC-250/event`:

```json
{"device_id":"esp32-lc250-01","gate_id":"LC-250","event":"DOWN",
 "ts":"2026-07-15T08:35:12Z","confidence":0.95,"battery_pct":null,
 "token":"<raw-token>"}
```

Retained heartbeat → `gatesense/BMO/LC-250/status`:

```json
{"device_id":"esp32-lc250-01","gate_id":"LC-250",
 "ts":"2026-07-15T08:36:00Z","battery_pct":null,"fw_version":"1.0.0"}
```

`event` is `DOWN` | `UP` | `TRAIN_PASS`. Timestamps are UTC ISO-8601 with `Z`.
The backend also derives `gate_lead_s` from the `DOWN`→`TRAIN_PASS` gap over time.

## OTA updates

After the first USB flash the device advertises ArduinoOTA under its `DEVICE_ID`;
subsequent builds can be pushed wirelessly (`pio run -t upload --upload-port <ip>`).
OTA is not password-protected, so keep the device on a WiFi network you control.

## Privacy & legal

Mount only on **your own property**. Do not attach anything to railway
infrastructure — trespass on railway land is penalised under the Railways Act §147.
The device transmits **events only**, never audio or video.
