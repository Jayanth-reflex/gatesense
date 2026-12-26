import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from tracker import blob, main
from tracker.store import Store


class FakeService:
    """Vercel Blob as this app uses it: one object, conditional writes."""

    def __init__(self):
        self.data, self.version, self.down = None, 0, False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(503)
        etag = f'"{self.version}"'
        if request.method == "GET":
            if self.data is None:
                return httpx.Response(404)
            if request.headers.get("if-none-match") == etag:
                return httpx.Response(304)
            return httpx.Response(200, content=self.data, headers={"etag": etag})
        if self.data is not None and request.headers["x-allow-overwrite"] == "0":
            return httpx.Response(400)
        if request.headers.get("x-if-match", etag) != etag:
            return httpx.Response(412)
        self.data, self.version = request.content, self.version + 1
        return httpx.Response(200, json={"etag": f'"{self.version}"'})

    def server(self) -> main.App:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return main.App(Store(":memory:"), None, blob.Blob("vercel_blob_rw_Store1_secret", client))


def add(app: main.App):
    return app.write(lambda: app.store.set("n", int(app.store.get("n")) + 1))


def test_two_servers_do_not_lose_each_others_writes():
    async def run():
        service = FakeService()
        a, b = service.server(), service.server()
        await add(a)
        await add(b)  # b has never read, so its first save is refused
        await add(a)  # a is now behind b
        c = service.server()
        await c.reload()
        assert c.store.get("n") == "3"
    asyncio.run(run())


def test_write_limit_protects_the_free_plan(monkeypatch):
    monkeypatch.setattr(blob, "MONTHLY_WRITES", 1)

    async def run():
        app = FakeService().server()
        await add(app)
        with pytest.raises(blob.BlobError):
            await add(app)
    asyncio.run(run())


def test_hosted_page_works_and_survives_storage_going_down(monkeypatch):
    monkeypatch.setattr(main, "HOSTED", True)
    monkeypatch.delenv("RAILRADAR_KEY", raising=False)
    service = FakeService()
    with TestClient(main.app) as client:
        main.app.state.core = service.server()
        assert client.get("/api/state").json()["push_key"] is None
        assert client.post("/api/report", json={"kind": "shut"}, headers={"x-real-ip": "1.1.1.1"}).status_code == 204
        client.cookies.clear()
        assert client.post("/api/report", json={"kind": "shut"}, headers={"x-real-ip": "1.1.1.1"}).status_code == 429
        main.app.state.core = service.server()  # a new server with empty memory
        assert client.get("/api/state").json()["status"]["state"] == "shut"
        service.down = True
        assert client.get("/api/state").status_code == 200
        assert client.post("/api/report", json={"kind": "open"}, headers={"x-real-ip": "2.2.2.2"}).status_code == 503
