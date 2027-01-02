"""Browser push alerts."""

import asyncio
import base64
import json
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid

from .feed import IST
from .gate import OPEN_KINDS, Closure, Report
from .store import Store

log = logging.getLogger(__name__)
NOTICE_S = 600
WAIT_LIMIT_S = 7200
PUSH_HOSTS = ("fcm.googleapis.com", "web.push.apple.com",
              ".push.services.mozilla.com", ".notify.windows.com")

TEXT = {
    "en": {"soon": "Gate likely to shut around {t}", "until": "Until about {t}. {trains}",
           "open": "Gate reported open", "passed": "Gate should be open now",
           "passed_body": "The train is expected to have passed. Not confirmed."},
    "te": {"soon": "{t} సమయంలో గేటు మూసే అవకాశం ఉంది", "until": "సుమారు {t} వరకు. {trains}",
           "open": "గేటు తెరిచి ఉందని తెలిపారు", "passed": "ఇప్పుడు గేటు తెరిచి ఉండాలి",
           "passed_body": "రైలు వెళ్లిపోయి ఉండాలి. ఇంకా నిర్ధారణ కాలేదు."},
    "hi": {"soon": "फाटक लगभग {t} बजे बंद हो सकता है", "until": "लगभग {t} बजे तक। {trains}",
           "open": "फाटक खुला होने की सूचना मिली", "passed": "अब फाटक खुला होना चाहिए",
           "passed_body": "ट्रेन निकल चुकी होगी। पुष्टि नहीं हुई है।"},
}


def allowed_endpoint(url: str) -> bool:
    """Only real push services, so the server cannot be pointed at other addresses."""
    u = urlparse(url)
    host = u.hostname or ""
    return u.scheme == "https" and any(host.endswith(h) if h[0] == "." else host == h for h in PUSH_HOSTS)


def load_key(path: Path) -> Vapid:
    if not path.exists():
        key = Vapid()
        key.generate_keys()
        key.save_key(str(path))
        path.chmod(0o600)
    return Vapid.from_file(str(path))


def public_key(key: Vapid) -> str:
    raw = key.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _clock(ts: int) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%I:%M %p").lstrip("0")


def in_hours(sub: dict, now: int) -> bool:
    t = datetime.fromtimestamp(now, IST)
    return str(t.weekday()) in sub["days"] and sub["from_min"] <= t.hour * 60 + t.minute < sub["to_min"]


def due(sub: dict, now: int, closures: list[Closure], reports: list[Report]) -> list[tuple[dict, str, object]]:
    """Messages to send now, each with the subscription column and value that marks it sent."""
    text = TEXT[sub["lang"]]
    out = []
    coming = next((c for c in closures if 0 < c.shut - now <= NOTICE_S), None)
    if coming and in_hours(sub, now):
        ids = {f"{t.number}@{t.sched}" for t in coming.trains}
        # Joined closures can gain or lose a train between polls; any shared train is the same closure.
        if not ids & set(sub["alerted"].split(",")):
            names = ", ".join(t.name for t in coming.trains)
            out.append(({"title": text["soon"].format(t=_clock(coming.shut)),
                         "body": text["until"].format(t=_clock(coming.open), trains=names)},
                        "alerted", ",".join(sorted(ids))))
    since = sub["waiting_since"]
    if since:
        if any(r.at > since and r.kind in OPEN_KINDS for r in reports):
            out.append(({"title": text["open"], "body": ""}, "waiting_since", None))
        elif any(since < c.open <= now for c in closures):
            out.append(({"title": text["passed"], "body": text["passed_body"]}, "waiting_since", None))
    return out


async def send_due(store: Store, key: Vapid, contact: str, now: int, closures: list[Closure]) -> None:
    from pywebpush import WebPushException, webpush  # slow to load, and the hosted site never sends

    reports = store.reports_since(now - WAIT_LIMIT_S)
    for sub in store.subscriptions():
        if sub["waiting_since"] and now - sub["waiting_since"] > WAIT_LIMIT_S:
            store.update_subscription(sub["endpoint"], "waiting_since", None)
            sub["waiting_since"] = None
        for message, column, value in due(sub, now, closures, reports):
            info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
            try:
                await asyncio.to_thread(webpush, info, json.dumps(message), vapid_private_key=key,
                                        vapid_claims={"sub": contact}, ttl=NOTICE_S, timeout=10)
            except WebPushException as e:
                code = e.response.status_code if e.response is not None else 500
                if code in (404, 410):
                    store.unsubscribe(sub["endpoint"])  # the browser dropped it
                    break
                log.warning("push failed: %s", e)
                if code >= 500:
                    continue  # try again next round
            except OSError as e:
                log.warning("push failed: %s", e)
                continue
            except Exception as e:  # a broken subscription must not stop the others
                log.warning("push impossible: %r", e)
            store.update_subscription(sub["endpoint"], column, value)
