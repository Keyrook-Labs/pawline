"""Interim captions and the shared automatic/manual caller check-in path."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from server.config import load_settings
from server.main import create_app

SIM = "/ws/relay?sim=1"
SID = "SIM-turn-taking"
DRILL = {"type": "info", "event": "silence_timeout"}


class Socket:
    """ASGI WebSocket with bounded reads and an observable disconnect."""

    def __init__(self):
        self.inbound = asyncio.Queue()
        self.outbound = asyncio.Queue()

    def send(self, frame):
        self.inbound.put_nowait({"type": "websocket.receive", "text": json.dumps(frame)})

    async def receive(self):
        msg = await asyncio.wait_for(self.outbound.get(), 2)
        assert msg["type"] == "websocket.send", msg
        return json.loads(msg["text"])

    async def snapshot(self):
        return (await self.receive())["session"]

    async def speech(self):
        text = []
        while True:
            frame = await self.receive()
            if frame["type"] == "text":
                text.append(frame["token"])
                if frame["last"]:
                    return "".join(text), frame["lang"]

    async def no_frame(self, seconds=0.03):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(self.outbound.get(), seconds)


@asynccontextmanager
async def websocket(app, url):
    path, _, query = url.partition("?")
    socket = Socket()
    socket.inbound.put_nowait({"type": "websocket.connect"})
    task = asyncio.create_task(app({
        "type": "websocket", "path": path, "query_string": query.encode(), "headers": [], "scheme": "ws",
        "subprotocols": [], "asgi": {"version": "3.0", "spec_version": "2.4"},
    }, socket.inbound.get, socket.outbound.put))
    try:
        assert (await asyncio.wait_for(socket.outbound.get(), 2))["type"] == "websocket.accept"
        yield socket
    finally:
        socket.inbound.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, 2)


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    @asynccontextmanager
    async def open_app(silence=0):
        monkeypatch.setenv("PAWLINE_SILENCE_REPROMPT_SEC", str(silence))
        monkeypatch.setenv("PAWLINE_DB_PATH", str(tmp_path / "turn-taking.db"))
        settings = load_settings()
        settings.llm_provider = "mock"
        settings.validate_signature = False
        settings.allow_simulator = True
        settings.console_api_key = None
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            yield app

    return open_app


async def setup(relay, sid=SID):
    relay.send({"type": "setup", "callSid": sid})
    await relay.speech()


async def prompt(relay, text, *, last=True):
    relay.send({"type": "prompt", "voicePrompt": text, "last": last})
    if last:
        return await relay.speech()


async def verify_pet(relay, pin="2409"):
    for digit in pin:
        relay.send({"type": "dtmf", "digit": digit})
    await relay.speech()


@pytest.mark.parametrize("path,sid", [(SIM, SID), ("/ws/relay", "CA" + "a5" * 16)])
async def test_partial_caption_is_scrubbed_before_storage_and_clears_before_final_turn(make_app, monkeypatch, path, sid):
    async with make_app() as app, websocket(app, f"/ws/console/{sid}") as console, websocket(app, path) as relay:
        handled = []
        handle = app.state.engine.handle_prompt

        def record_prompt(session, text, tools):
            handled.append(text)
            return handle(session, text, tools)

        monkeypatch.setattr(app.state.engine, "handle_prompt", record_prompt)
        assert (await console.receive())["type"] == "waiting"
        await setup(relay, sid)
        baseline = await console.snapshot()
        account = "AC" + "d4" * 16
        phone, url, email, key = "+1 (206) 555-0181", "https://private.example/secret", "owner@example.com", "sk-test-private-token"
        secret_fragments = ("７", "82", "839", "six", phone, "0181", url, "private.example", email, key, account, "d4d4")
        await prompt(
            relay, f"My dog ate chocolate. PIN ７, code 82. 839. Código six. {phone} {url} {email} {key} for\u200b{account}",
            last=False,
        )
        interim = await console.snapshot()
        caption = interim["partialPrompt"]
        assert caption.startswith("My dog ate chocolate. PIN •, code ••. •••. Código ••••.")
        session = app.state.registry.latest()
        assert session.partial_prompt == caption
        assert interim["transcript"] == baseline["transcript"]
        assert interim["voiceTelemetry"] == baseline["voiceTelemetry"]
        assert session.frames[-1]["data"] == {"type": "prompt", "last": False}
        for fragment in secret_fragments:
            assert fragment not in caption
            assert fragment not in json.dumps(session.history, ensure_ascii=False)
        assert handled == []
        assert app.state.db.conn.execute("SELECT count(*) FROM tool_calls").fetchone()[0] == 0
        await relay.no_frame()

        final = "My dog ate chocolate"
        await prompt(relay, final)
        cleared = await console.snapshot()
        assert cleared["partialPrompt"] is None
        assert cleared["transcript"][-1]["text"] == final
        assert (await console.snapshot())["voiceTelemetry"]["turns"][-1]["kind"] == "speech"
        assert handled == [final]
        assert session.partial_prompt is None


@pytest.mark.parametrize("frame", [
    {"type": "dtmf", "digit": "2"},
    {"type": "interrupt", "utteranceUntilInterrupt": "", "durationUntilInterruptMs": 0},
    {"type": "hangup"},
    None,
])
async def test_partial_caption_clears_on_keypad_interrupt_and_call_end(make_app, frame):
    async with make_app() as app, websocket(app, f"/ws/console/{SID}") as console:
        await console.receive()
        async with websocket(app, SIM) as relay:
            await setup(relay)
            await console.snapshot()
            await prompt(relay, "PIN 2", last=False)
            assert (await console.snapshot())["partialPrompt"] == "PIN •"
            if frame:
                relay.send(frame)
                assert (await console.snapshot())["partialPrompt"] is None
        assert app.state.registry.latest().partial_prompt is None
        if frame is None:
            ended = await console.snapshot()
            assert ended["status"] == "ended" and ended["partialPrompt"] is None


@pytest.mark.parametrize("trigger", ["timer", "drill"])
@pytest.mark.parametrize("language,context,phrase", [
    ("en-US", "pin", "four-digit clinic PIN"),
    ("es-US", "intake", "cuánto pesa aproximadamente"),
])
async def test_timer_and_drill_share_bilingual_check_ins_and_two_nudge_cap(make_app, trigger, language, context, phrase):
    async with make_app(0.15 if trigger == "timer" else 0) as app, websocket(app, SIM) as relay:
        await setup(relay)
        session = app.state.registry.latest()
        if language == "es-US":
            await prompt(relay, "En español por favor")
            await verify_pet(relay)
        if trigger == "drill":
            await relay.no_frame(0.18)
        for _ in range(2):
            if trigger == "drill":
                relay.send(DRILL)
            spoken, lang = await relay.speech()
            assert lang == language and phrase in spoken
        relay.send(DRILL)
        await relay.no_frame(0.22)
        telemetry = session.voice_telemetry.snapshot()
        assert telemetry["silenceRepromptCount"] == 2
        assert [(r["trigger"], r["context"], r["lang"]) for r in telemetry["silenceReprompts"]] == [
            (trigger, context, language), (trigger, context, language),
        ]
        assert session.consecutive_silence_reprompts == 2


@pytest.mark.parametrize("activity", ["speech", "dtmf", "interrupt"])
async def test_caller_activity_resets_the_cap_but_interim_speech_does_not(make_app, activity):
    async with make_app() as app, websocket(app, SIM) as relay:
        await setup(relay)
        for _ in range(2):
            relay.send(DRILL)
            await relay.speech()
        await prompt(relay, "my dog", last=False)
        relay.send(DRILL)
        await relay.no_frame()
        if activity == "speech":
            await prompt(relay, "my dog")
        elif activity == "dtmf":
            relay.send({"type": "dtmf", "digit": "2"})
        else:
            relay.send({"type": "interrupt", "utteranceUntilInterrupt": "Are you still there?", "durationUntilInterruptMs": 1200})
        relay.send(DRILL)
        spoken, _ = await relay.speech()
        assert "Are you still there?" in spoken
        session = app.state.registry.latest()
        assert session.consecutive_silence_reprompts == 1
        assert len(session.voice_telemetry.silence_reprompts) == 3


@pytest.mark.parametrize("language,phrase", [("en-US", "emergency vet"), ("es-US", "veterinario de urgencias")])
async def test_active_er_assessment_gets_emergency_check_in(make_app, language, phrase):
    async with make_app() as app, websocket(app, SIM) as relay:
        await setup(relay)
        if language == "es-US":
            await prompt(relay, "En español por favor")
        await verify_pet(relay)
        await prompt(relay, "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago.")
        session = app.state.registry.latest()
        assert session.assessment["tier"] == "URGENT_ER"
        relay.send(DRILL)
        spoken, lang = await relay.speech()
        assert lang == language and phrase in spoken and "888-426-4435" in spoken
        assert session.voice_telemetry.silence_reprompts[0]["context"] == "emergency"


async def test_silence_skips_pending_and_bridged_handoff_and_stops_on_disconnect(make_app):
    async with make_app(0.15) as app:
        async with websocket(app, SIM) as relay:
            await setup(relay)
            await verify_pet(relay, "6280")
            await prompt(relay, "My cat ate one Easter lily petal five minutes ago")
            session = app.state.registry.latest()
            assert session.transfer_pending
            relay.send(DRILL)
            await relay.no_frame(0.22)
            await prompt(relay, "She drank the vase water")
            assert (await relay.receive())["type"] == "end"
            relay.send(DRILL)
            await relay.no_frame(0.22)
            assert session.status == "handoff"
        assert session.voice_telemetry.snapshot()["silenceRepromptCount"] == 0
        async with websocket(app, SIM) as relay:
            await setup(relay, "SIM-disconnect")
        disconnected = app.state.registry.latest()
        await asyncio.sleep(0.22)
        assert disconnected.status == "ended"
        assert disconnected.voice_telemetry.snapshot()["silenceRepromptCount"] == 0


async def test_phone_relay_ignores_simulator_silence_drill(make_app):
    async with make_app() as app, websocket(app, "/ws/relay") as relay:
        await setup(relay, "CA" + "d1" * 16)
        relay.send(DRILL)
        await relay.no_frame()
        assert app.state.registry.latest().voice_telemetry.snapshot()["silenceRepromptCount"] == 0


async def test_phone_timer_waits_for_both_speakers_to_finish(make_app):
    async with make_app(0.15) as app, websocket(app, "/ws/relay") as relay:
        await setup(relay, "CA" + "d1" * 16)
        for name in ("agentSpeaking", "clientSpeaking"):
            relay.send({"type": "info", "name": name, "value": "on"})
        await relay.no_frame(0.22)
        relay.send({"type": "info", "name": "agentSpeaking", "value": "off"})
        await relay.no_frame(0.22)
        relay.send({"type": "info", "name": "clientSpeaking", "value": "off"})
        spoken, _ = await relay.speech()
        assert "four-digit clinic PIN" in spoken


async def test_speaker_events_and_interim_prompts_cannot_postpone_owed_transfer(make_app):
    async with make_app(0.1) as app, websocket(app, "/ws/relay") as relay:
        app.state.settings.transfer_hold_seconds = 0.2
        app.state.settings.end_playback_grace_seconds = 0.15
        await setup(relay, "CA" + "b2" * 16)
        await prompt(relay, "My cat ate an Easter lily petal")
        session = app.state.registry.latest()
        assert session.transfer_pending
        for _ in range(12):
            relay.send({"type": "info", "name": "agentSpeaking", "value": "off"})
            await prompt(relay, "um", last=False)
            await asyncio.sleep(0.04)
            if not relay.outbound.empty():
                break
        assert not relay.outbound.empty(), "relay traffic kept restarting the transfer timeout"
        await relay.speech()
        end = await relay.receive()
        assert end["type"] == "end"
        assert json.loads(end["handoffData"])["caseId"] == session.case["caseId"]
        assert session.status == "handoff" and not session.transfer_pending
        assert not session.voice_telemetry.silence_reprompts
        # A late final transcript cannot reopen the call or change the revision already sent to Twilio.
        relay.send({"type": "prompt", "voicePrompt": "She drank the vase water", "last": True})
        await relay.no_frame(0.1)
        assert session.case["revision"] == session.handoff["revision"] == 1


async def test_live_handoff_end_waits_for_agent_speaking_off_and_falls_back(make_app):
    async with make_app(0.0) as app:
        app.state.settings.end_playback_grace_seconds = 0.25
        # 1. Deferred end flushes on agentSpeaking="off"
        async with websocket(app, "/ws/relay") as relay:
            await setup(relay, "CA" + "e1" * 16)
            await verify_pet(relay, "6280")
            await prompt(relay, "My cat ate one Easter lily petal five minutes ago")
            relay.send({"type": "info", "name": "agentSpeaking", "value": "on"})
            await prompt(relay, "She drank the vase water")
            await relay.no_frame(0.08)
            relay.send({"type": "info", "name": "agentSpeaking", "value": "off"})
            end = await relay.receive()
            assert end["type"] == "end" and json.loads(end["handoffData"])["reason"] == "er_vet_handoff"

        # 2. If agentSpeaking="off" never arrives, bounded grace timeout still flushes end safely
        async with websocket(app, "/ws/relay") as relay:
            await setup(relay, "CA" + "e2" * 16)
            await verify_pet(relay, "6280")
            await prompt(relay, "My cat ate one Easter lily petal five minutes ago")
            relay.send({"type": "info", "name": "agentSpeaking", "value": "on"})
            await prompt(relay, "She drank the vase water")
            await relay.no_frame(0.08)
            end = await relay.receive()
            assert end["type"] == "end" and json.loads(end["handoffData"])["reason"] == "er_vet_handoff"


def speaker(value, name="agentSpeaking"):
    return {"type": "info", "name": name, "value": value}


@pytest.mark.parametrize("trigger", ["prompt", "dtmf", "timeout"])
async def test_closing_playback_can_start_after_text_and_ends_once(make_app, trigger):
    async with make_app() as app, websocket(app, "/ws/relay") as relay:
        app.state.settings.transfer_hold_seconds = 0.1 if trigger == "timeout" else 5
        await setup(relay, "phone-late")
        await prompt(relay, "My cat ate an Easter lily petal")
        relay.send({"type": "error", "description": "dropout"})
        if trigger == "prompt":
            await prompt(relay, "She drank the vase water")
        elif trigger == "dtmf":
            await verify_pet(relay, "6280")
        else:
            await relay.speech()
        relay.send(speaker("off"))  # orphan from an earlier utterance
        relay.send(speaker("on"))
        relay.send(speaker("on"))
        relay.send(speaker("on", "clientSpeaking"))
        relay.send(speaker("off", "clientSpeaking"))
        relay.send({"type": "setup", "callSid": "duplicate"})
        relay.send({"type": "error"})
        await relay.no_frame(0.05)
        relay.send(speaker("off"))
        assert (await relay.receive())["type"] == "end"
        relay.send(speaker("off"))
        relay.send({"type": "interrupt"})
        await relay.no_frame()
        session = app.state.registry.latest()
        assert session.session_id == "phone-late" and not session.voice_telemetry.error_recoveries
        assert not session.voice_telemetry.barge_ins


@pytest.mark.parametrize("hangup", [True, False])
@pytest.mark.parametrize("stage", ["hold", "playback", "sent"])
async def test_phone_disconnect_cancels_only_undispatched_transfers(make_app, hangup, stage):
    async with make_app() as app:
        async with websocket(app, "/ws/relay") as relay:
            await setup(relay, "phone-close")
            await prompt(relay, "My cat ate an Easter lily petal")
            if stage != "hold":
                await prompt(relay, "She drank the vase water")
            if stage == "sent":
                relay.send({"type": "interrupt", "utteranceUntilInterrupt": "Okay"})
                assert (await relay.receive())["type"] == "end"
            if hangup:
                relay.send({"type": "hangup"})
        session = app.state.registry.latest()
        assert session.status == ("handoff" if stage == "sent" else "ended")
        assert not session.transfer_pending
        assert sum(f["data"]["type"] == "end" for f in session.frames) == int(stage == "sent")
        if stage != "hold":
            assert session.handoff["status"] == ("bridging" if stage == "sent" else "canceled")


async def test_previous_speaker_off_then_new_on_preserves_original_deadline(make_app):
    async with make_app() as app, websocket(app, "/ws/relay") as relay:
        app.state.settings.end_playback_grace_seconds = 0.4
        await setup(relay, "phone-previous")
        relay.send(speaker("on"))
        await prompt(relay, "My dog is having a seizure")
        relay.send(speaker("off"))
        relay.send(speaker("on"))
        await relay.no_frame(0.24)
        for _ in range(10):
            relay.send(speaker("on"))
            relay.send({"type": "error"})
            await asyncio.sleep(0.025)
        assert not relay.outbound.empty()
        assert (await relay.receive())["type"] == "end"
        await relay.no_frame()
