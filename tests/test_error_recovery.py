"""Wave 13: Graceful Twilio ConversationRelay error-frame recovery, redaction, and storm throttling."""

from __future__ import annotations

from fastapi.testclient import TestClient

from server.config import Settings
from server.main import create_app


def _collect(ws):
    frames = []
    while True:
        f = ws.receive_json()
        frames.append(f)
        if f.get("type") == "text" and f.get("last"):
            return frames


def _setup(sid: str, lang: str | None = None) -> dict:
    frame = {
        "type": "setup",
        "sessionId": "VX" + sid[4:],
        "callSid": sid,
        "from": "browser-sim",
        "to": "pawline",
        "direction": "inbound",
    }
    if lang:
        frame["customParameters"] = {"language": lang}
    return frame


def test_error_frame_speaks_bilingual_recovery_redacts_secrets_and_throttles_storm(tmp_path):
    now = [100.0]
    settings = Settings(db_path=tmp_path / "pawline.db", llm_provider="mock")
    app = create_app(settings, timer=lambda: now[0])
    with TestClient(app) as client:
        # 1. English call: error with URL + phone -> redacted + calm EN recovery + anti-storm throttle
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(_setup("SIM-err-en"))
            _collect(ws)

            ws.send_json({
                "type": "error",
                "code": 64101,
                "description": "STT failed for +12065550199 at https://secret.example/token=abc",
            })
            frames = _collect(ws)
            spoken = "".join(f["token"] for f in frames if f.get("type") == "text")
            assert "line broke up" in spoken.lower()
            assert "keypad" in spoken.lower()

            # Rapid duplicate error inside 3s cooldown is suppressed (no TTS storm)
            now[0] += 0.5
            ws.send_json({"type": "error", "code": 64101, "description": "duplicate glitch"})

        snap = client.get("/api/sessions/SIM-err-en").json()
        sys_lines = [t["text"] for t in snap["transcript"] if t["role"] == "system"]
        assert any("[redacted]" in line for line in sys_lines)
        assert not any("2065550199" in line or "secret.example" in line for line in sys_lines)
        assert snap["voiceTelemetry"]["errorRecoveryCount"] == 1
        assert len(snap["voiceTelemetry"]["errorRecoveries"]) == 1

        # 2. Spanish call: caller speaks Spanish (switching session.language to es-US), then glitch speaks Spanish
        now[0] += 10.0
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(_setup("SIM-err-es"))
            _collect(ws)
            ws.send_json({"type": "prompt", "voicePrompt": "En español por favor, mi perro comió chocolate", "lang": "es-US", "last": True})
            _collect(ws)
            now[0] += 5.0
            ws.send_json({"type": "error", "code": 64102, "description": "audio dropout"})
            es_frames = _collect(ws)
            es_spoken = "".join(f["token"] for f in es_frames if f.get("type") == "text")
            if "se cortó" not in es_spoken.lower():
                es_frames = _collect(ws)
                es_spoken = "".join(f["token"] for f in es_frames if f.get("type") == "text")
            assert "se cortó" in es_spoken.lower()
            assert "teclado" in es_spoken.lower()


def test_error_frame_redacts_gemini_key_and_partial_sid_before_truncation(tmp_path):
    settings = Settings(db_path=tmp_path / "pawline.db", llm_provider="mock", gemini_api_key="AIzaSyFakeKeyValueForUnitTest987654")
    app = create_app(settings)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(_setup("SIM-err-redact"))
            _collect(ws)
            prefix = "Upstream TTS timeout after retries: " + ("x" * 70)
            ws.send_json({
                "type": "error",
                "code": 64109,
                "description": f"{prefix} AIzaSyFakeKeyValueForUnitTest987654 CA1234567890abcdef1234567890abcd Bearer tok_secret_999999",
            })
            _collect(ws)

        snap = client.get("/api/sessions/SIM-err-redact").json()
        sys_lines = [t["text"] for t in snap["transcript"] if t["role"] == "system"]
        joined = "\n".join(sys_lines)
        assert "AIzaSyFakeKey" not in joined
        assert "CA1234567890" not in joined
        assert "tok_secret" not in joined
        assert "[redacted]" in joined or "••" in joined



def test_diagnostics_are_sanitized_before_frame_storage_and_export(tmp_path):
    app = create_app(Settings(db_path=str(tmp_path / "errors.db"), llm_provider="mock"))
    with TestClient(app) as client:
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(_setup("SIM-frame") | {"customParameters": {"Authorization": "opaque-private-value"}})
            _collect(ws)
            ws.send_json({"type": "error", "description": "Bearer private-token https://private.example/test",
                          "headers": {"Other": "opaque-private-value"}})
            _collect(ws)
        for suffix in ("", "/audit"):
            raw = client.get("/api/sessions/SIM-frame" + suffix).text
            assert all(v not in raw for v in ("private-token", "private.example", "opaque-private-value"))
