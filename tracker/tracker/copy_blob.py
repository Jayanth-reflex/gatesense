"""One-time copy of the old database, a SQLite file in Vercel Blob, into Postgres. Delete once it has run."""

import json
import logging
import sqlite3

import httpx

from .store import Store

log = logging.getLogger(__name__)
TABLES = ("meta", "timetable", "train_info", "history", "forecasts", "departures", "runs", "reports", "subscriptions")
BOOLEANS = {"halt", "live", "cancelled", "unscheduled"}


def copy(store: Store, token: str, client: httpx.Client) -> None:
    if store.get("blob_copied") != "0":
        return
    with store.locked():
        if store.get("blob_copied") != "0":
            return  # another server did it while this one waited
        store_id = token.split("_")[3].lower()  # vercel_blob_rw_<store>_<secret>
        r = client.get(f"https://{store_id}.private.blob.vercel-storage.com/tracker.db", params={"cache": "0"},
                       headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"})
        r.raise_for_status()
        old = sqlite3.connect(":memory:")
        old.deserialize(r.content)
        old.row_factory = sqlite3.Row
        counts = {}
        for table in TABLES:
            rows = [{k: bool(v) if k in BOOLEANS and v is not None else v for k, v in dict(row).items()}
                    for row in old.execute(f"SELECT * FROM {table}")]
            store.insert(table, rows)
            counts[table] = store.db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            if counts[table] != len(rows):
                raise RuntimeError(f"{table}: {len(rows)} rows saved before, {counts[table]} after")
        store.db.execute("SELECT setval(pg_get_serial_sequence('reports', 'id'), coalesce(max(id), 0) + 1, false) "
                         "FROM reports")
        store.set("blob_copied", json.dumps(counts))
    log.warning("copied from Blob: %s", counts)
