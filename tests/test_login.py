import json
from urllib.parse import parse_qs, urlsplit

import pytest

from examples.accounts import SESSION_COOKIE
from examples.app import create_app
from examples.offline import MOBILE, ORIGIN, reply

pytestmark = pytest.mark.anyio
PROOF = "__Host-wecom-1000001-desktop"
DESKTOP = "/auth/wecom/desktop"
BACK = DESKTOP + "/callback"
FAILED = "/?wecom=failed"


async def begin(browser, flow="desktop"):
    start = await browser.get(f"/auth/wecom/{flow}?next=https://elsewhere.test/")
    assert start.status_code == 303
    assert start.headers["cache-control"] == "no-store"
    cookie = start.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert "path=/" in cookie and "domain=" not in cookie
    url = urlsplit(start.headers["location"])
    params = parse_qs(url.query)
    assert params["redirect_uri"] == [ORIGIN + f"/auth/wecom/{flow}/callback"]
    assert params["agentid"] == ["1000001"] and params["appid"] == ["wwExampleOnly"]
    assert not set(params).intersection({"secret", "corpsecret", "access_token", "next"})
    if flow == "desktop":
        assert url.netloc == "login.work.weixin.qq.com" and url.path == "/wwlogin/sso/login"
        assert params["login_type"] == ["CorpApp"]
    else:
        assert url.netloc == "open.weixin.qq.com" and url.path == "/connect/oauth2/authorize"
        assert url.fragment == "wechat_redirect"
        assert params["scope"] == ["snsapi_base"] and params["response_type"] == ["code"]
    return params["state"][0]


async def complete(browser, flow="desktop"):
    state = await begin(browser, flow)
    return await browser.get(
        f"/auth/wecom/{flow}/callback",
        params={"state": state, "code": "one-use", "next": "//elsewhere.test"},
    )


@pytest.mark.parametrize("flow", ["desktop", "workbench"])
async def test_login_and_logout(browser, flow, provider):
    result = await complete(browser, flow)
    assert result.headers["location"] == "/"
    assert result.headers["referrer-policy"] == "no-referrer"
    assert result.headers["cache-control"] == "no-store"
    assert len(provider.call_args_list) == 3
    assert "example-001" in (await browser.get("/")).text
    assert "demo_user" not in (await browser.get("/")).text
    old_session = browser.cookies[SESSION_COOKIE]
    assert (await browser.get("/logout")).status_code == 405
    assert (
        await browser.post("/logout", headers={"origin": "https://other.test"})
    ).status_code == 403
    assert "example-001" in (await browser.get("/")).text
    logout = await browser.post("/logout", headers={"origin": ORIGIN})
    assert logout.headers["location"] == "/?login=manual"
    assert SESSION_COOKIE not in browser.cookies
    browser.cookies.set(SESSION_COOKIE, old_session)
    assert "example-001" not in (await browser.get("/")).text


@pytest.mark.parametrize(
    "ua", ["Chrome Windows NT", "Macintosh wxwork", "Windows NT wxwork", "iPhone Safari"]
)
async def test_desktop_and_external_browsers(browser, ua):
    response = await browser.get("/", headers={"user-agent": ua})
    assert response.status_code == 200 and DESKTOP in response.text


async def test_mobile_entry_cancellation_retry_and_logout(browser):
    browser.headers["user-agent"] = MOBILE
    assert (await browser.get("/?login=manual")).status_code == 200
    assert (await browser.get(FAILED)).status_code == 200
    assert (await browser.get("/")).headers["location"] == "/auth/wecom/workbench"
    assert (await browser.get("/")).status_code == 200
    state = await begin(browser, "workbench")
    cancel = await browser.get("/auth/wecom/workbench/callback", params={"state": state})
    assert cancel.headers["location"] == FAILED
    page = await browser.get(FAILED)
    assert "登录未完成" in page.text and "/auth/wecom/workbench" in page.text
    assert (await complete(browser, "workbench")).headers["location"] == "/"
    assert "example-001" in (await browser.get("/")).text
    logout = await browser.post("/logout", headers={"origin": ORIGIN})
    assert (await browser.get(logout.headers["location"])).status_code == 200


@pytest.mark.parametrize(
    "target",
    [
        "http://login.example.test/",
        "http://login.example.test/auth/wecom/desktop",
        "https://elsewhere.test/auth/wecom/workbench",
        "/auth/wecom/unrecognized",
        "/auth/wecom/nope/callback",
        "/auth/wecom/desktop/callback/",
    ],
)
async def test_wrong_host_scheme_or_flow(browser, target):
    assert (await browser.get(target)).status_code == 404


@pytest.mark.parametrize(
    "variant",
    [
        "wrong-cookie",
        "missing-cookie",
        "wrong-flow",
        "missing-state",
        "wrong-state",
        "duplicate-state",
        "duplicate-code",
        "empty-code",
        "blank-code",
        "long-code",
        "upstream-error",
    ],
)
async def test_reject_invalid_callbacks_before_network(browser, provider, variant):
    state = await begin(browser)
    query = [("state", state), ("code", "test")]
    endpoint = BACK
    if variant == "wrong-cookie":
        browser.cookies.clear()
        browser.cookies.set(PROOF, "0" * 64)
    if variant == "missing-cookie":
        browser.cookies.clear()
    if variant == "wrong-flow":
        browser.cookies.set("__Host-wecom-1000001-workbench", browser.cookies[PROOF])
        endpoint = "/auth/wecom/workbench/callback"
    if variant == "missing-state":
        query.pop(0)
    if variant == "wrong-state":
        query[0] = ("state", "0" * 48)
    if variant == "duplicate-state":
        query.append(query[0])
    if variant == "duplicate-code":
        query.append(query[1])
    if variant == "empty-code":
        query[1] = ("code", "")
    if variant == "blank-code":
        query[1] = ("code", "  ")
    if variant == "long-code":
        query[1] = ("code", "例" * 171)
    if variant == "upstream-error":
        query.append(("error", "access_denied"))
    result = await browser.get(endpoint, params=query)
    assert result.headers["location"] == FAILED
    assert SESSION_COOKIE not in browser.cookies
    provider.assert_not_called()


async def test_state_cannot_be_replayed_even_with_original_cookie(browser, provider):
    state = await begin(browser)
    proof = browser.cookies[PROOF]
    query = {"state": state, "code": "once"}
    assert (await browser.get(BACK, params=query)).headers["location"] == "/"
    browser.cookies.clear()
    browser.cookies.set(PROOF, proof)
    assert (await browser.get(BACK, params=query)).headers["location"] == FAILED
    assert SESSION_COOKIE not in browser.cookies
    assert provider.call_count == 3


async def test_stale_tab_cannot_erase_new_proof(browser):
    old, new = await begin(browser), await begin(browser)
    stale = await browser.get(BACK, params={"state": old, "code": "a"})
    assert stale.headers["location"] == FAILED
    assert (await browser.get(BACK, params={"state": new, "code": "b"})).headers["location"] == "/"


@pytest.mark.parametrize("change", ["inactive", "unbound", "remapped", "bad-json", "deleted"])
async def test_revalidate_local_account_on_every_request(browser, path, change):
    await complete(browser)
    assert "example-001" in (await browser.get("/")).text
    registry = json.loads(path.read_text())
    if change == "inactive":
        registry["bindings"][0]["active"] = False
    if change == "unbound":
        registry["bindings"] = []
    if change == "remapped":
        registry["bindings"][0]["account_id"] = "another"
    path.write_text(json.dumps(registry))
    if change == "bad-json":
        path.write_text("{")
    if change == "deleted":
        path.unlink()
    assert "登录成功" not in (await browser.get("/")).text
    if change != "remapped":
        assert (await complete(browser)).headers["location"] == FAILED


@pytest.mark.parametrize(
    "change", ["other-app", "different-corp", "same-user", "same-account", "bad-type"]
)
async def test_invalid_binding_registry_refuses_to_start(path, change):
    data = json.loads(path.read_text())
    row = data["bindings"][0]
    if change == "other-app":
        data["agent_id"] = "123"
    if change == "different-corp":
        data["corp_id"] = "another"
    if change == "same-user":
        data["bindings"].append({**row, "user_id": "DEMO_USER", "account_id": "another"})
    if change == "same-account":
        data["bindings"].append({**row, "user_id": "another"})
    if change == "bad-type":
        row["active"] = "false"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        create_app()


async def test_provider_error_does_not_leak_details(browser, provider, caplog, settings):
    provider.side_effect = [reply({"errcode": 60020, "errmsg": "PRIVATE-UPSTREAM-DATA"})]
    result = await complete(browser)
    assert result.headers["location"] == FAILED
    output = caplog.text + result.text + str(result.headers)
    assert "60020" in caplog.text
    for data in ("PRIVATE-UPSTREAM-DATA", "one-use", settings.secret):
        assert data not in output
