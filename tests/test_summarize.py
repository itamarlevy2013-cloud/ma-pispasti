"""Tests for the summarize step. They use a fake client: no API key, no network.
They check what we send and how we process the answer, not the model's quality."""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from mapispasti import summarize as S
from mapispasti.parser import parse_file

CHAT = parse_file(Path(__file__).resolve().parent.parent / "samples" / "demo_android.txt")


class FakeStream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.response


class FakeClient:
    def __init__(self, data=None, stop_reason="end_turn", text=None):
        self.calls = []
        text = text if text is not None else json.dumps(data, ensure_ascii=False)
        self.response = SimpleNamespace(
            stop_reason=stop_reason,
            model=S.MODEL,
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=1234, output_tokens=567),
        )
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.response)


MODEL_ANSWER = {
    "events": [
        {"title": "אסיפת הורים", "date": "2026-12-21", "time": "19:00", "location": "בכיתה", "details": "",
         "date_expression": "ביום שני 21.12", "date_note": "", "source_ids": [28, 27]},
        {"title": "טיול שנתי לירושלים", "date": "2026-12-10", "time": "07:30", "location": "ירושלים",
         "details": "כובע ו-2 בקבוקי מים", "date_expression": "בשבוע הבא, ביום חמישי",
         "date_note": "נכתב ביום חמישי 3.12", "source_ids": [22]},
        {"title": "משהו בלי תאריך", "date": "not-a-date", "time": "25:99", "location": None, "details": "",
         "date_expression": "", "date_note": "", "source_ids": [999]},
    ],
    "action_items": [
        {"type": "pay", "what": "120 ש״ח לטיול", "amount": "120 ש״ח", "deadline_date": "2026-12-04",
         "deadline_time": "12:00", "deadline_expression": "עד מחר בשעה 12:00", "date_note": "",
         "related_event": "טיול שנתי", "status_hint": "", "source_ids": [22, 22, 26]},
    ],
    "open_questions": [
        {"question": "ללוות בטיול?", "asked_by": "רונית אמא של עומר", "note": "", "source_ids": [24]},
    ],
    "decisions": [
        {"decision": "שובר ב-300 ש״ח למורה", "decided_by": "מיכל - ועד", "source_ids": [15]},
    ],
}


def test_request_uses_model_schema_and_fallback():
    client = FakeClient(MODEL_ANSWER)
    S.summarize(CHAT, "דנה כהן", date(2026, 12, 1), engine="api", client=client)
    call = client.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["output_config"]["format"] == {"type": "json_schema", "schema": S.SCHEMA}
    assert call["thinking"] == {"type": "adaptive"}
    assert call["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in call["betas"]
    user = call["messages"][0]["content"]
    assert '"דנה כהן"' in user


def test_transcript_has_weekday_per_message_and_context_section():
    transcript, period = S.build_transcript(CHAT, date(2026, 12, 1))
    assert period[0].id == 19
    assert "=== הקשר" in transcript
    ctx, main = transcript.split("=== ההודעות לסיכום ===")
    assert "#18 | יום שני 30.11.2026 18:00" in ctx   # "מחר המסיבה" -> needs Monday
    assert "#22 | יום חמישי 03.12.2026 16:45" in main
    assert "#19" not in ctx


def test_transcript_without_start_has_no_context():
    transcript, period = S.build_transcript(CHAT, None)
    assert "=== הקשר" not in transcript and len(period) == 30


def test_enrich_attaches_quotes_and_validates():
    out = S.summarize(CHAT, "דנה כהן", date(2026, 12, 1), engine="api", client=FakeClient(MODEL_ANSWER))
    trip, meeting, broken = out["events"]          # sorted by date, undated last
    assert trip["date"] == "2026-12-10" and trip["date_weekday"] == "יום חמישי"
    assert trip["sources"][0]["text"].startswith("הודעה חשובה מבית הספר")
    assert meeting["source_ids"] == [28, 27]
    assert broken["date"] is None and broken["time"] is None
    assert broken["unverified"] and broken["sources"] == []

    pay = out["action_items"][0]
    assert pay["source_ids"] == [22, 26]           # duplicates removed
    assert pay["deadline_date_weekday"] == "יום שישי"
    assert out["decisions"][0]["sources"][0]["sender"] == "מיכל - ועד"
    assert out["meta"]["message_count"] == 12 and out["meta"]["input_tokens"] == 1234


def test_unknown_name_is_rejected_before_calling_api():
    client = FakeClient(MODEL_ANSWER)
    with pytest.raises(S.SummaryError, match="לא נמצא"):
        S.summarize(CHAT, "מישהו אחר", engine="api", client=client)
    assert client.calls == []


def test_no_messages_after_start():
    with pytest.raises(S.SummaryError, match="אין הודעות"):
        S.summarize(CHAT, "דנה כהן", date(2027, 1, 1), engine="api", client=FakeClient(MODEL_ANSWER))


@pytest.mark.parametrize("stop,match", [("refusal", "סירב"), ("max_tokens", "נקטע")])
def test_bad_stop_reasons(stop, match):
    with pytest.raises(S.SummaryError, match=match):
        S.summarize(CHAT, "דנה כהן", engine="api", client=FakeClient(MODEL_ANSWER, stop_reason=stop))


def test_invalid_json():
    with pytest.raises(S.SummaryError, match="JSON"):
        S.summarize(CHAT, "דנה כהן", engine="api", client=FakeClient(text="{oops"))


def test_schema_is_strict():
    def walk(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
            for p in node["properties"].values():
                walk(p)
        if node.get("type") == "array":
            walk(node["items"])
    walk(S.SCHEMA)


# ---------- Claude Code engine (subscription) ----------

class FakeRunner:
    """Stands in for subprocess.run(["claude", "-p", ...])."""

    def __init__(self, out: dict | None = None, stdout: str | None = None, stderr: str = ""):
        self.stdout = stdout if stdout is not None else json.dumps(out, ensure_ascii=False)
        self.stderr = stderr
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        return SimpleNamespace(stdout=self.stdout, stderr=self.stderr, returncode=0)


def cli_success(data):
    return {
        "type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
        "result": json.dumps(data, ensure_ascii=False), "structured_output": data,
        "usage": {"input_tokens": 3, "cache_creation_input_tokens": 4000, "cache_read_input_tokens": 0,
                  "output_tokens": 900},
        "modelUsage": {"claude-sonnet-5-5": {}},
    }


def test_claude_code_is_default_and_builds_safe_command():
    runner = FakeRunner(cli_success(MODEL_ANSWER))
    out = S.summarize(CHAT, "דנה כהן", date(2026, 12, 1), runner=runner)
    cmd, kwargs = runner.calls[0]
    assert cmd[1] == "-p"
    flag = lambda name: cmd[cmd.index(name) + 1]
    assert flag("--model") == "claude-sonnet-5-5"
    assert json.loads(flag("--json-schema")) == S.SCHEMA
    assert flag("--tools") == ""                     # no tools at all
    # Windows-safe command line: every argument is short, single-line ASCII without cmd.exe specials
    for arg in cmd[1:]:
        assert arg.isascii() and not any(c in arg for c in "\n<>&|^%"), arg[:80]
    assert flag("--system-prompt") == S.CLI_SYSTEM_PROMPT
    assert kwargs["input"].startswith("<instructions>") and S.SYSTEM_PROMPT in kwargs["input"]
    assert "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd
    assert "דנה כהן" in kwargs["input"]              # chat goes via stdin, not the command line
    assert kwargs["cwd"] and kwargs["timeout"] == S.CLI_TIMEOUT
    assert out["meta"]["engine"] == "claude-code"
    assert out["meta"]["input_tokens"] == 4003 and out["meta"]["output_tokens"] == 900
    assert out["events"][0]["sources"][0]["id"] == 22


def test_claude_code_falls_back_to_result_text():
    data = cli_success(MODEL_ANSWER)
    del data["structured_output"]
    out = S.summarize(CHAT, "דנה כהן", runner=FakeRunner(data))
    assert len(out["decisions"]) == 1


def test_claude_code_not_logged_in():
    err = {"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"}
    with pytest.raises(S.SummaryError, match="התחברו"):
        S.summarize(CHAT, "דנה כהן", runner=FakeRunner(err))


def test_claude_code_garbage_output():
    with pytest.raises(S.SummaryError, match="boom"):
        S.summarize(CHAT, "דנה כהן", runner=FakeRunner(stdout="", stderr="boom"))
