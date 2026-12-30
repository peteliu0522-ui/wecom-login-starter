import shutil
from unittest.mock import Mock

import httpx
import pytest
import requests

from examples.app import create_app
from examples.offline import EXAMPLE, ORIGIN, demo_env, fake_provider
from wecom_login import Settings


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("测试不能外发请求")

    monkeypatch.setattr(requests.Session, "send", no_network)
    stub = Mock(side_effect=fake_provider)
    monkeypatch.setattr(requests, "get", stub)
    return stub


@pytest.fixture
def path(tmp_path, monkeypatch):
    target = tmp_path / "members.json"
    shutil.copyfile(EXAMPLE, target)
    for name, value in demo_env(target).items():
        monkeypatch.setenv(name, value)
    return target


@pytest.fixture
def settings(path):
    return Settings.from_env()


@pytest.fixture
def app(path):
    return create_app()


@pytest.fixture
async def browser(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, follow_redirects=False
    ) as client:
        yield client
