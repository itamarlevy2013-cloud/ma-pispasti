"""Tests for the local web server. A fake summarize function stands in for Claude."""

import io
import json
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from mapispasti import summarize as S
from mapispasti import web

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
ANDROID = (SAMPLES / "demo_android.txt").read_bytes()


@pytest.fixture(scope="module")
def server():
    calls = []

    def fake_summarize(chat, me, since, engine):
        calls.append({"me": me, "since": since, "engine": engine, "n": len(chat.messages)})
        if me == "boom":
            raise S.SummaryError("Claude Code נכשל: בדיקה")
        return {"events": [], "action_items": [], "open_questions": [], "decisions": [], "meta": {"me": me}}

    httpd = web.ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(web.ChatStore(), "claude-code", fake_summarize))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", calls
    httpd.shutdown()


def request(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def post_json(base, path, obj, **kw):
    status, body, _ = request(base + path, json.dumps(obj).encode(), {"Content-Type": "application/json"}, **kw)
    return status, json.loads(body)


def upload(base, data):
    status, body, _ = request(base + "/api/upload", data, {"Content-Type": "application/octet-stream"})
    return status, json.loads(body)


def test_serves_page_and_assets(server):
    base, _ = server
    status, body, headers = request(base + "/")
    assert status == 200 and 'dir="rtl"' in body.decode()
    assert "Content-Security-Policy" in headers
    for asset in ("/app.js", "/style.css"):
        assert request(base + asset)[0] == 200
    assert request(base + "/../web.py")[0] == 404


def test_upload_txt_returns_senders_and_range(server):
    base, _ = server
    status, info = upload(base, ANDROID)
    assert status == 200
    assert info["format"] == "android" and info["message_count"] == 30
    assert info["senders"][0] == "מיכל - ועד" and "דנה כהן" in info["senders"]
    assert (info["first_date"], info["last_date"]) == ("2026-11-22", "2026-12-09")


def test_upload_zip_like_iphone_export(server):
    base, _ = server
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("_chat.txt", (SAMPLES / "demo_ios.txt").read_bytes())
        zf.writestr("00000012-PHOTO.jpg", b"\xff\xd8")
    status, info = upload(base, buf.getvalue())
    assert status == 200 and info["format"] == "ios" and info["message_count"] == 30


def test_upload_rejects_non_whatsapp(server):
    base, _ = server
    status, info = upload(base, "סתם טקסט".encode())
    assert status == 400 and "וואטסאפ" in info["error"]
    assert upload(base, b"")[0] == 400


def test_summarize_flow(server):
    base, calls = server
    _, info = upload(base, ANDROID)
    status, out = post_json(base, "/api/summarize", {"chat_id": info["chat_id"], "me": "דנה כהן", "since": "2026-12-01"})
    assert status == 200 and out["meta"]["me"] == "דנה כהן"
    assert calls[-1]["since"].isoformat() == "2026-12-01" and calls[-1]["engine"] == "claude-code"


def test_summarize_errors(server):
    base, _ = server
    assert post_json(base, "/api/summarize", {"chat_id": "nope", "me": "x"})[0] == 404
    assert post_json(base, "/api/summarize", {"chat_id": "x", "since": "not-a-date"})[0] == 400
    _, info = upload(base, ANDROID)
    status, out = post_json(base, "/api/summarize", {"chat_id": info["chat_id"], "me": "boom"})
    assert status == 502 and "בדיקה" in out["error"]


def test_blocks_other_websites(server):
    base, _ = server
    status, _, _ = request(base + "/api/upload", ANDROID, {"Origin": "https://evil.example"})
    assert status == 403
    status, _, _ = request(base + "/", headers={"Host": "evil.example"})
    assert status == 403


def test_ics_download(server):
    base, _ = server
    body = json.dumps({"items": [{"title": "טיול", "date": "2026-12-10", "time": "07:30"}]}).encode()
    status, data, headers = request(base + "/api/ics", body, {"Content-Type": "application/json"})
    assert status == 200 and headers["Content-Type"].startswith("text/calendar")
    assert "attachment" in headers["Content-Disposition"]
    assert "SUMMARY:טיול" in data.decode("utf-8")
    assert post_json(base, "/api/ics", {"items": []})[0] == 400
