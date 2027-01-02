"""Pawline FastAPI app: TwiML, ConversationRelay WebSocket, operator console and REST API."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIWebSocketRoute
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, reference
from . import directory as clinics_dir
from . import handoff as transfer
from .audit import (
    PUBLIC_ADDRESSES, build_audit, entered_pins, owner_names, redact, redact_partial_prompt, scrub_gemini_credentials,
)
from .config import Settings, load_settings
from .db import Database
from .llm import AgentTurn, BaseEngine, make_engine
from .security import SlidingWindowLimiter, same_origin, validate_twilio_signature
from .session import SIM_PREFIX, CallSession, simulator_session_id
from .telemetry import TurnTiming, elapsed_ms
from .tools import ToolRunner, build_whisper
from .twiml import (
    dial_status_twiml, fallback_text, handoff_query, handoff_twiml, voice_twiml, vet_response_twiml, vet_whisper_twiml,
)

log = logging.getLogger("pawline")
E164 = re.compile(r"^\+[1-9]\d{7,14}$")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
MAX_SESSIONS = 200
RELAY_PATH = "/ws/relay"


class SimVet(BaseModel):
    action: Literal["answer", "accept", "decline", "no-answer", "hangup"]


class SessionRegistry:
    def __init__(self) -> None:
        self._items: OrderedDict[str, CallSession] = OrderedDict()
        self.latest_id: str | None = None

    def create(self, session: CallSession, track_latest: bool = True) -> CallSession:
        self._items.pop(session.session_id, None)
        self._items[session.session_id] = session
        while len(self._items) > MAX_SESSIONS:
            # Browser calls are anonymous, so they go first: a flood of them cannot push a phone call out of memory.
            browser = (k for k, s in self._items.items() if s.mode == "sim" and k != session.session_id)
            del self._items[next(browser, next(iter(self._items)))]
        if track_latest and self.owns_live_feed(session):
            self.latest_id = session.session_id
        return session

    def owns_live_feed(self, session: CallSession) -> bool:
        """Phone calls own the operator's ``live`` feed: a browser call shows there only until there is one."""
        latest = self.latest()
        return session.mode == "twilio" or latest is None or latest.mode != "twilio"

    def get(self, sid: str) -> CallSession | None:
        return self._items.get(sid)

    def by_handoff(self, token: str | None) -> CallSession | None:
        if not token:
            return None
        return next((s for s in self._items.values()
                     if s.handoff_token and hmac.compare_digest(s.handoff_token.encode(), token.encode())), None)

    def latest(self) -> CallSession | None:
        return self._items.get(self.latest_id) if self.latest_id else None

    def remove(self, sid: str) -> bool:
        return self._items.pop(sid, None) is not None


def _mask_live_snapshot(session: CallSession, snap: dict[str, Any]) -> dict[str, Any]:
    """Strip raw caller PII / Twilio CallSids / partial PIN digits from live console snapshots on real PSTN calls."""
    if snap.get("mode") != "twilio":
        return snap
    pin_len = len(str((snap.get("pin") or {}).get("buffer") or ""))
    public = PUBLIC_ADDRESSES | {c.get("address") for c in session.clinics if c.get("address")}
    public |= {r["data"].get("erClinicAddress") for r in session.revisions if r["data"].get("erClinicAddress")}
    masked = redact(snap, entered_pins(session), names=owner_names(session), public=public, ids=(session.session_id,))
    if isinstance(masked.get("pin"), dict):
        masked["pin"] = {**masked["pin"], "buffer": "•" * pin_len}
    return masked


class ConsoleHub:
    """Fan-out of session snapshots to console WebSockets (per session + the `live` operator feed)."""

    def __init__(self, clock: Callable[[], float], on_live: Callable[[CallSession], bool] = lambda _: True):
        self.subs: dict[str, set[WebSocket]] = {}
        self.clock = clock
        self.on_live = on_live

    def add(self, key: str, ws: WebSocket) -> None:
        self.subs.setdefault(key, set()).add(ws)

    def discard(self, key: str, ws: WebSocket) -> None:
        self.subs.get(key, set()).discard(ws)

    async def publish(self, session: CallSession) -> None:
        targets = list(self.subs.get(session.session_id, set()))
        if not session.demo and self.on_live(session):
            targets += list(self.subs.get("live", set()))
        if session.mode == "twilio" and not session.demo:  # "Watch Live Calls": phone calls only, never a simulator
            targets += list(self.subs.get("pstn", set()))
        if not targets:
            return
        snap = _mask_live_snapshot(session, session.snapshot(self.clock()))
        payload = json.dumps({"type": "snapshot", "session": snap}, default=str)
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                self.discard(session.session_id, ws)
                self.discard("live", ws)
                self.discard("pstn", ws)


def create_app(settings: Settings | None = None, clock: Callable[[], float] = time.time,
               sms_sender: Callable[[str, str], str] | None = None,
               *, timer: Callable[[], float] = time.perf_counter) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        db.close()

    app = FastAPI(title="Pawline", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json",
                  lifespan=lifespan)
    engine: BaseEngine = make_engine(settings, clock)
    clinic_directory = clinics_dir.load_directory(settings.clinic_directory)
    registry = SessionRegistry()
    hub = ConsoleHub(clock, on_live=registry.owns_live_feed)
    limiter = SlidingWindowLimiter(settings.token_rate_limit_per_hour, 3600, clock)
    app.state.settings, app.state.db, app.state.engine = settings, db, engine
    app.state.registry, app.state.hub, app.state.limiter = registry, hub, limiter

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # The input is never echoed back: NaN or Infinity in it cannot be serialised and would turn a 422 into a 500.
        errors = [{"type": e["type"], "loc": [p if isinstance(p, int) else ascii(p)[1:-1][:40] for p in e["loc"]],
                   "msg": e["msg"]} for e in exc.errors()]
        status = 400 if any(e["type"] == "json_invalid" for e in errors) else 422
        return JSONResponse({"detail": errors}, status_code=status)

    # ------------------------------------------------------------- helpers
    def bases(headers, scheme: str) -> tuple[str, str]:
        if settings.public_base_url:
            http = settings.public_base_url
        else:
            proto = scheme.replace("wss", "https").replace("ws", "http")
            host = headers.get("host", "localhost")
            if settings.trust_proxy:
                proto = headers.get("x-forwarded-proto", proto).split(",")[0].strip()
                host = headers.get("x-forwarded-host", host).split(",")[0].strip()
            http = f"{proto}://{host}"
        ws = "wss://" + http.split("://", 1)[1] if http.startswith("https") else "ws://" + http.split("://", 1)[1]
        return http, ws

    async def require_twilio(request: Request) -> dict[str, str]:
        form = await request.form()
        params = {k: str(v) for k, v in form.items()}
        if settings.validate_signature:
            http, _ = bases(request.headers, request.url.scheme)
            url = http + request.url.path + (f"?{request.url.query}" if request.url.query else "")
            if not validate_twilio_signature(
                settings.twilio_auth_token, url, params, request.headers.get("x-twilio-signature")
            ):
                raise HTTPException(status_code=403, detail="invalid Twilio signature")
        return params

    def client_ip(request: Request) -> str:
        if settings.trust_proxy:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def console_key_ok(provided: str | None) -> bool:
        if not settings.console_api_key:
            return True
        return bool(provided) and hmac.compare_digest(provided, settings.console_api_key)

    def needs_key(session_id: str) -> bool:
        # Simulator session ids are 128-bit random capabilities; everything else (real calls,
        # the `live` feed) requires the operator key when one is configured.
        return bool(settings.console_api_key) and not session_id.startswith("SIM-")

    def xml(body: str) -> Response:
        return Response(content=body, media_type="application/xml")

    async def send(ws: WebSocket, session: CallSession, frame: dict) -> None:
        await ws.send_text(json.dumps(frame))
        session.log_frame("out", frame)
        if frame["type"] == "end" and "handoffData" in frame:
            session.add_system("ConversationRelay end → <Connect action=/twiml/handoff> → ER DVM whisper")

    async def speak(ws: WebSocket, session: CallSession, text: str, timing: TurnTiming) -> None:
        entry = session.add_agent(text)
        sentences = [s for s in SENTENCE_SPLIT.split(text.strip()) if s]
        for i, sentence in enumerate(sentences):
            last = i == len(sentences) - 1
            await send(ws, session, {"type": "text", "token": sentence + ("" if last else " "), "last": last,
                                     "lang": session.language})
            if timing.first_token is None:
                timing.first_token = elapsed_ms(timing.started, timer())
            timing.agent_entry_id = entry["id"]

    async def apply_turn(
        ws: WebSocket, session: CallSession, turn: AgentTurn, timing: TurnTiming
    ) -> dict | None:
        pending: list[str] = []
        deferred_end: dict | None = None
        for action in turn.actions + [{"type": "_flush"}]:
            if action["type"] == "say":
                pending.append(action["text"])
                continue
            if pending:
                await speak(ws, session, " ".join(pending), timing)
                pending = []
            if action["type"] == "language":
                code = action["code"]
                session.add_system(f"Language switched to {code}")
                await send(ws, session, {"type": "language", "ttsLanguage": code, "transcriptionLanguage": code})
            elif action["type"] == "end":
                session.partial_prompt = None
                data = action.get("handoffData")
                frame: dict = {"type": "end"}
                if data:
                    frame["handoffData"] = json.dumps(data)
                    session.status = "handoff"
                else:
                    session.status = "ended"
                if data and session.mode == "twilio":
                    deferred_end = frame
                else:
                    await send(ws, session, frame)
        session.voice_telemetry.turns.append(timing.finish())
        await hub.publish(session)
        return deferred_end

    async def idle_reprompt(ws: WebSocket, session: CallSession, trigger: Literal["timer", "drill"]) -> bool:
        if not session.can_reprompt:
            return False
        tier = (session.assessment or {}).get("tier")
        if tier in {"CRITICAL_ER", "URGENT_ER"}:
            context = "emergency"
            text = (
                "¿Sigue en la línea? Si necesita ayuda para hablar con un veterinario de urgencias, puedo comunicarle. "
                f"También puede llamar al Control de Envenenamiento Animal de la ASPCA al {clinics_dir.APCC_PHONE}."
                if session.is_spanish else
                "Are you still there? If you need help reaching an emergency vet, I can connect you. "
                f"You can also call ASPCA Animal Poison Control at {clinics_dir.APCC_PHONE}."
            )
        elif session.assessment is not None:
            context = "care"
            text = (
                "Sigo en la línea si tiene alguna pregunta sobre los pasos a seguir."
                if session.is_spanish else "I'm still here if you have any questions about the next steps."
            )
        elif not session.pet_verified and session.pin_locked_until <= clock():
            context = "pin"
            text = (
                "¿Sigue en la línea? Puede marcar el PIN de cuatro dígitos de su clínica o decirme qué comió su mascota."
                if session.is_spanish else
                "Are you still there? You can key in your four-digit clinic PIN or tell me what your pet ate."
            )
        else:
            context = "intake"
            text = (
                "¿Sigue en la línea? Puede decirme qué comió su mascota y cuánto pesa aproximadamente."
                if session.is_spanish else
                "Are you still there? You can tell me what your pet ate and about how much they weigh."
            )
        session.consecutive_silence_reprompts += 1
        session.partial_prompt = None
        entry = session.add_agent(text)
        await send(ws, session, {"type": "text", "token": text, "last": True, "lang": session.language})
        session.voice_telemetry.silence_reprompts.append({
            "agentEntryId": entry["id"], "lang": session.language, "context": context, "trigger": trigger,
        })
        await hub.publish(session)
        return True

    def runner(session: CallSession, store: Database, timing: TurnTiming) -> ToolRunner:
        return ToolRunner(session, store, settings, clock=clock, sms_sender=sms_sender,
                          directory=clinic_directory, timing=timing)

    # ------------------------------------------------------------- TwiML
    @app.post("/twiml/voice")
    async def twiml_voice(request: Request) -> Response:
        params = await require_twilio(request)
        http, ws = bases(request.headers, request.url.scheme)
        return xml(voice_twiml(settings, http, ws, params.get("From")))

    @app.post("/twiml/handoff")
    async def twiml_handoff(request: Request) -> Response:
        params = await require_twilio(request)
        http, _ = bases(request.headers, request.url.scheme)
        handoff = None
        raw = params.get("HandoffData")
        if raw:
            try:
                handoff = json.loads(raw)
                if not isinstance(handoff, dict):
                    handoff = None
            except json.JSONDecodeError:
                handoff = None
        case = stored_case(str((handoff or {}).get("caseId") or ""))
        sess = (registry.get(str((handoff or {}).get("sessionId") or ""))
                or registry.get(str(params.get("CallSid") or "")))
        token = None
        if sess is not None and handoff and sess.handoff:
            token = sess.handoff_token
            if settings.er_vet_number:
                sess.add_system("Twilio requested /twiml/handoff; dialing the on-call ER vet with a private whisper")
            else:  # nothing will ring: the owner hears the fallback, so the console must not keep "Bridging"
                transfer.dial_finished(sess, "failed", "false", clock())
            await hub.publish(sess)
        relay_failed = bool(
            params.get("ErrorCode")
            or params.get("ErrorMessage")
            or str(params.get("SessionStatus", "")).lower() in {"failed", "error"}
        )
        lang = (sess.language if sess else (case or {}).get("language")) or "en-US"
        return xml(handoff_twiml(settings, http, handoff, case, token, relay_failed=relay_failed, language=lang))

    def stored_case(case_id: str) -> dict | None:
        row = db.get_case(case_id) if re.fullmatch(r"PAW-\d{1,8}", case_id) else None
        return row["data"] if row else None

    def transfer_context(request: Request) -> tuple[CallSession | None, dict | None, int | None]:
        """Session, case and revision for a transfer webhook. The case survives a restart; the session may not."""
        session = registry.by_handoff(request.query_params.get("h"))
        case = (session.case if session and session.case else
                stored_case(request.query_params.get("case", "")))
        rev = request.query_params.get("rev", "")
        return session, case, int(rev) if rev.isdigit() and len(rev) < 6 else None

    @app.post("/twilio/vet-whisper")
    async def vet_whisper(request: Request) -> Response:
        """Screening TwiML for the answering vet: the SBAR whisper, then "Press 1"."""
        await require_twilio(request)
        session, case, rev = transfer_context(request)
        if session is not None and session.handoff:
            script = session.handoff["whisper"]
            transfer.vet_answered(session, clock())
            await hub.publish(session)
        else:
            script = build_whisper(case, (case or {}).get("language", "en-US"))
        http, _ = bases(request.headers, request.url.scheme)
        query = handoff_query(request.query_params.get("h"), case, {"caseId": request.query_params.get("case"),
                                                                    "revision": rev})
        return xml(vet_whisper_twiml(settings, script, f"{http}/twilio/vet-whisper-response?{query}"))

    @app.post("/twilio/vet-whisper-response")
    async def vet_whisper_response(request: Request) -> Response:
        params = await require_twilio(request)
        digits = params.get("Digits", "")[:4]
        session, _, rev = transfer_context(request)
        if session is None:
            return xml(vet_response_twiml(digits == "1"))  # never turn away a vet who accepted
        accepted = transfer.vet_digits(session, digits, rev, clock())
        await hub.publish(session)
        return xml(vet_response_twiml(accepted))

    @app.post("/twilio/dial-status")
    async def dial_status(request: Request) -> Response:
        """<Dial action>: thank a connected owner; otherwise say honestly that nobody picked up and where to go."""
        params = await require_twilio(request)
        session, case, _ = transfer_context(request)
        status, bridged = params.get("DialCallStatus", ""), params.get("DialBridged")
        if session is not None:
            connected = transfer.dial_finished(session, status, bridged, clock())
            await hub.publish(session)
        else:
            connected = status in ("completed", "answered") and bridged != "false"
        language = session.language if session else (case or {}).get("language", "en-US")
        return xml(dial_status_twiml(settings, connected, case, str(language).lower().startswith("es")))

    # ------------------------------------------------------------- relay
    @app.websocket(RELAY_PATH)
    async def ws_relay(ws: WebSocket) -> None:
        sim = ws.query_params.get("sim") == "1"
        # The guided replays (1 = Biscuit, 2 = Mochi) only exist on the browser simulator; ignored on real calls.
        demo = sim and ws.query_params.get("demo") in {"1", "2"}
        if sim and not settings.allow_simulator:
            await ws.close(code=1008)
            return
        if not sim and settings.validate_signature:
            http, wsb = bases(ws.headers, ws.url.scheme)
            url = wsb + ws.url.path + (f"?{ws.url.query}" if ws.url.query else "")
            if not validate_twilio_signature(settings.twilio_auth_token, url, {}, ws.headers.get("x-twilio-signature")):
                await ws.close(code=1008)
                return
        await ws.accept()
        session: CallSession | None = None
        # Demo replays get a fresh, unsaved in-memory store: case numbers, audit rows and PIN
        # counters in the real database are never touched by a replay.
        store = Database(":memory:") if demo else db
        loop = asyncio.get_running_loop()
        idle_since = loop.time()
        transfer_deadline: float | None = None
        pending_end: dict | None = None
        pending_end_deadline: float | None = None
        speakers: set[str] = set()
        # An "off" from speech already in progress can precede the new closing line's "on".
        previous_playback = False
        settle_at: float | None = None
        end_sent = False

        async def play_turn(turn: AgentTurn, timing: TurnTiming) -> None:
            nonlocal pending_end, pending_end_deadline, previous_playback
            pending_end = await apply_turn(ws, session, turn, timing)
            if pending_end is not None:
                previous_playback = "agentSpeaking" in speakers
                pending_end_deadline = loop.time() + max(0.05, settings.end_playback_grace_seconds)

        async def finish_handoff() -> None:
            nonlocal pending_end, pending_end_deadline, settle_at, end_sent
            if pending_end is None:
                return
            await send(ws, session, pending_end)
            end_sent = True
            pending_end = pending_end_deadline = settle_at = None
            await hub.publish(session)

        try:
            while True:
                # Keep the timeout in the receive loop so it cannot race a turn or outlive the socket.
                # An owed ER transfer has one deadline, even during speaker events or partial prompts.
                if pending_end is not None:
                    transfer_deadline = None
                    deadline = min(pending_end_deadline, settle_at) if settle_at else pending_end_deadline
                else:
                    if session is None or session.status != "active" or not session.transfer_pending:
                        transfer_deadline = None
                    elif transfer_deadline is None:
                        transfer_deadline = loop.time() + settings.transfer_hold_seconds
                    deadline = transfer_deadline
                    if session is not None and session.can_reprompt and not speakers and settings.silence_reprompt_seconds > 0:
                        deadline = idle_since + settings.silence_reprompt_seconds
                try:
                    # A queued receive can finish without yielding to asyncio's timeout callback.
                    if pending_end is not None and loop.time() >= deadline:
                        raise TimeoutError
                    if transfer_deadline is not None and loop.time() >= transfer_deadline:
                        raise TimeoutError
                    async with asyncio.timeout_at(deadline):
                        raw = await ws.receive_text()
                except TimeoutError:
                    if pending_end is not None and session is not None:
                        await finish_handoff()
                    elif transfer_deadline is not None:
                        timing = TurnTiming("transferTimeout", timer(), timer)
                        session.add_system("No answer to the exposure question: transferring to the ER vet")
                        turn = await asyncio.to_thread(engine.complete_transfer, session, runner(session, store, timing))
                        await play_turn(turn, timing)
                    elif session is not None:
                        await idle_reprompt(ws, session, "timer")
                    idle_since = loop.time()
                    continue
                received = timer()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                msg = scrub_gemini_credentials(msg, settings.gemini_api_key)
                typ = msg.get("type")
                if typ == "setup":
                    if session is not None:
                        if sim:
                            await ws.close(code=1008)
                            return
                        continue
                    requested = msg.get("callSid") or msg.get("sessionId")
                    if sim:
                        sid = simulator_session_id(requested)
                        if sid is None:
                            await ws.close(code=1008, reason="simulator session IDs must start with SIM-")
                            return
                    else:
                        sid = str(requested or secrets.token_hex(8))[:64]
                        if sid.startswith(SIM_PREFIX):
                            sid = "CA" + sid[4:]
                    if demo and not sid.startswith("SIM-DEMO-"):
                        sid = "SIM-DEMO-" + sid[4:]
                    if not demo and sid.startswith("SIM-DEMO-"):
                        sid = "SIM-" + sid[9:]
                    mode, caller = "sim" if sim else "twilio", msg.get("from")
                    if any(v is not None and not isinstance(v, str) for v in (caller, msg.get("to"))):
                        await ws.close(code=1008)
                        return
                    session = CallSession(
                        session_id=sid, mode=mode, caller=caller, called=msg.get("to"), started_at=clock(),
                        llm=engine.name, demo=demo, outbound=str(msg.get("direction", "")).startswith("outbound"),
                    )
                    if not sim:
                        state = await asyncio.to_thread(store.pin_state, session.pin_key)
                        session.pin_failures, session.pin_locked_until = state["failures"], state["locked_until"]
                    session.directory = clinics_dir.kind_for(clinic_directory, mode, str(session.person or ""), demo)
                    registry.create(session, track_latest=not demo)
                    session.log_frame("in", msg)
                    timing = TurnTiming("greeting", received, timer)
                    await speak(ws, session, engine.greeting(session), timing)
                    session.voice_telemetry.turns.append(timing.finish())
                    await hub.publish(session)
                    idle_since = loop.time()
                    continue
                if session is None:
                    continue
                if not sim and typ == "info" and msg.get("name") in ("agentSpeaking", "clientSpeaking"):
                    speaker, value = msg["name"], msg.get("value")
                    if value == "on":
                        if speaker == "agentSpeaking" and pending_end is not None and speaker not in speakers:
                            settle_at = None
                            previous_playback = False
                        speakers.add(speaker)
                    elif value == "off" and speaker in speakers:
                        speakers.discard(speaker)
                        idle_since = loop.time()
                        if speaker == "agentSpeaking" and pending_end is not None:
                            if previous_playback:
                                settle_at = loop.time() + 0.20
                            else:
                                await finish_handoff()
                    continue
                if typ == "prompt" and not msg.get("last", True):
                    session.log_frame("in", {"type": "prompt", "last": False})
                    if session.status == "active":
                        session.partial_prompt = redact_partial_prompt(str(msg.get("voicePrompt") or ""), session.session_id)
                        await hub.publish(session)
                        idle_since = loop.time()
                    continue
                if typ == "error":
                    # Do not retain the unsanitized provider diagnostic in raw frames.
                    desc = str(msg.get("description") or "line glitch")
                    safe_desc = re.sub(
                        r"https?://\S+|(?i:\bbearer\s+[\w.~+/=-]+)|AIza[0-9A-Za-z_-]{16,}|sk-[A-Za-z0-9_-]{8,}|(?:AC|CA|VX|SK|AP|SM)[0-9a-fA-F]{16,}|\+?[0-9]{7,15}",
                        "[redacted]", desc,
                    )[:120]
                    code = msg.get("code") if isinstance(msg.get("code"), int) else None
                    msg = {"type": "error", "code": code, "description": safe_desc}
                session.log_frame("in", {"type": "dtmf", "digit": "•"} if typ == "dtmf" and not sim else msg)
                if typ in ("hangup", "end"):
                    await ws.close()
                    break
                # A final prompt can arrive just after the timeout sent end with a fixed handoff revision.
                if end_sent or (session.status != "active" and typ in ("prompt", "dtmf")):
                    continue
                had_partial = session.partial_prompt is not None
                if typ in ("prompt", "dtmf", "interrupt"):
                    session.resume_caller_turn()
                if typ == "prompt":
                    text = str(msg.get("voicePrompt") or "").strip()[:1000]
                    if text:
                        timing = TurnTiming("speech", received, timer)
                        session.add_caller(text, msg.get("lang"))
                        await hub.publish(session)
                        turn = await engine.handle_prompt_async(session, text, runner(session, store, timing))
                        await play_turn(turn, timing)
                    elif had_partial:
                        await hub.publish(session)
                elif typ == "dtmf":
                    if had_partial:
                        await hub.publish(session)
                    timing = TurnTiming("dtmf", received, timer)
                    digit = str(msg.get("digit", ""))
                    turn = await asyncio.to_thread(engine.on_dtmf, session, digit, runner(session, store, timing))
                    if turn is not None:
                        session.add_caller("Keyed clinic PIN ••••", kind="dtmf")
                        await play_turn(turn, timing)
                    else:
                        await hub.publish(session)
                elif typ == "interrupt":
                    # Twilio (or the simulator) has stopped TTS when it sends this event.
                    result = session.apply_interrupt(
                        str(msg.get("utteranceUntilInterrupt") or ""), msg.get("durationUntilInterruptMs")
                    )
                    if result:
                        chars = len(result["rolledBack"])
                        session.voice_telemetry.barge_ins.append({
                            "agentEntryId": result["entryId"], "rolledBackChars": chars,
                            "bargeInCutoverMs": elapsed_ms(received, timer()),
                        })
                        session.add_system(f"Barge-in: rolled back {chars} unread characters")
                    if pending_end is not None:
                        await finish_handoff()
                    else:
                        await hub.publish(session)
                elif typ == "error":
                    session.add_system(f"Twilio error: {safe_desc}")
                    now_mono = timer()
                    can_recover = (
                        session.status == "active" and not session.transfer_pending
                        and (now_mono - session.last_error_recovery_at) >= 3.0
                        and session.consecutive_error_recoveries < 3
                    )
                    if can_recover:
                        session.last_error_recovery_at = now_mono
                        session.consecutive_error_recoveries += 1
                        recovery = (
                            "Perdón, se cortó un segundo la línea. Sigo con usted: repítame eso, o marque su PIN de cuatro dígitos en el teclado."
                            if session.is_spanish
                            else "Sorry, the line broke up for a second. I'm still with you—please repeat that, or key your four-digit clinic PIN on the keypad."
                        )
                        entry = session.add_agent(recovery)
                        await send(ws, session, {"type": "text", "token": recovery, "last": True, "lang": session.language})
                        session.voice_telemetry.error_recoveries.append({
                            "agentEntryId": entry["id"],
                            "code": code,
                            "reason": safe_desc,
                            "recoveryMs": elapsed_ms(received, timer()),
                        })
                    await hub.publish(session)
                    if can_recover:
                        idle_since = loop.time()
                elif typ == "info" and msg.get("event") == "silence_timeout":
                    if sim and await idle_reprompt(ws, session, "drill"):
                        idle_since = loop.time()
                    else:
                        await hub.publish(session)
                else:
                    await hub.publish(session)
                if typ in ("prompt", "dtmf", "interrupt"):
                    idle_since = loop.time()
        except WebSocketDisconnect:
            pass
        finally:
            if session is not None:
                publish = session.status == "active" or session.partial_prompt is not None
                if not sim and session.handoff and not end_sent:
                    # No Connect action was dispatched. A normal disconnect AFTER end belongs to Twilio.
                    transfer.dial_finished(session, "canceled", "false", clock())
                    session.status = "ended"
                    publish = True
                if session.status == "active":
                    session.status = "ended"
                    if not sim:
                        session.transfer_pending = False
                session.partial_prompt = None
                if publish:
                    await hub.publish(session)
            if demo:
                store.close()

    # ------------------------------------------------------------- console
    @app.websocket("/ws/console/{session_id}")
    async def ws_console(ws: WebSocket, session_id: str) -> None:
        protocols = ws.scope.get("subprotocols") or []
        key = ws.headers.get("x-console-api-key") or next(
            (p[len("auth."):] for p in protocols if p.startswith("auth.")), None
        )
        if needs_key(session_id) and not console_key_ok(key):
            await ws.close(code=1008)
            return
        chosen = "pawline.console" if "pawline.console" in protocols else None
        await ws.accept(subprotocol=chosen)
        hub.add(session_id, ws)
        try:
            if session_id == "pstn":
                latest = registry.latest()
                current = latest if latest and latest.mode == "twilio" and transfer.is_live(latest) else None
            else:
                current = registry.latest() if session_id == "live" else registry.get(session_id)
            if current is not None:
                authed = bool(settings.console_api_key and console_key_ok(key))
                snap = current.snapshot(clock())
                if not authed:
                    snap = _mask_live_snapshot(current, snap)
                await ws.send_text(json.dumps({"type": "snapshot", "session": snap}, default=str))
            else:
                await ws.send_text(json.dumps({"type": "waiting", "sessionId": session_id}))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.discard(session_id, ws)

    # ------------------------------------------------------------- REST
    @app.get("/api/preflight")
    def preflight() -> JSONResponse:
        signature = ("disabled" if not settings.validate_signature else
                     "enforced" if settings.twilio_auth_token else "missing-auth-token")
        relay_registered = any(isinstance(route, APIWebSocketRoute) and route.path == RELAY_PATH for route in app.routes)
        provider = settings.requested_llm_provider
        if engine.name != "mock":
            llm_status = "configured"
        else:
            llm_status = "demo" if provider in {"mock", "auto"} else "fallback"
        writable = db.write_healthy()
        wal = writable and db.journal_mode() == "wal"
        secure_base = not settings.public_base_url or bool(re.fullmatch(
            r"https://[^/?#@\s]+", settings.public_base_url.rstrip("/")
        ))
        if provider == "auto" and settings.gemini_api_key and not settings.valid_gemini_model and engine.name == "mock":
            llm_status = "fallback"
        degraded = (not (wal and relay_registered) or signature == "missing-auth-token" or llm_status == "fallback"
                    or (signature == "enforced" and (not secure_base or not settings.er_vet_number)))
        return JSONResponse({
            "version": __version__,
            "status": "degraded" if degraded else "ready" if signature == "enforced" else "demo",
            "webhookSignature": signature,
            "conversationRelay": {"path": RELAY_PATH, "status": "registered" if relay_registered else "missing",
                                  "simulator": "enabled" if settings.allow_simulator else "disabled"},
            "voiceSdk": "configured" if settings.voice_sdk_configured else "demo",
            "llm": {"requested": provider, "active": engine.name, "status": llm_status},
            "sqlite": {"write": "ok" if writable else "failed", **({"wal": False} if writable and not wal else {})},
            "sms": "configured" if settings.sms_configured else "demo",
            "erTransfer": "configured" if settings.er_vet_number else "fallback",
        }, headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health() -> dict:
        db_ok = db.journal_mode() == "wal"
        return {
            "status": "ok" if db_ok else "degraded",
            "version": __version__,
            "llm": engine.name,
            "db": "wal" if db_ok else "error",
            "twilio": {
                "signatureValidation": settings.validate_signature,
                "sms": settings.sms_configured,
                "voiceSdk": settings.voice_sdk_configured,
                "outbound": settings.rest_configured and bool(settings.twilio_from_number),
                "erVetLine": bool(settings.er_vet_number),
            },
            "clinicDirectory": "verified" if clinic_directory else "demo",
            "consoleKeyRequired": bool(settings.console_api_key),
            "voices": {"en-US": settings.voice_en, "es-US": settings.voice_es},
        }

    @app.get("/api/clinics")
    def clinics() -> dict:
        """The idle console's clinic list: a configured directory serving every caller, else the labelled demo one."""
        verified = clinics_dir.covering(clinic_directory, None)
        kind = clinics_dir.VERIFIED if verified else clinics_dir.DEMO
        listed = ([{**{k: v for k, v in c.items() if k != "coverage"}, "map_x": None, "map_y": None, "bay_prefix": ""}
                   for c in verified[:3]] if verified else db.clinics())
        return {"clinics": listed, "directory": kind, "label": clinics_dir.LABELS[kind], "demoClinics": db.clinics()}

    # Public reference data: no session, no model, nothing stored.
    @app.get("/api/toxicology/catalog")
    def toxicology_catalog() -> dict:
        return reference.catalog()

    @app.post("/api/toxicology/check")
    def toxicology_check(body: reference.CheckRequest) -> dict:
        try:
            return reference.check(body)
        except reference.CheckError as exc:
            raise HTTPException(status_code=422, detail=[
                {"type": "value_error", "loc": ["body", exc.field], "msg": str(exc)}
            ])

    @app.get("/api/twilio/token")
    def twilio_token(request: Request) -> JSONResponse:
        origin = request.headers.get("origin") or request.headers.get("referer")
        if not same_origin(origin, request.headers.get("host"), settings.allowed_origins):
            raise HTTPException(status_code=403, detail="cross-origin token request refused")
        allowed, retry = limiter.allow(client_ip(request))
        if not allowed:
            return JSONResponse({"detail": "rate limit: 10 tokens per hour"}, status_code=429,
                                headers={"Retry-After": str(retry)})
        if not settings.voice_sdk_configured:
            raise HTTPException(status_code=503, detail="Twilio Voice SDK not configured")
        from twilio.jwt.access_token import AccessToken
        from twilio.jwt.access_token.grants import VoiceGrant

        identity = f"pawline-web-{secrets.token_hex(4)}"
        token = AccessToken(settings.twilio_account_sid, settings.twilio_api_key, settings.twilio_api_secret,
                            identity=identity, ttl=900)
        token.add_grant(VoiceGrant(outgoing_application_sid=settings.twilio_twiml_app_sid, incoming_allow=False))
        jwt = token.to_jwt()
        return JSONResponse({"token": jwt if isinstance(jwt, str) else jwt.decode(), "identity": identity, "ttl": 900},
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/call/outbound")
    async def outbound(request: Request) -> dict:
        if settings.console_api_key and not console_key_ok(request.headers.get("x-console-api-key")):
            raise HTTPException(status_code=401, detail="console API key required")
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="JSON body required")
        to = str((body or {}).get("to", "")).strip()
        if not E164.match(to):
            raise HTTPException(status_code=422, detail="'to' must be an E.164 number like +12065550123")
        if not (settings.rest_configured and settings.twilio_from_number):
            raise HTTPException(status_code=503, detail="Twilio REST credentials / TWILIO_FROM_NUMBER not configured")
        http, _ = bases(request.headers, request.url.scheme)
        from twilio.rest import Client

        def _dial() -> str:
            client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
            call = client.calls.create(to=to, from_=settings.twilio_from_number, url=f"{http}/twiml/voice")
            return call.sid

        sid = await asyncio.to_thread(_dial)
        return {"ok": True, "callSid": sid}

    def readable_session(session_id: str, request: Request) -> CallSession:
        if needs_key(session_id) and not console_key_ok(request.headers.get("x-console-api-key")):
            raise HTTPException(status_code=401, detail="console API key required")
        if session_id == "pstn":
            latest = registry.latest()
            s = latest if latest and latest.mode == "twilio" else None
        elif session_id == "live":
            s = registry.latest()
        else:
            s = registry.get(session_id)
            if s is None and session_id.startswith("••••") and len(session_id) == 8:
                latest = registry.latest()
                if latest and latest.mode == "twilio" and latest.session_id.endswith(session_id[4:]):
                    s = latest
        if s is None:
            raise HTTPException(status_code=404, detail="session not found")
        return s

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str, request: Request) -> dict:
        s = readable_session(session_id, request)
        authed = bool(settings.console_api_key and console_key_ok(request.headers.get("x-console-api-key")))
        snap = s.snapshot(clock())
        return snap if authed else _mask_live_snapshot(s, snap)

    @app.get("/api/sessions/{session_id}/audit")
    def audit_log(session_id: str, request: Request) -> Response:
        s = readable_session(session_id, request)
        export = build_audit(s, engine.name, clock(), owners=db.owner_names(),
                             clinic_addresses=[c["address"] for c in clinic_directory],
                             gemini_key=settings.gemini_api_key)
        body = json.dumps(export, default=str, ensure_ascii=False, indent=2)
        filename = f"pawline-audit-{(s.case or {}).get('caseId') or 'session'}.json"
        return Response(content=body, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})

    @app.post("/api/sessions/{session_id}/reset")
    def reset_session(session_id: str, request: Request) -> dict:
        if needs_key(session_id) and not console_key_ok(request.headers.get("x-console-api-key")):
            raise HTTPException(status_code=401, detail="console API key required")
        s = registry.get(session_id)
        if s is not None and s.mode == "sim" and not s.demo:
            db.set_pin_state(s.pin_key, 0, 0.0)
        return {"ok": True, "removed": registry.remove(session_id)}

    @app.post("/api/sessions/{session_id}/sim-vet")
    async def sim_vet(session_id: str, body: SimVet) -> dict:
        """Play the vet on a simulator call, through the same state machine and TwiML as a real one.

        Never for a phone call: nobody at a console may mark a real vet as having accepted.
        """
        if not session_id.startswith(SIM_PREFIX):
            raise HTTPException(status_code=403, detail="only simulator calls have a simulated vet")
        s = registry.get(session_id)
        if s is None:
            raise HTTPException(status_code=404, detail="session not found")
        if s.mode != "sim" or s.handoff is None:
            raise HTTPException(status_code=409, detail="no transfer is in progress on this simulator call")
        if s.handoff["status"] in (*transfer.FAILED, "completed"):
            raise HTTPException(status_code=409, detail=f"the transfer already ended: {s.handoff['status']}")
        now, rev = clock(), s.handoff["revision"]
        twiml, heard = "", None
        if body.action == "answer":
            transfer.vet_answered(s, now)
        elif body.action == "accept":
            transfer.vet_answered(s, now)
            twiml = vet_response_twiml(transfer.vet_digits(s, "1", rev, now))
        elif body.action == "hangup" and s.handoff["status"] != "vet_accepted":
            raise HTTPException(status_code=409, detail="the vet has not accepted yet")
        else:
            if body.action == "decline":
                transfer.vet_answered(s, now)
                transfer.vet_digits(s, "2", rev, now)
            dial = {"decline": "completed", "no-answer": "no-answer", "hangup": "completed"}[body.action]
            bridged = "true" if body.action == "hangup" else "false"
            connected = transfer.dial_finished(s, dial, bridged, now)
            spanish = s.is_spanish
            twiml = dial_status_twiml(settings, connected, s.case, spanish)
            if not connected:
                heard = fallback_text(s.case, spanish)
                s.add_system(f"Owner hears: {heard}")
        await hub.publish(s)
        return {"ok": True, "status": s.handoff["status"], "twiml": twiml, "ownerHears": heard}

    static = Path(settings.static_dir)
    if static.is_dir() and (static / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(static), html=True), name="web")

    return app


app = create_app()
