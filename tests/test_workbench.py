"""Exercise the real HTTP stack, graph, journal and exporters against isolated snapshots."""

import json
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from io import BytesIO
from urllib.parse import urlencode
from zipfile import ZipFile

import pytest

from benchmark.cases import GRANT, KIT, NEW, OLD
from benchmark.run import LocalClient, replay
from launch import application


@contextmanager
def running(**kw):
    with application(**kw) as srv:
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            api = LocalClient(f"http://127.0.0.1:{srv.server_port}")
            api("catalog")
            yield api, srv
        finally:
            srv.shutdown()
            thread.join(5)
            assert not thread.is_alive()


@pytest.fixture
def client():
    with running(temporary=True) as pair:
        yield pair


def request(srv, path, method="GET", data=None, **headers):
    conn = HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
    try:
        conn.request(method, path, json.dumps(data).encode() if data else None, headers)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def test_replay_all_turns(client):
    api, _ = client
    report = replay(api)
    misses = [r for r in report["turns"] if not r["passed"]]
    assert not misses
    assert report["summary"]["total"] >= 26
    assert report["summary"]["calls"] == 0


def test_loopback_boundary(client):
    api, srv = client
    assert api("health")["offline"]
    for path in ["/", "/app.js", "/app.css", "/icons.svg", "/hall.svg", "/mark.svg"]:
        assert request(srv, path)[0] == 200
    for path in ["/LICENSE", "/.git/config", "/../launch.py", "/static/../launch.py", "/api/debug"]:
        assert request(srv, path)[0] == 404
    assert request(srv, "/api/catalog", Host="example.invalid")[0] == 403
    assert request(srv, "/api/state", Origin="https://example.invalid")[0] == 403
    assert request(srv, "/api/state", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(srv, "/api/ask", "POST", {"question": OLD})[0] == 403
    assert not api("state")["sessions"]


def test_compare_has_no_empty_pairs(client):
    api, _ = client
    comparison = api("compare?" + urlencode({"left": OLD, "right": NEW}))
    assert comparison["pairs"]
    assert comparison["total"] >= len(comparison["pairs"])
    assert any(p["status"] == "changed" for p in comparison["pairs"])
    for pair in comparison["pairs"]:
        assert pair["left"]["text"] and pair["right"]["text"]


def test_memory_rejects_stale_turn_and_isolates_sessions(client):
    api, _ = client
    first = api("ask", {"question": GRANT})
    other = api("ask", {"question": KIT})
    sid = first["session_id"]
    question = dict(question="第四条原文", session_id=sid, expected_turn=1)
    result = api("ask", question)
    assert result["citations"] and all(c["project"] == GRANT for c in result["citations"])
    with pytest.raises(ValueError, match="400"):
        api("ask", question)
    assert api("memory?sid=" + sid)["turns"] == 2
    assert api("memory?sid=" + other["session_id"])["turns"] == 1
    assert len(api("sessions/" + sid)["runs"]) == 2
    api("delete", {"sid": sid})
    assert [s["id"] for s in api("state")["sessions"]] == [other["session_id"]]


def test_note_versions_export_and_injection(client):
    api, srv = client
    row = api("ask", {"question": GRANT})["citations"][0]["id"]
    note = api("notes", dict(action="add", row=row, note="待核", topic="办理"))
    edit = dict(
        action="edit",
        id=note["id"],
        note="<script>test()</script>",
        topic="办理",
        expected=note["updated_at"],
    )
    updated = api("notes", edit)
    with pytest.raises(ValueError, match="400"):
        api("notes", edit)
    assert api("note-summary")["total"] == 1
    status, body = request(srv, "/api/export?fmt=docx")
    assert status == 200
    with ZipFile(BytesIO(body)) as doc:
        assert GRANT in doc.read("word/document.xml").decode()
    status, html = request(srv, "/api/export?fmt=html")
    assert status == 200 and b"<script>test()" not in html and b"&lt;script&gt;" in html
    api("notes", dict(action="remove", id=note["id"], expected=updated["updated_at"]))
    assert not api("notes")["items"]


def test_revision_bound_storage(tmp_path):
    home = tmp_path / "history"
    source = tmp_path / "文库"
    source.mkdir()
    doc = source / "示例研讨规则.txt"
    doc.write_text("第一章 总则\n第一条 参会人员均应提前登记。", encoding="utf8")
    with running(home=home, source=source) as (api, _):
        assert not api("catalog")["demo"]
        result = api("ask", {"question": doc.stem})
        api("notes", dict(action="add", row=result["citations"][0]["id"]))
    with running(home=home, source=source) as (api, _):
        assert api("state")["sessions"][0]["id"] == result["session_id"]
        assert api("note-summary")["total"] == 1
    doc.write_text("第一章 总则\n第一条 现场报到。", encoding="utf8")
    with running(home=home, source=source) as (api, _):
        assert not api("state")["sessions"]
        assert api("note-summary")["total"] == 0


def test_online_requires_explicit_key(monkeypatch):
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ZHIPU_API_KEY"), application(online=True):
        pytest.fail("should not start")


def test_reject_stale_browser(client):
    api, srv = client
    headers = {
        "X-ZH-Client": "local",
        "Content-Type": "application/json",
        "X-ZH-Mode": "offline",
        "X-ZH-Snapshot": api.snapshot,
    }
    for field, replacement in [("X-ZH-Mode", "online"), ("X-ZH-Snapshot", "f" * 32)]:
        status, _ = request(
            srv, "/api/ask", "POST", {"question": KIT}, **{**headers, field: replacement}
        )
        assert status == 400
    assert not api("state")["sessions"]


def test_memory_panel_has_aliases_before_and_after_edits(client):
    api, _ = client
    run = api("ask", {"question": GRANT})
    sid = run["session_id"]
    endpoint = "memory?sid=" + sid
    memory = api(endpoint)
    assert memory["aliases"] == []
    assert "scope_basis" in memory and memory["pending_scope"]["count"] == 0
    command = dict(sid=sid, project=GRANT, name="交流资助")
    api("alias", {**command, "action": "save"})
    assert api(endpoint)["aliases"] == [{"name": "交流资助", "project": GRANT}]
    api("alias", {**command, "action": "remove"})
    assert not api(endpoint)["aliases"]


def test_mode_history_isolation(tmp_path, monkeypatch):
    from unittest.mock import patch

    monkeypatch.setenv("ZHIPU_API_KEY", "placeholder")
    with running(home=tmp_path) as (api, _):
        row = api("ask", {"question": KIT})["citations"][0]
        api("notes", dict(action="add", row=row["id"]))
    for mode in (
        dict(online=True),
        dict(local_url="http://127.0.0.1:11434/v1", local_model="tiny"),
    ):
        with patch("engine.models.reader.Live._send", side_effect=AssertionError("no requests")):
            with running(home=tmp_path, **mode) as (api, _):
                assert api("state")["sessions"] == []
                assert api("note-summary")["total"] == 0
    with running(home=tmp_path) as (api, _):
        assert len(api("state")["sessions"]) == 1
        assert api("note-summary")["total"] == 1
