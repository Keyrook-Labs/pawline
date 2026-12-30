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
