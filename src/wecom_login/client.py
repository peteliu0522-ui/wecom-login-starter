"""企业自建应用的两种登录入口与服务端成员核验。"""

import os
import re
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import requests

API = "https://qyapi.weixin.qq.com/cgi-bin/"
DESKTOP = "https://login.work.weixin.qq.com/wwlogin/sso/login"
WORKBENCH = "https://open.weixin.qq.com/connect/oauth2/authorize"
FLOWS = ("desktop", "workbench")
PREFIX = "/auth/wecom"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


@dataclass(frozen=True)
class Settings:
    origin: str
    corp_id: str
    agent_id: str
    secret: str = field(repr=False)

    def __post_init__(self):
        # 只接受固定 HTTPS 域名。回调地址不从请求头拼接。
        if not re.fullmatch(rf"https://{_LABEL}(?:\.{_LABEL})+", self.origin):
            raise ValueError("WECOM_ORIGIN 需要 HTTPS 小写域名，不含端口、路径和末尾斜杠")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.corp_id):
            raise ValueError("请检查 WECOM_CORP_ID")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", self.agent_id):
            raise ValueError("请检查 WECOM_AGENT_ID")
        if (
            not self.secret
            or not self.secret.isprintable()
            or any(c.isspace() for c in self.secret)
        ):
            raise ValueError("请检查 WECOM_SECRET")

    @classmethod
    def from_env(cls):
        return cls(
            origin=os.getenv("WECOM_ORIGIN", ""),
            corp_id=os.getenv("WECOM_CORP_ID", ""),
            agent_id=os.getenv("WECOM_AGENT_ID", ""),
            secret=os.getenv("WECOM_SECRET", ""),
        )

    def authorization_url(self, flow: str, state: str) -> str:
        if flow not in FLOWS or not re.fullmatch(r"[A-Za-z0-9]{1,128}", state):
            raise ValueError("无效登录参数")
        params = {
            "appid": self.corp_id,
            "agentid": self.agent_id,
            "redirect_uri": f"{self.origin}{PREFIX}/{flow}/callback",
            "state": state,
        }
        if flow == "desktop":
            return DESKTOP + "?" + urlencode(dict(login_type="CorpApp", **params))
        params.update(response_type="code", scope="snsapi_base")
        return WORKBENCH + "?" + urlencode(params) + "#wechat_redirect"


@dataclass(frozen=True)
class Member:
    corp_id: str
    agent_id: str
    user_id: str
    flow: str


class LoginError(Exception):
    """只携带固定的失败环节和数字错误码，避免将原始请求或响应写入日志。"""

    def __init__(self, stage: str, errcode: int | None = None):
        self.stage = stage
        self.errcode = errcode
        super().__init__(stage, errcode)


class WeComClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._token = ""
        self._until = 0.0

    @staticmethod
    def _get(endpoint: str, **params) -> dict:
        try:
            with requests.get(
                API + endpoint, params=params, timeout=(3, 6), allow_redirects=False
            ) as reply:
                if reply.status_code != 200:
                    raise LoginError(endpoint)
                data = reply.json()
        except (requests.RequestException, ValueError):
            raise LoginError(endpoint) from None
        if not isinstance(data, dict) or type(data.get("errcode")) is not int:
            raise LoginError(endpoint)
        if data["errcode"] != 0:
            raise LoginError(endpoint, data["errcode"])
        return data

    def _access_token(self, rejected: str | None = None) -> str:
        # 每个应用各持有一个客户端。并发失效时只更新一次。
        with self._lock:
            if time.monotonic() >= self._until or self._token == rejected:
                self._until = 0
                data = self._get(
                    "gettoken", corpid=self.settings.corp_id, corpsecret=self.settings.secret
                )
                token = data.get("access_token")
                ttl = data.get("expires_in")
                if not isinstance(token, str) or not token.strip():
                    raise LoginError("gettoken")
                if type(ttl) is not int or not 0 < ttl <= 86400:
                    raise LoginError("gettoken")
                self._token = token
                self._until = time.monotonic() + max(0, ttl - 120)
            return self._token

    def _query(self, endpoint: str, **params) -> dict:
        token = self._access_token()
        try:
            return self._get(endpoint, access_token=token, **params)
        except LoginError as exc:
            # 只在上游明确拒绝 token 时重试一次。超时或授权码失败不能盲目重放。
            if exc.errcode not in (40014, 42001):
                raise
        return self._get(endpoint, access_token=self._access_token(rejected=token), **params)

    def member(self, code: str, flow: str) -> Member:
        if (
            flow not in FLOWS
            or not isinstance(code, str)
            or not code
            or not code.isprintable()
            or code != code.strip()
            or len(code.encode()) > 512
        ):
            raise LoginError("callback")
        identity = self._query("auth/getuserinfo", code=code)
        uid = identity.get("userid")
        if (
            not isinstance(uid, str)
            or not uid.isprintable()
            or not 1 <= len(uid.encode()) <= 64
            or uid != uid.strip()
            or "/" in uid
            or identity.get("openid")
            or identity.get("external_userid")
        ):
            raise LoginError("identity")
        # 成员身份接口也可能返回可见范围外的 UserID。还需用本应用凭据读取成员。
        record = self._query("user/get", userid=uid)
        if record.get("userid") != uid:
            raise LoginError("member")
        for value in (record.get("status"), record.get("enable", 1)):
            if type(value) is not int or value != 1:
                raise LoginError("member")
        return Member(self.settings.corp_id, self.settings.agent_id, uid, flow)
