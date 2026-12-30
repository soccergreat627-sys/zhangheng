"""Single-flight Chat Completions transport with separate loopback and cloud paths."""

import json
import re
import threading
import time
from http.client import HTTPConnection, HTTPException, HTTPSConnection

from engine.models.settings import GLMError, Target

HOST = "open.bigmodel.cn"
PATH = "/api/paas/v4/chat/completions"
MAX_REQUEST = 128 * 1024
MAX_RESPONSE = 64 * 1024
TIMEOUT = 45
IDLE_TIMEOUT = 20


def _unique(pairs):
    data = {}
    for name, value in pairs:
        if name in data:
            raise ValueError("重复字段")
        data[name] = value
    return data


def _reject_constant(_):
    raise ValueError("无效 JSON 数值")


def parse_json(value):
    return json.loads(value, object_pairs_hook=_unique, parse_constant=_reject_constant)


class Transport:
    """Reuse a short-lived connection. Do not follow redirects or replay a paid call."""

    def __init__(self, key=None, *, target=Target()):
        self.target = target
        self.label = target.label
        if target.local:
            if key is not None:
                raise GLMError("本地推理不能携带云端密钥。")
        elif not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,2048}", key):
            raise GLMError("本地密钥未配置或格式无效。")
        self._key = key
        self._lock = threading.Lock()
        self._conn = None
        self._last = 0.0

    def close(self):
        with self._lock:
            self._disconnect()

    def _disconnect(self):
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _validate(self, payload):
        if not isinstance(payload, bytes) or len(payload) > MAX_REQUEST:
            raise GLMError(f"{self.label}请求格式错误或过大。")
        try:
            body = parse_json(payload.decode("utf-8"))
            if body["model"] != self.target.model or body["stream"] is not False:
                raise ValueError
            messages = body["messages"]
            if [m["role"] for m in messages] != ["system", "user"]:
                raise ValueError
            if not all(isinstance(m["content"], str) for m in messages):
                raise ValueError
            if (
                self._key
                and len(self._key) >= 12
                and any(self._key in m["content"] for m in messages)
            ):
                raise GLMError("请勿在问题或文档中包含 API 密钥。")
        except (ValueError, KeyError, TypeError, RecursionError):
            raise GLMError(f"{self.label}请求协议或模型不符。") from None

    def send(self, payload):
        self._validate(payload)
        if not self._lock.acquire(blocking=False):
            raise GLMError(f"上一条{self.label}请求尚未完成，请稍后重试。")
        try:
            if self._conn is None or time.monotonic() - self._last > IDLE_TIMEOUT:
                self._disconnect()
                # http.client uses certificate verification by default and ignores proxy variables.
                if self.target.local:
                    self._conn = HTTPConnection("127.0.0.1", self.target.port, timeout=TIMEOUT)
                else:
                    self._conn = HTTPSConnection(HOST, timeout=TIMEOUT)
            headers = {"Content-Type": "application/json"}
            if self.target.local:
                path = "/v1/chat/completions"
            else:
                path = PATH
                headers["Authorization"] = "Bearer " + self._key
            self._conn.request("POST", path, payload, headers=headers)
            reply = self._conn.getresponse()
            if reply.status != 200:
                raise GLMError(f"{self.label}请求失败（HTTP {int(reply.status)}）。")
            expected = reply.length
            if expected is not None and expected > MAX_RESPONSE:
                raise GLMError(f"{self.label}响应过大。")
            raw = reply.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE or (expected is not None and len(raw) != expected):
                raise GLMError(f"{self.label}响应过大或不完整。")
            if reply.will_close:
                self._disconnect()
            self._last = time.monotonic()
            return raw
        except GLMError:
            self._disconnect()
            raise
        except (OSError, HTTPException, ValueError, OverflowError):
            # Network errors may contain pieces of the request or untrusted response.
            self._disconnect()
            raise GLMError(f"{self.label}通信异常，请稍后重试。") from None
        finally:
            self._lock.release()
