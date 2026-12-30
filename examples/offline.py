"""本地演练。使用内存中的 ASGI 应用和虚构响应，不启动端口，也不访问企业微信。"""

import asyncio
import json
import os
import secrets
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from requests import Response

from .app import create_app

ORIGIN = "https://login.example.test"
MOBILE = "Mozilla/5.0 (iPhone) Mobile wxwork/4"
EXAMPLE = Path(__file__).with_name("bindings.example.json")


def demo_env(path: Path = EXAMPLE):
    return {
        "WECOM_ORIGIN": ORIGIN,
        "WECOM_CORP_ID": "wwExampleOnly",
        "WECOM_AGENT_ID": "1000001",
        "WECOM_SECRET": secrets.token_hex(24),
        "WECOM_BINDINGS_FILE": str(path.resolve()),
    }


def reply(data, status=200):
    response = Response()
    response.status_code = status
    response._content = json.dumps(data).encode()
    response._content_consumed = True
    return response


def fake_provider(url, *, params, **kwargs):
    if url.endswith("/gettoken"):
        return reply({"errcode": 0, "access_token": "offline-token", "expires_in": 7200})
    if url.endswith("/auth/getuserinfo"):
        return reply({"errcode": 0, "userid": "demo_user"})
    if url.endswith("/user/get"):
        return reply({"errcode": 0, "userid": "demo_user", "status": 1})
    raise AssertionError("示例不应访问其他接口")


async def run():
    with (
        patch.dict(os.environ, demo_env()),
        patch("wecom_login.client.requests.get", side_effect=fake_provider),
    ):
        transport = httpx.ASGITransport(app=create_app())
        for flow, ua, label in [
            ("desktop", "Mozilla/5.0 (Windows NT 10.0)", "电脑扫码"),
            ("workbench", MOBILE, "手机工作台"),
        ]:
            async with httpx.AsyncClient(
                transport=transport, base_url=ORIGIN, headers={"User-Agent": ua}
            ) as browser:
                home = await browser.get("/")
                start = "/auth/wecom/" + flow
                if flow == "workbench":
                    assert home.headers["location"] == start
                else:
                    assert start in home.text
                jump = await browser.get(start)
                params = parse_qs(urlsplit(jump.headers["location"]).query)
                back = await browser.get(
                    params["redirect_uri"][0], params={"state": params["state"][0], "code": flow}
                )
                assert back.headers["location"] == "/"
                assert "example-001" in (await browser.get("/")).text
                out = await browser.post("/logout", headers={"Origin": ORIGIN})
                assert "example-001" not in (await browser.get(out.headers["location"])).text
                print(f"{label}模拟通过，已验证本地账号登录与退出。")


if __name__ == "__main__":
    asyncio.run(run())
