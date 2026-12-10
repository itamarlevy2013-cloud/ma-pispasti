"""Local web page for "מה פספסתי?".

Run:  python -m mapispasti.web
Then open http://127.0.0.1:8765 (opens automatically).

The server listens only on this computer (127.0.0.1). Uploaded chats are kept
in memory only (never written to disk) and are lost when the server stops.
Python standard library only: nothing extra to install for the page.

API:
  POST /api/upload     body: the raw file (.txt or .zip)
                       -> {chat_id, format, senders, first_date, last_date, message_count}
  POST /api/summarize  body: {"chat_id", "me", "since": "YYYY-MM-DD" | null}
                       -> the summary JSON (see summarize.py)
  POST /api/ics        body: {"items": [{title, date, time, location, description}]}
                       -> a calendar file (.ics) to import
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import summarize as S
from .ics import IcsError, build_ics
from .parser import ChatParseError, ParsedChat, parse_bytes

STATIC = Path(__file__).resolve().parent / "static"
MAX_UPLOAD = 100 * 1024 * 1024   # 100 MB (a zip with media can be large)
MAX_CHATS = 20                   # chats kept in memory; oldest dropped first


class ChatStore:
    """Parsed chats in memory, by a random id."""

    def __init__(self):
        self._chats: dict[str, ParsedChat] = {}
        self._lock = threading.Lock()

    def add(self, chat: ParsedChat) -> str:
        chat_id = secrets.token_urlsafe(12)
        with self._lock:
            self._chats[chat_id] = chat
            while len(self._chats) > MAX_CHATS:
                self._chats.pop(next(iter(self._chats)))
        return chat_id

    def get(self, chat_id: str) -> ParsedChat | None:
        with self._lock:
            return self._chats.get(chat_id)


def chat_info(chat_id: str, chat: ParsedChat) -> dict:
    msgs = chat.messages
    return {
        "chat_id": chat_id,
        "format": chat.format,
        "senders": chat.senders(),
        "message_count": len(msgs),
        "first_date": msgs[0].date.isoformat() if msgs else None,
        "last_date": msgs[-1].date.isoformat() if msgs else None,
    }


def make_handler(store: ChatStore, engine: str, summarize_fn=S.summarize):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MaPispasti/1.0"

        # ---- helpers
        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:",
            )
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _error(self, status: int, message: str) -> None:
            self._json(status, {"error": message})

        def _body(self) -> bytes | None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_UPLOAD:
                self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "הקובץ גדול מדי")
                return None
            return self.rfile.read(length)

        def _same_origin(self) -> bool:
            # Block other websites from posting to this local server.
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if not self._local_host():
                return False
            return origin is None or origin == f"http://{host}"

        def _local_host(self) -> bool:
            # Only answer requests addressed to this computer (blocks DNS-rebinding tricks).
            host = self.headers.get("Host", "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def log_message(self, fmt, *args):  # keep chat content out of the console
            print(f"[web] {self.command} {self.path.split('?')[0]} -> {args[1] if len(args) > 1 else ''}")

        # ---- routes
        def do_GET(self):
            if not self._local_host():
                return self._error(HTTPStatus.FORBIDDEN, "גישה מותרת רק מהמחשב הזה")
            path = self.path.split("?")[0]
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                     "/style.css": ("style.css", "text/css; charset=utf-8")}
            if path not in files:
                return self._error(HTTPStatus.NOT_FOUND, "לא נמצא")
            name, ctype = files[path]
            self._send(HTTPStatus.OK, (STATIC / name).read_bytes(), ctype)

        def do_POST(self):
            if not self._same_origin():
                return self._error(HTTPStatus.FORBIDDEN, "בקשה ממקור לא מורשה")
            path = self.path.split("?")[0]
            if path == "/api/upload":
                return self._upload()
            if path == "/api/summarize":
                return self._summarize()
            if path == "/api/ics":
                return self._ics()
            self._error(HTTPStatus.NOT_FOUND, "לא נמצא")

        def _upload(self):
            data = self._body()
            if data is None:
                return
            if not data:
                return self._error(HTTPStatus.BAD_REQUEST, "הקובץ ריק")
            try:
                chat = parse_bytes(data)
            except ChatParseError as e:
                return self._error(HTTPStatus.BAD_REQUEST, str(e))
            except (UnicodeDecodeError, ValueError):
                return self._error(HTTPStatus.BAD_REQUEST, "לא הצלחתי לקרוא את הקובץ. זה ייצוא של צ'אט וואטסאפ?")
            if not chat.messages:
                return self._error(HTTPStatus.BAD_REQUEST, "לא נמצאו הודעות בקובץ")
            self._json(HTTPStatus.OK, chat_info(store.add(chat), chat))

        def _summarize(self):
            raw = self._body()
            if raw is None:
                return
            try:
                req = json.loads(raw or b"{}")
                chat = store.get(str(req.get("chat_id", "")))
                me = str(req.get("me") or "")
                since = date.fromisoformat(req["since"]) if req.get("since") else None
            except (json.JSONDecodeError, ValueError, AttributeError):
                return self._error(HTTPStatus.BAD_REQUEST, "בקשה לא תקינה")
            if chat is None:
                return self._error(HTTPStatus.NOT_FOUND, "הצ'אט לא נמצא בזיכרון. העלו את הקובץ שוב.")
            try:
                result = summarize_fn(chat, me, since, engine=engine)
            except S.SummaryError as e:
                return self._error(HTTPStatus.BAD_GATEWAY, str(e))
            self._json(HTTPStatus.OK, result)

        def _ics(self):
            raw = self._body()
            if raw is None:
                return
            try:
                items = json.loads(raw or b"{}").get("items") or []
                body = build_ics(items).encode("utf-8")
            except (json.JSONDecodeError, AttributeError, TypeError):
                return self._error(HTTPStatus.BAD_REQUEST, "בקשה לא תקינה")
            except IcsError as e:
                return self._error(HTTPStatus.BAD_REQUEST, str(e))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="ma-pispasti.ics"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(port: int = 8765, engine: str = "claude-code", open_browser: bool = True, summarize_fn=S.summarize):
    store = ChatStore()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store, engine, summarize_fn))
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    print(f"מה פספסתי? פועל בכתובת {url}  (מנוע: {engine})  | לעצירה: Ctrl+C")
    if open_browser:
        import webbrowser
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nנעצר.")
    finally:
        httpd.server_close()


def _main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="מה פספסתי? דף מקומי")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--engine", choices=S.ENGINES, default="claude-code")
    ap.add_argument("--no-browser", action="store_true", help="לא לפתוח דפדפן אוטומטית")
    args = ap.parse_args()
    serve(args.port, args.engine, not args.no_browser)


if __name__ == "__main__":
    _main()
