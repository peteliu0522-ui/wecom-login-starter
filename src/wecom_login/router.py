"""FastAPI 适配器。宿主负责本地授权和会话。"""

import logging
import re
import secrets
from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from .client import FLOWS, PREFIX, LoginError, Member, Settings, WeComClient
from .state import STATE_TTL, MemoryStates, StateStore

logger = logging.getLogger(__name__)
OnLogin = Callable[[Member, Request, Response], bool]
_COOKIE = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(
        url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def mobile_wecom(request: Request) -> bool:
    """仅用于入口选择，身份由服务端接口确认。"""
    ua = request.headers.get("user-agent", "").lower()
    return "wxwork" in ua and any(x in ua for x in ("android", "iphone", "ipad", "mobile"))


class WeComLogin:
    def __init__(
        self,
        settings: Settings,
        on_login: OnLogin,
        *,
        states: StateStore | None = None,
        landing: str = "/",
    ):
        if landing != "/" and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+/?", landing):
            raise ValueError("landing 仅接受本站固定路径")
        self._landing = landing
        self._host = urlsplit(settings.origin).netloc
        self._namespace = f"{settings.origin}:{settings.corp_id}:{settings.agent_id}"
        self._cookie = f"__Host-wecom-{settings.agent_id}-"
        self._client = WeComClient(settings)
        self._states = states if states is not None else MemoryStates()
        self._on_login = on_login
        self.router = APIRouter(prefix=PREFIX, include_in_schema=False)
        self.router.add_api_route("/{flow}", self.start, methods=["GET"])
        self.router.add_api_route("/{flow}/callback", self.callback, methods=["GET"])

    def _check(self, request: Request, flow: str) -> None:
        hosts = request.headers.getlist("host")
        if (
            flow not in FLOWS
            or request.url.scheme != "https"
            or len(hosts) != 1
            or hosts[0].lower() != self._host
        ):
            raise HTTPException(status_code=404)

    def mobile_entry(self, request: Request) -> RedirectResponse | None:
        """只在应用已确认没有有效会话时调用。退出、失败或短时间内已跳转时留在登录页。"""
        key = self._cookie + "manual"
        if (
            not mobile_wecom(request)
            or request.query_params.get("login") == "manual"
            or request.query_params.get("wecom") == "failed"
            or request.cookies.get(key) == "1"
        ):
            return None
        self._check(request, "workbench")
        response = _redirect(PREFIX + "/workbench")
        response.set_cookie(key, "1", max_age=STATE_TTL, **_COOKIE)
        return response

    def start(self, request: Request, flow: str) -> RedirectResponse:
        self._check(request, flow)
        state = secrets.token_hex(24)
        proof = secrets.token_hex(32)
        self._states.save(state, f"{self._namespace}:{flow}", proof)
        response = _redirect(self._client.settings.authorization_url(flow, state))
        response.set_cookie(self._cookie + flow, proof, max_age=STATE_TTL, **_COOKIE)
        return response

    def callback(self, request: Request, flow: str) -> RedirectResponse:
        self._check(request, flow)
        failed = _redirect(self._landing + "?wecom=failed")
        key = self._cookie + flow
        states = request.query_params.getlist("state")
        codes = request.query_params.getlist("code")
        proof = request.cookies.get(key, "")
        if (
            len(states) != 1
            or not re.fullmatch(r"[a-f0-9]{48}", states[0])
            or not re.fullmatch(r"[a-f0-9]{64}", proof)
            or not self._states.consume(states[0], f"{self._namespace}:{flow}", proof)
        ):
            # 旧标签页返回时不清除新标签页的凭据。
            return failed
        failed.delete_cookie(key, **_COOKIE)
        if len(codes) != 1 or "error" in request.query_params:
            return failed
        success = _redirect(self._landing)
        success.delete_cookie(key, **_COOKIE)
        try:
            member = self._client.member(codes[0], flow)
        except LoginError as exc:
            logger.warning("wecom denied flow=%s stage=%s errcode=%s", flow, exc.stage, exc.errcode)
            return failed
        try:
            if self._on_login(member, request, success) is True:
                return success
        except Exception:  # noqa: BLE001
            # 不将宿主异常中的成员信息、数据库参数或 URL 写入登录日志。
            logger.error("wecom application hook failed flow=%s", flow)
            return failed
        logger.info("wecom denied flow=%s stage=local_account", flow)
        return failed
