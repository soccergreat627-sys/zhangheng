"""Loopback-only web app. No generic file handler, credential forwarding or CORS."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from display62 import decorate
from journal64 import check_sid
from resolve65 import check_label
from settings_zh import MODEL, GLMError

from .store import dump

STATIC = Path(__file__).resolve().parents[1] / "static"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIMES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
ASSETS = {"app.js", "app.css", "mark.svg", "icons.svg", "hall.svg"}


def integer(q, key, default=0):
    if key not in q:
        return default
    v = q[key][0]
    if not re.fullmatch("[0-9]{1,15}", v):
        raise ValueError("无效的页码或定位参数")
    return int(v)


class Handler(BaseHTTPRequestHandler):
    server_version = "Zhangheng/6.8.2"
    sys_version = ""
    timeout = 20

    def log_message(self, *args):
        # URLs can contain customer file names.
        pass

    def send(self, code, obj, mime="application/json; charset=utf-8"):
        if code == 200 and isinstance(obj, dict):
            if "runs" in obj:
                obj = dict(obj, runs=[decorate(r, self.server.view62) for r in obj["runs"]])
            elif "citations" in obj:
                obj = decorate(obj, self.server.view62)
        raw = obj if isinstance(obj, bytes) else dump(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if mime == DOCX:
            self.send_header("Content-Disposition", 'attachment; filename="zhangheng-review.docx"')
        self.end_headers()
        self.wfile.write(raw)

    def authorized(self):
        port = self.server.server_port
        allowed = {f"localhost:{port}", f"127.0.0.1:{port}"}
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return (
            host in allowed
            and (origin is None or origin == "http://" + host)
            and self.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"}
        )

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def deny(self, message):
        self.close_connection = True
        self.send(403, {"error": message})
        self.wfile.flush()
        # On Windows closing with an unread POST body may reset the connection
        # before the caller sees the 403. Discard small bodies without parsing.
        if (
            self.command != "POST"
            or self.headers.get("Transfer-Encoding")
            or self.headers.get("Expect")
        ):
            return
        length = self.headers.get("Content-Length", "")
        if re.fullmatch(r"[0-9]{1,5}", length) and 0 < int(length) <= 65536:
            try:
                self.connection.settimeout(0.2)
                self.rfile.read(int(length))
            except OSError:
                pass

    def dispatch(self, post):
        try:
            if not self.authorized():
                return self.deny("仅允许从本机同源页面访问")
            url = urlsplit(self.path)
            if not post:
                return self.get(url.path, parse_qs(url.query, max_num_fields=8))
            if (
                self.headers.get("X-ZH-Client") != "local"
                or self.headers.get_content_type() != "application/json"
            ):
                return self.deny("请使用本地客户端提交 JSON")
            if (
                self.headers.get("Transfer-Encoding")
                or len(self.headers.get_all("Content-Length", [])) != 1
            ):
                return self.deny("需要明确的请求长度")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.send(413, {"error": "请求为空或过大"})
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            self.send(200, self.post(url.path, data))
        except KeyError:
            self.send(404, {"error": "资源不存在或缺少必要参数"})
        except (UnicodeError, TypeError, json.JSONDecodeError, RecursionError):
            self.send(400, {"error": "请检查请求格式和编码"})
        except ValueError as exc:
            self.send(400, {"error": str(exc)[:200]})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except GLMError as exc:
            return self.send(503, {"error": str(exc)})
        except sqlite3.OperationalError:
            self.send(503, {"error": "资料库繁忙或不可写，请稍后重试"})
        except Exception as exc:
            print("HTTP error", type(exc).__name__, file=sys.stderr)
            self.send(500, {"error": "服务处理失败，请检查本地服务日志"})

    def get(self, path, q):
        srv = self.server
        st = srv.agent.store
        j = st.journal
        lib = srv.library64
        get = lambda key: q.get(key, [""])[0]
        if path == "/api/note-summary":
            return self.send(200, srv.notes.summary())
        if path == "/api/documents":
            name = get("name")
            version = integer(q, "version", None)
            chunks = st.document(name, version)
            # A note must point to a verified active index row, not a display offset.
            # Reject collisions, missing rows and older source versions.
            ids = {}
            for row in srv.view62.docs:
                if row["source"] != name or version is not None and row["version"] != version:
                    continue
                k = (row["locator"], row["text"])
                ids[k] = row["id"] if k not in ids else None
            return self.send(
                200, {"chunks": [dict(c, id=ids.get((c["locator"], c["text"]))) for c in chunks]}
            )
        if path == "/api/compare682":
            from compare682 import compare

            return self.send(
                200,
                compare(
                    lib,
                    get("left"),
                    get("right"),
                    get("q"),
                    integer(q, "limit", 12),
                    integer(q, "a", None),
                    integer(q, "b", None),
                    integer(q, "offset", 0),
                ),
            )
        if path in ("/", "/index.html", "/static/index.html"):
            html = (STATIC / "index.html").read_text(encoding="utf8")
            if srv.temporary:
                html = html.replace("本机保存", "临时模式").replace(
                    "关闭服务后仍保留对话和笔记", "关闭服务后清除本次对话与笔记"
                )
            return self.send(200, html.encode(), MIMES[".html"])
        asset = path.removeprefix("/static/").removeprefix("/")
        if asset in ASSETS:
            return self.send(200, (STATIC / asset).read_bytes(), MIMES[Path(asset).suffix])
        if path == "/api/health":
            return self.send(200, dict(ok=True, version=srv.release, offline=srv.offline))
        if path == "/api/catalog":
            return self.send(
                200,
                dict(
                    snapshot=srv.snapshot,
                    demo=srv.demo,
                    docs=srv.catalog,
                    version=srv.release,
                    model="本地阅览模式" if srv.offline else MODEL,
                    temporary=srv.temporary,
                ),
            )
        if path == "/api/state":
            return self.send(200, dict(public_glm=not srv.offline, sessions=j.sessions()))
        if path == "/api/memory":
            sid = check_sid(get("sid"))
            with srv.agent._sessions[int(sid[-2:], 16) % len(srv.agent._sessions)]:
                result = j.inspect(sid, get("q"), integer(q, "before"))
                snap = j.load(sid)
                if result["blocked"]:
                    result["scopeOnly"] = snap.last_scope
                decision = getattr(snap, "previous_decision", {})
                result["basis661"] = (
                    "等待补充"
                    if snap.trail
                    else "有明确依据"
                    if decision.get("anchored")
                    else "按历史推断"
                    if decision and not snap.dirty and snap.head
                    else "暂未确认"
                )

            return self.send(200, result)
        if re.fullmatch("/api/sessions/[0-9a-f]{32}", path):
            sid = path.split("/")[-1]
            before = integer(q, "before")
            pin = integer(q, "pin")
            # Read the page and its reset boundary together. A draft can bind
            # to one older turn without having to load every intervening page.
            with srv.agent._sessions[int(sid[-2:], 16) % len(srv.agent._sessions)]:
                with j.db() as db:
                    state = j.state(db, sid)
                rows = j.page(sid, before, limit=40)
                if not before and rows and state["floor"] < pin < rows[0]["context"]["turn"]:
                    rows = j.page(sid, pin + 1, limit=1) + rows
            return self.send(200, dict(runs=rows, floor=state["floor"], total=state["n"]))
        if path == "/api/browse":
            return self.send(
                200,
                lib.read(
                    get("key"), get("q"), integer(q, "center", None), integer(q, "offset"), 24
                ),
            )
        if path == "/api/find":
            return self.send(200, lib.catalog(get("q"), integer(q, "offset"), 40))
        if path == "/api/row":
            return self.send(200, lib.row(integer(q, "id")))
        if path == "/api/compare":
            return self.send(
                200, lib.compare(get("left"), get("right"), get("q"), integer(q, "limit", 18))
            )
        if path == "/api/notes":
            return self.send(200, srv.notes.list(get("q"), get("topic")))
        if path == "/api/export":
            fmt = get("fmt")
            binary = srv.notes.export(fmt, get("q"), get("topic"))
            if fmt == "docx":
                return self.send(200, binary, DOCX)
            return self.send(200, binary, "application/octet-stream")
        raise KeyError()

    def post(self, path, data):
        srv = self.server
        agent = srv.agent
        expected_mode = "offline" if srv.offline else "online"
        if (
            self.headers.get("X-ZH-Snapshot") != srv.snapshot
            or self.headers.get("X-ZH-Mode") != expected_mode
        ):
            raise ValueError("工作台已重启或模式已变化，请刷新页面并核对文件库后重试。")
        if path == "/api/ask":
            if "expected_turn" not in data:
                if set(data) - {"question", "session_id"}:
                    raise ValueError("请求参数不正确")
                with srv.slots:
                    return agent.ask(question=data["question"], session_id=data.get("session_id"))
            if set(data) != {"question", "session_id", "expected_turn"}:
                raise ValueError("请求参数不正确")
            sid = check_sid(data["session_id"])
            # Serialize with other asks, including clear in a different tab.
            with srv.slots:
                with agent.store.journal.db() as db:
                    latest = agent.store.journal.state(db, sid)["n"]
                if type(data["expected_turn"]) is not int or data["expected_turn"] != latest:
                    raise ValueError("会话已更新，请刷新并核对上下文后再发送。")
                return agent.ask(question=data["question"], session_id=sid)
        if path == "/api/notes":
            if data["action"] == "add":
                return srv.notes.add(data["row"], data.get("note", ""), data.get("topic", ""))
            if data["action"] == "edit":
                return srv.notes.update(
                    data["id"], data["note"], data["topic"], data.get("expected")
                )
            if data["action"] == "remove":
                srv.notes.remove(data["id"], data.get("expected"))
                return dict(ok=True)
            raise ValueError("未知笔记操作")
        if path == "/api/alias":
            sid = check_sid(data["sid"])
            label = data["name"]
            if data.get("action") == "save" and check_label(label) in agent.store.router.exact:
                raise ValueError("不能使用文件的正式名称作为简称")
            with agent._sessions[int(sid[-2:], 16) % len(agent._sessions)]:
                if data.get("action") not in ("save", "remove"):
                    raise ValueError("操作无效")
                agent.store.journal.change(sid, data["project"], label, data["action"] == "remove")
            return dict(ok=True)
        if path in ("/api/delete", "/api/rename"):
            sid = check_sid(data["sid"])
            with agent._sessions[int(sid[-2:], 16) % len(agent._sessions)]:
                if path == "/api/delete":
                    agent.store.journal.delete(sid)
                else:
                    agent.store.journal.rename(sid, data["title"])
            return dict(ok=True, sessions=agent.store.sessions())
        raise KeyError()


def server(agent, port):
    web = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    web.agent = agent
    web.slots = threading.BoundedSemaphore(1 if agent.model else 6)
    return web
