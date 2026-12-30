"""示例账号白名单与进程内会话。接入已有系统时用本地用户表、权限规则和会话服务替换。"""

import json
import logging
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

from fastapi import Request, Response

from wecom_login import Member, Settings

logger = logging.getLogger(__name__)
SESSION_COOKIE = "__Host-example-session"
SESSION_TTL = 1800


def read_bindings(path: Path, settings: Settings) -> dict[str, str]:
    """严格校验整份绑定表，拒绝歧义、跨应用绑定和隐式类型转换。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("corp_id") != settings.corp_id
        or data.get("agent_id") != settings.agent_id
        or not isinstance(data.get("bindings"), list)
    ):
        raise ValueError("绑定文件与当前应用配置不匹配")
    users, accounts = set(), set()
    active = {}
    for row in data["bindings"]:
        if not isinstance(row, dict) or type(row.get("active")) is not bool:
            raise ValueError("绑定记录缺少布尔值 active")
        uid, aid = row.get("user_id"), row.get("account_id")
        for value in (uid, aid):
            if (
                not isinstance(value, str)
                or not value
                or not value.isprintable()
                or value.strip() != value
            ):
                raise ValueError("绑定记录需要有效的用户标识和账号标识")
        if uid.casefold() in users or aid.casefold() in accounts:
            raise ValueError("用户标识或账号标识重复")
        users.add(uid.casefold())
        accounts.add(aid.casefold())
        if row["active"]:
            active[uid] = aid
    return active


class Accounts:
    def __init__(self, path: Path, settings: Settings):
        self.path = path
        self.settings = settings
        read_bindings(path, settings)  # 启动即检查，配置错误时拒绝启动。
        self._sessions: OrderedDict[str, tuple[float, str, str]] = OrderedDict()
        self._lock = threading.Lock()

    def lookup(self, uid: str) -> str | None:
        try:
            return read_bindings(self.path, self.settings).get(uid)
        except (ValueError, OSError):
            logger.error("binding file unavailable")
            return None

    def on_login(self, member: Member, request: Request, response: Response) -> bool:
        if member.corp_id != self.settings.corp_id or member.agent_id != self.settings.agent_id:
            return False
        account = self.lookup(member.user_id)
        if not account:
            return False
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions.pop(request.cookies.get(SESSION_COOKIE), None)
            now = time.monotonic()
            while self._sessions:
                if len(self._sessions) < 1024 and next(iter(self._sessions.values()))[0] > now:
                    break
                self._sessions.popitem(last=False)
            self._sessions[token] = (now + SESSION_TTL, member.user_id, account)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_TTL,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return True

    def current(self, request: Request) -> str | None:
        token = request.cookies.get(SESSION_COOKIE)
        with self._lock:
            record = self._sessions.get(token)
        if record:
            until, uid, account = record
            if until > time.monotonic() and self.lookup(uid) == account:
                return account
            self.logout(request)
        return None

    def logout(self, request: Request) -> None:
        with self._lock:
            self._sessions.pop(request.cookies.get(SESSION_COOKIE), None)
