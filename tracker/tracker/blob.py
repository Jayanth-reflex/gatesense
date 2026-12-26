"""Keeps the database in a private Vercel Blob, for hosts without a disk.

The whole SQLite file is one object. A write names the version it started from, so
two servers cannot overwrite each other: the later one is refused, reloads and tries again.
"""

import os
import time

import httpx

from .store import Store

API = "https://vercel.com/api/blob"
PATH = "tracker.db"
RELOAD_S = 300
# The free plan locks storage for 30 days after 2,000 writes in a month, across all your projects.
MONTHLY_WRITES = 1000


class BlobError(Exception):
    pass


class Blob:
    def __init__(self, token: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=10)
        self.headers = {"Authorization": f"Bearer {token}"}
        store_id = token.split("_")[3].lower()  # vercel_blob_rw_<store>_<secret>
        self.url = f"https://{store_id}.private.blob.vercel-storage.com/{PATH}"
        self.etag: str | None = None
        self.read_at = 0.0

    async def pull(self, store: Store, max_age: int = 0) -> None:
        """Load the saved database, unless it was read less than max_age seconds ago."""
        if time.time() - self.read_at < max_age:
            return
        headers = self.headers | {"Accept-Encoding": "identity"}
        if self.etag:
            headers["If-None-Match"] = self.etag
        try:
            r = await self.client.get(self.url, params={"cache": "0"}, headers=headers)
        except httpx.HTTPError as e:
            raise BlobError(repr(e)) from e
        if r.status_code == 200:
            store.load(r.content)
            self.etag = r.headers["etag"]
        elif r.status_code not in (304, 404):  # 404: nothing saved yet
            raise BlobError(f"read failed: {r.status_code}")
        self.read_at = time.time()

    async def push(self, store: Store) -> bool:
        """Save the database. False means another server saved first."""
        key = "writes:" + time.strftime("%Y-%m", time.gmtime())
        used = int(store.get(key))
        if used >= MONTHLY_WRITES:
            raise BlobError("monthly write limit reached")
        store.set(key, used + 1)
        headers = self.headers | {
            "x-api-version": "12", "x-vercel-blob-access": "private", "x-add-random-suffix": "0",
            "x-content-type": "application/octet-stream", "x-allow-overwrite": "1" if self.etag else "0"}
        if self.etag:
            headers["x-if-match"] = self.etag
        try:
            r = await self.client.put(API, params={"pathname": PATH}, headers=headers, content=store.dump())
        except httpx.HTTPError as e:
            raise BlobError(repr(e)) from e
        if r.status_code == 412 or (r.status_code == 400 and not self.etag):
            return False
        if r.status_code != 200:
            raise BlobError(f"write failed: {r.status_code} {r.text[:200]}")
        self.etag, self.read_at = r.json()["etag"], time.time()
        return True


def from_env() -> Blob | None:
    token = os.environ.get("BLOB_READ_WRITE_TOKEN")
    return Blob(token) if token else None
