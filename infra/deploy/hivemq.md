# MQTT on HiveMQ Cloud (free serverless)

Sensors publish gate events over MQTT; the API subscribes. HiveMQ Cloud's free
serverless tier gives a TLS broker with up to 100 device connections — plenty for a
handful of gates.

## Setup

1. Create a free **Serverless** cluster; note the host (e.g.
   `xxxx.s1.eu.hivemq.cloud`) and port `8883` (TLS).
2. Under **Access Management**, create a username/password credential for the
   backend subscriber, and one per device (or share one for a small fleet).

## Backend config

```
MQTT_HOST=xxxx.s1.eu.hivemq.cloud
MQTT_PORT=8883
MQTT_USER=gatesense-backend
MQTT_PASSWORD=...
```

The subscriber (`gatesense.mqtt.subscriber`) turns TLS on by itself when
`MQTT_PORT=8883`, verifying the broker against the system CA bundle. Nothing else
to configure.

Broker credentials only control who may connect. Each sensor is authenticated
separately by its own token (`make mint-token DEVICE=...`), carried in every
event; events from a device without a minted token are dropped. Keep
`MQTT_ALLOW_UNREGISTERED=false` on any broker other people can reach.

## Device config

**ESP32** — in `firmware/esp32/include/secrets.h` set `MQTT_HOST`, `MQTT_PORT 8883`,
`MQTT_USER`/`MQTT_PASSWORD`, and paste the broker's root CA into `MQTT_ROOT_CA`
(HiveMQ Cloud chains to ISRG Root X1). With port 8883 the firmware uses
`WiFiClientSecure` and refuses to connect unverified unless you explicitly set
`MQTT_TLS_INSECURE 1`, which exposes the device token to anyone on the path.

**Phone-CV** does not use MQTT at all: it POSTs to `https://<api>/webhook/sensor`.

## Scaling past the free cap

The free tier caps at **100 concurrent connections**. If you exceed it (many gates
+ many devices), self-host Mosquitto on the VPS (see [vps.md](vps.md)) — the app's
MQTT client config is identical, only the host/credentials change.
