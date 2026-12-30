from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
import requests

from examples.offline import reply
from wecom_login import LoginError, Member, WeComClient

API = "https://qyapi.weixin.qq.com/cgi-bin/"


def grant(token="example-token", ttl=7200):
    return reply({"errcode": 0, "access_token": token, "expires_in": ttl})


def identity():
    return reply({"errcode": 0, "userid": "demo_user"})


def active():
    return reply({"errcode": 0, "userid": "demo_user", "status": 1})


def test_fixed_endpoints_and_token_cache(settings, provider):
    client = WeComClient(settings)
    assert client.member("code1", "desktop") == Member(
        settings.corp_id, settings.agent_id, "demo_user", "desktop"
    )
    client.member("code2", "workbench")
    calls = provider.call_args_list
    assert [item.args[0] for item in calls] == [
        API + "gettoken",
        API + "auth/getuserinfo",
        API + "user/get",
        API + "auth/getuserinfo",
        API + "user/get",
    ]
    assert calls[0].kwargs["params"] == {"corpid": settings.corp_id, "corpsecret": settings.secret}
    assert calls[1].kwargs["params"] == {"access_token": "offline-token", "code": "code1"}
    assert calls[2].kwargs["params"] == {"access_token": "offline-token", "userid": "demo_user"}
    for item in calls:
        assert item.kwargs["timeout"] == (3, 6) and item.kwargs["allow_redirects"] is False
    assert settings.secret not in repr(settings)


def test_token_cache_is_separate_for_each_app(settings, provider):
    other = replace(settings, agent_id="123", secret="other-example")
    for config in (settings, other):
        assert WeComClient(config).member("test", "desktop").agent_id == config.agent_id
    assert provider.call_count == 6


def test_concurrent_login_fetches_one_grant(settings, provider):
    client = WeComClient(settings)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: client.member(str(i), "workbench"), range(30)))
    assert all(item.user_id == "demo_user" for item in results)
    assert sum(c.args[0].endswith("/gettoken") for c in provider.call_args_list) == 1


@pytest.mark.parametrize("errcode", [40014, 42001])
def test_one_retry_for_invalid_access_token(settings, provider, errcode):
    provider.side_effect = [
        grant(),
        reply({"errcode": errcode}),
        grant("new-token"),
        identity(),
        active(),
    ]
    assert WeComClient(settings).member("once", "desktop").user_id == "demo_user"
    assert provider.call_args_list[3].kwargs["params"]["access_token"] == "new-token"


def test_failed_refresh_stops(settings, provider):
    provider.side_effect = [
        grant(),
        identity(),
        reply({"errcode": 42001}),
        grant("other"),
        reply({"errcode": 40014}),
    ]
    with pytest.raises(LoginError) as exc:
        WeComClient(settings).member("test", "desktop")
    assert exc.value.errcode == 40014 and provider.call_count == 5
    assert sum(c.args[0].endswith("/getuserinfo") for c in provider.call_args_list) == 1


def test_refresh_margin(settings, provider, monkeypatch):
    monkeypatch.setattr("wecom_login.client.time.monotonic", lambda: 1000)
    client = WeComClient(settings)
    client.member("first", "desktop")
    monkeypatch.setattr("wecom_login.client.time.monotonic", lambda: 8080)
    client.member("second", "desktop")
    assert provider.call_count == 6


@pytest.mark.parametrize(
    "value",
    [
        {"openid": "outside"},
        {"external_userid": "outside", "userid": "demo_user"},
        {"userid": "other/demo_user"},
        {"userid": " demo_user"},
        {"userid": "a" * 65},
        {"userid": 123},
        {"userid": ""},
        {"userid": "bad\nvalue"},
        {"userid": "\ud800"},
        {"errcode": 40029},
    ],
)
def test_fail_closed_on_invalid_identity(value, settings, provider):
    provider.side_effect = [grant(), reply({"errcode": 0, **value})]
    with pytest.raises(LoginError):
        WeComClient(settings).member("once", "workbench")
    assert provider.call_count == 2


@pytest.mark.parametrize(
    "record",
    [
        {"errcode": 60111},
        {"userid": "other", "status": 1},
        {"userid": "demo_user"},
        {"userid": "demo_user", "status": 1, "enable": 0},
        *[{"userid": "demo_user", "status": status} for status in (2, 4, 5, None, True, "1")],
    ],
)
def test_reject_inactive_or_unreadable_member(settings, provider, record):
    provider.side_effect = [grant(), identity(), reply({"errcode": 0, **record})]
    with pytest.raises(LoginError):
        WeComClient(settings).member("once", "desktop")


@pytest.mark.parametrize(
    "bad_response",
    [
        None,
        [],
        {"errcode": False},
        {"errcode": 0, "access_token": "mock", "expires_in": -1},
        {"errcode": 0, "access_token": "", "expires_in": 7200},
        {"errcode": "0"},
    ],
)
def test_incomplete_grant(settings, provider, bad_response):
    provider.side_effect = [reply(bad_response)]
    with pytest.raises(LoginError):
        WeComClient(settings).member("once", "desktop")
    assert provider.call_count == 1


@pytest.mark.parametrize("failure", ["timeout", "redirect", "invalid-json", "unavailable"])
def test_no_unsafe_retry_or_error_details(settings, provider, failure):
    response = reply({}, status=302 if failure == "redirect" else 503)
    if failure == "invalid-json":
        response.status_code = 200
        response._content = b"private-text"
    if failure == "timeout":
        response = requests.Timeout("private-text")
    provider.side_effect = [grant(), response]
    with pytest.raises(LoginError) as exc:
        WeComClient(settings).member("once", "desktop")
    assert provider.call_count == 2 and "private-text" not in str(exc.value)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("origin", "http://app.example.com"),
        ("origin", "https://user@app.example.com"),
        ("origin", "https://app.example.com/path"),
        ("origin", "https://app.example.com?next=/"),
        ("origin", "https://app.example.com#bad"),
        ("origin", "https://app.example.com:8080"),
        ("secret", ""),
        ("secret", "value with spaces"),
        ("agent_id", "0"),
        ("corp_id", ""),
    ],
)
def test_reject_ambiguous_configuration(settings, field, bad):
    with pytest.raises(ValueError):
        replace(settings, **{field: bad})
