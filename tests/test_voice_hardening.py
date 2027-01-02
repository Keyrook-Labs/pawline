"""Wave 38: Voice production hardening (markdown sanitization, TTS/STT env overrides, <Say> voice safety)."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from server.config import Settings, load_settings
from server.llm import OpenAIEngine, clean_spoken_text
from server.session import CallSession
from server.twiml import dial_status_twiml, handoff_twiml, vet_whisper_twiml, voice_twiml


def test_clean_spoken_text_strips_markdown_but_preserves_clinical_units_and_accents():
    raw = (
        "### Urgent Triage\n"
        "- Give **zero** home remedies (`42.5 mg/kg` is *CRITICAL*).\n"
        "1. Read [ASPCA Guide](https://aspca.org/poison) or call 888-426-4435.\n"
        "```text\nNo le provoque el vómito — ¿bebió agua del florero?\n```"
    )
    cleaned = clean_spoken_text(raw)
    assert "**" not in cleaned
    assert "*" not in cleaned
    assert "`" not in cleaned
    assert "###" not in cleaned
    assert "https://" not in cleaned
    assert "42.5 mg/kg" in cleaned
    assert "888-426-4435" in cleaned
    assert "ASPCA Guide" in cleaned
    assert "No le provoque el vómito" in cleaned
    assert "¿bebió agua del florero?" in cleaned


def test_model_reply_strips_markdown_before_tts():
    engine = OpenAIEngine(Settings(llm_provider="openai", openai_api_key="test-key"))
    session = CallSession(session_id="CA1", caller="+15550001111", mode="twilio")
    turn = engine._model_reply(
        session,
        tools=None,
        reply="**Important:** Call your vet today (`14.2 mg/kg` for *Biscuit*).",
        handoff_before=None,
        owed=False,
    )
    assert "**" not in turn.text
    assert "`" not in turn.text
    assert "*" not in turn.text
    assert "14.2 mg/kg" in turn.text
    assert "Biscuit" in turn.text


def test_twiml_env_overrides_and_say_voice_safety(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "ElevenLabs")
    monkeypatch.setenv("TRANSCRIPTION_PROVIDER", "Deepgram")
    monkeypatch.setenv("SPEECH_MODEL", "nova-3-general")
    monkeypatch.setenv("TTS_VOICE_EN", "UgBBYS2sOqTuMpoF3BR0-1.0_0.5_0.8")
    monkeypatch.setenv("TTS_VOICE_ES", "EXAVITQu4vr4xnSDxMaL-1.0_0.5_0.8")

    settings = load_settings()
    xml = voice_twiml(settings, "https://pawline.example", "wss://pawline.example")
    root = ET.fromstring(xml)
    relay = root.find(".//ConversationRelay")
    assert relay is not None
    assert relay.attrib["ttsProvider"] == "ElevenLabs"
    assert relay.attrib["voice"] == "UgBBYS2sOqTuMpoF3BR0-1.0_0.5_0.8"
    assert relay.attrib["transcriptionProvider"] == "Deepgram"
    assert relay.attrib["speechModel"] == "nova-3-general"

    langs = {el.attrib["code"]: el.attrib for el in relay.findall("Language")}
    assert langs["en-US"]["ttsProvider"] == "ElevenLabs"
    assert langs["es-US"]["voice"] == "EXAVITQu4vr4xnSDxMaL-1.0_0.5_0.8"
    assert langs["es-US"]["transcriptionProvider"] == "Deepgram"

    # Twilio <Say> does not accept ElevenLabs IDs; whisper and fallback must stay on Google Neural2.
    whisper = ET.fromstring(vet_whisper_twiml(settings, "Priority one lily exposure.", "https://pawline.example/resp"))
    assert whisper.find(".//Say").attrib["voice"] == "Google.en-US-Neural2-F"
    handoff = ET.fromstring(handoff_twiml(settings, "https://pawline.example", {"reason": "er_vet_handoff", "language": "es-US"}))
    assert handoff.find(".//Say").attrib["voice"] == "Google.es-US-Neural2-A"
    status = ET.fromstring(dial_status_twiml(settings, False, {"caseId": "PL-100"}, spanish=False))
    assert status.find(".//Say").attrib["voice"] == "Google.en-US-Neural2-F"


def test_dockerfile_forwards_proxy_headers():
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "--proxy-headers" in dockerfile
    assert "--forwarded-allow-ips" in dockerfile
