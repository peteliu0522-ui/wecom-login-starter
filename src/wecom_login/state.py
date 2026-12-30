"""短期登录状态。多进程部署可按 StateStore 接口接入共享存储。"""

import hmac
import threading
import time
from collections import OrderedDict
from typing import Protocol

STATE_TTL = 300


class StateStore(Protocol):
    def save(self, state: str, scope: str, proof: str) -> None:
        """保存本次请求，在 STATE_TTL 秒后失效。"""
        ...

    def consume(self, state: str, scope: str, proof: str) -> bool:
        """原子核验过期时间、应用、入口和浏览器凭据，成功时删除，只允许成功一次。"""
        ...


class MemoryStates:
    """适用于单进程的有界实现。实例重启时未完成的登录需重新发起。"""

    def __init__(self):
        self._pending: OrderedDict[str, tuple[float, str, str]] = OrderedDict()
        self._lock = threading.Lock()

    def save(self, state: str, scope: str, proof: str) -> None:
        with self._lock:
            now = time.monotonic()
            while self._pending:
                earliest = next(iter(self._pending.values()))[0]
                if earliest > now and len(self._pending) < 1024:
                    break
                self._pending.popitem(last=False)
            self._pending[state] = (now + STATE_TTL, scope, proof)

    def consume(self, state: str, scope: str, proof: str) -> bool:
        with self._lock:
            item = self._pending.get(state)
            if not item:
                return False
            until, expected_scope, expected_proof = item
            if until <= time.monotonic():
                del self._pending[state]
                return False
            if scope != expected_scope or not hmac.compare_digest(proof, expected_proof):
                return False
            del self._pending[state]
            return True
