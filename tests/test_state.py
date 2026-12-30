from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import FastAPI

from examples.offline import ORIGIN
from wecom_login import STATE_TTL, MemoryStates, WeComLogin


def test_state_bound_to_app_flow_and_browser():
    states = MemoryStates()
    states.save("state", "corp:app:desktop", "proof")
    assert not states.consume("state", "corp:app:workbench", "proof")
    assert not states.consume("state", "corp:other:desktop", "proof")
    assert not states.consume("state", "corp:app:desktop", "wrong")
    assert states.consume("state", "corp:app:desktop", "proof")


def test_only_one_simultaneous_consumer():
    states = MemoryStates()
    states.save("state", "app", "proof")
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: states.consume("state", "app", "proof"), range(32))) == 1


def test_expiry_and_capacity(monkeypatch):
    states = MemoryStates()
    monkeypatch.setattr("wecom_login.state.time.monotonic", lambda: 1000)
    for i in range(1025):
        states.save(str(i), "app", "proof")
    assert not states.consume("0", "app", "proof")
    assert states.consume("1", "app", "proof")
    monkeypatch.setattr("wecom_login.state.time.monotonic", lambda: 1000 + STATE_TTL)
    assert not states.consume("1024", "app", "proof")


@pytest.mark.parametrize(
    "landing", ["//bad.test", "https://bad.test", "/../", "/%2fhost", "/x?next=/", "/a\\b"]
)
def test_static_local_landing_only(settings, landing):
    with pytest.raises(ValueError):
        WeComLogin(settings, on_login=lambda *_: True, landing=landing)


@pytest.mark.anyio
@pytest.mark.parametrize("decision", [False, None, "yes", "error", True])
async def test_host_must_explicitly_accept(settings, decision, caplog):
    from urllib.parse import parse_qs, urlsplit

    def authorize(member, request, response):
        response.set_cookie("example", "opaque")
        if decision == "error":
            raise RuntimeError("private-error")
        return decision

    app = FastAPI()
    login = WeComLogin(settings, on_login=authorize, landing="/app")
    app.include_router(login.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        start = await client.get("/auth/wecom/desktop")
        params = parse_qs(urlsplit(start.headers["location"]).query)
        result = await client.get(
            params["redirect_uri"][0], params={"state": params["state"][0], "code": "once"}
        )
        allowed = decision is True
        assert result.headers["location"] == ("/app" if allowed else "/app?wecom=failed")
        assert ("example" in client.cookies) == allowed
        assert "private-error" not in caplog.text
