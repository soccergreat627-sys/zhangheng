"""Exercise the loopback protocol on real sockets with a simulated inference service."""

import json
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from engine.models.reader import Live
from engine.models.settings import GLMError, Target
from launch import application
from zhangheng.agent import Task

MODEL_ID = "example/text-model:small"
URL = "http://127.0.0.1:11434/v1"


@contextmanager
def serving(srv):
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        thread.join(5)


class Reply(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, self.headers, body))
        payload = json.dumps(self.server.reply).encode()
        self.send_response(self.server.status)
        if self.server.status == 307:
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirected")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("ZHIPU_API_KEY", "never-forward-this")
    with ThreadingHTTPServer(("127.0.0.1", 0), Reply) as srv:
        srv.status = 200
        srv.calls = []
        content = json.dumps({"a": ["不超过7天", "不超过2台", "1个工作日"]})
        srv.reply = {
            "model": MODEL_ID,
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        }
        srv.url = f"http://127.0.0.1:{srv.server_port}/v1"
        with (
            patch(
                "engine.models.transport.HTTPSConnection",
                side_effect=AssertionError("cloud forbidden"),
            ),
            serving(srv),
        ):
            yield srv


def api(srv, path, data=None, mode="local"):
    conn = HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
    try:
        conn.request(
            "POST" if data else "GET",
            "/api/" + path,
            body=json.dumps(data).encode() if data else None,
            headers={
                "Content-Type": "application/json",
                "X-ZH-Client": "local",
                "X-ZH-Mode": mode,
                "X-ZH-Snapshot": srv.snapshot,
            },
        )
        reply = conn.getresponse()
        return reply.status, json.loads(reply.read())
    finally:
        conn.close()


def test_local_round_trip(service, tmp_path):
    with (
        application(home=tmp_path, local_url=service.url, local_model=MODEL_ID) as app,
        serving(app),
    ):
        _, catalog = api(app, "catalog")
        assert catalog["mode"] == "local" and catalog["model"] == MODEL_ID
        assert not api(app, "state")[1]["public_glm"]
        doc = {"question": "云岫研修院仪器借用管理办法"}
        assert api(app, "ask", doc, mode="online")[0] == 400
        status, opened = api(app, "ask", doc)
        assert status == 200 and not service.calls
        question = "研修生个人借用仪器，单次借期多久，同时能借几台，须在领用前几个工作日完成登记？"
        status, result = api(app, "ask", {"question": question, "session_id": opened["session_id"]})
        assert status == 200 and result["status"] == "answered"
        assert result["tokens"] is None and "未提供" in str(result["trace"])
        assert result["model_calls"] == len(service.calls) == 1
        path, headers, body = service.calls[0]
        assert path == "/v1/chat/completions"
        assert "Authorization" not in headers and b"never-forward-this" not in body
        payload = json.loads(body)
        assert payload["model"] == MODEL_ID and payload["stream"] is False
        assert payload["response_format"] == {"type": "json_object"}
        assert "不超过7天" in result["citations"][0]["text"]
    with application(home=tmp_path, online=True) as app:
        assert app.mode == "online" and not app.agent.store.sessions()


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:80/v1",
        "http://localhost:8080/v1",
        "http://127.0.0.1:88/v1?target=other",
        "http://127.0.0.1:8080@other.invalid/v1",
        "http://127.0.0.1:90000/v1",
        "http://127.0.0.1:80/v1/../../other",
        "http://[::1]:80/v1",
        "http://127.0.0.1:80/v1#fragment",
        "http://127.0.0.1:8000/v1/chat/completions",
        "http://192.0.2.1:1234/v1",
    ],
)
def test_require_explicit_loopback(url):
    with pytest.raises(ValueError):
        Target.loopback(url, MODEL_ID)


def test_invalid_options_never_start_service():
    for args in (
        dict(local_url=URL),
        dict(local_model=MODEL_ID),
        dict(local_url=URL, local_model=""),
        dict(local_url=URL, local_model="<script>"),
        dict(online=True, local_url=URL, local_model=MODEL_ID),
    ):
        with pytest.raises(ValueError), application(**args):
            pytest.fail("unexpected service")
    with pytest.raises(GLMError):
        Live("fake-key", target=Target.loopback(URL, MODEL_ID))


def test_bad_receipt_and_redirect(service):
    model = Live(target=Target.loopback(service.url, MODEL_ID))
    try:
        service.status = 307
        with pytest.raises(GLMError, match="307"):
            model.transact("extract", "借期", {})
        assert len(service.calls) == 1
        service.status = 200
        service.reply["model"] = "wrong"
        with pytest.raises(GLMError, match="本地模型"):
            model.transact("extract", "借期", {})
        service.reply["model"] = MODEL_ID
        service.reply["usage"] = {"total_tokens": -1}
        with pytest.raises(GLMError):
            model.transact("extract", "借期", {})
        service.reply["usage"] = {"total_tokens": 71}
        assert model.transact("extract", "借期", {})[1] == 71
    finally:
        model.close()


def test_incomplete_usage_is_unknown():
    task = Task(None, None)
    task.record_usage(20)
    task.record_usage(None)
    task.record_usage(9)
    assert task.tokens is None
