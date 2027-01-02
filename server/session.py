"""Per-call state, barge-in rollback and console snapshots."""

from __future__ import annotations

import math
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from .telemetry import VoiceTelemetry

MAX_FRAMES = 120
SIM_PREFIX = "SIM-"


def simulator_session_id(requested: object) -> str | None:
    """The session ID for a browser-simulator ``setup`` frame, or None if the client may not use it.

    Simulator clients are anonymous, so they may only name ``SIM-`` sessions; no ID gets a fresh random one.
    Anything else (above all a Twilio ``CA…`` CallSid) is refused, so a browser can never address a phone call.
    """
    if requested is None or requested == "":
        return SIM_PREFIX + secrets.token_hex(16)
    sid = str(requested)
    return sid[:64] if sid.startswith(SIM_PREFIX) else None


def spoken_prefix_index(full: str, until: str) -> int:
    """Return the index in ``full`` where the spoken prefix ``until`` ends.

    Twilio's ``utteranceUntilInterrupt`` is the text actually played before the
    caller cut in. TTS normalisation can change punctuation/case/whitespace, so we
    align on alphanumeric characters only.
    """
    if not until or not until.strip():
        return 0
    target = [c.lower() for c in until if c.isalnum()]
    if not target:
        return 0
    j = 0
    last_match_end = 0
    for i, ch in enumerate(full):
        if not ch.isalnum():
            continue
        if j < len(target) and ch.lower() == target[j]:
            j += 1
            last_match_end = i + 1
            if j == len(target):
                break
        else:
            # Alignment broke: fall back to the longest aligned run so far.
            break
    # Extend over trailing punctuation that belongs to the spoken word (e.g. "kilos,").
    while last_match_end < len(full) and full[last_match_end] in ",.;:!?'\"":
        last_match_end += 1
    return last_match_end


def rollback(full: str, until: str) -> tuple[str, str]:
    idx = spoken_prefix_index(full, until)
    return full[:idx].rstrip(), full[idx:].strip()


@dataclass
class Slots:
    species: str | None = None
    weight_kg: float | None = None
    toxin: str | None = None
    amount: float | None = None
    unit: str | None = None
    size: float | None = None  # stated strength or weight of each item counted by ``amount``
    size_unit: str | None = None
    at_least: bool = False  # a strength was given without a count: one item is assumed, and the caller is told
    minutes_ago: float | None = None
    reported_at: float | None = None
    symptoms: set[str] = field(default_factory=set)
    parts: list[str] = field(default_factory=list)  # plant exposure routes: petal, pollen, vase water...
    plants: list[str] = field(default_factory=list)  # every "lily" still standing after corrections
    other_toxin: str | None = None  # the non-plant exposure; ``toxin`` is whichever of these is scored
    other_toxins: list[str] = field(default_factory=list)  # all non-plant exposures named on this call (mixed ingestion)

    def minutes_since(self, now: float) -> float | None:
        if self.minutes_ago is None or self.reported_at is None:
            return None
        return round(self.minutes_ago + (now - self.reported_at) / 60.0, 1)


@dataclass
class CallSession:
    session_id: str
    mode: str = "sim"  # sim | twilio
    # Guided replay (`/ws/relay?sim=1&demo=1`): own in-memory DB, never the operator's `live` session.
    demo: bool = False
    caller: str | None = None
    called: str | None = None
    outbound: bool = False  # Pawline dialed out, so ``called`` is the person on the line
    language: str = "en-US"
    status: str = "active"  # active | handoff | ended
    started_at: float = field(default_factory=time.time)
    llm: str = "mock"

    attempted_pins: set[str] = field(default_factory=set, repr=False)
    pin_buffer: str = ""
    pin_failures: int = 0
    pin_locked_until: float = 0.0
    pet: dict | None = None
    slots: Slots = field(default_factory=Slots)

    assessment: dict | None = None
    assessment_history: list[dict] = field(default_factory=list)
    clinics: list[dict] = field(default_factory=list)
    recommended_clinic: dict | None = None
    case: dict | None = None
    revisions: list[dict] = field(default_factory=list)
    sms: list[dict] = field(default_factory=list)
    handoff: dict | None = None
    # Twilio webhooks find the handoff by this capability; it never leaves the server except in their URLs.
    handoff_token: str | None = None
    red_flag: dict | None = None  # a life-threatening sign that was transferred before any dose could be computed
    # Which clinic list this caller may be told about: "demo" (seeded), "verified" (configured) or "none".
    directory: str = ""
    # A cat's lily case is open and the warm transfer is owed after one exposure-history question.
    transfer_pending: bool = False

    transcript: list[dict] = field(default_factory=list)
    partial_prompt: str | None = None
    tools: list[dict] = field(default_factory=list)
    frames: list[dict] = field(default_factory=list)
    frames_seen: int = 0  # includes frames trimmed from the rolling log
    history: list[dict] = field(default_factory=list)  # LLM-facing chat history
    voice_telemetry: VoiceTelemetry = field(default_factory=VoiceTelemetry)
    last_error_recovery_at: float = -1e9
    consecutive_error_recoveries: int = 0
    consecutive_silence_reprompts: int = 0
    _seq: int = 0

    # ---- identity -----------------------------------------------------------
    @property
    def pin_key(self) -> str:
        if self.mode == "twilio" and self.person and re.fullmatch(r"\+?[0-9]{7,15}", self.person):
            return "caller:+" + self.person.lstrip("+")
        return f"session:{self.session_id}"

    @property
    def person(self) -> str | None:
        """The phone number of the human on the line."""
        return self.called if self.outbound else self.caller

    @property
    def directory_kind(self) -> str:
        """A phone caller is never offered the seeded demo clinics, even if nothing set this yet."""
        return self.directory or ("none" if self.mode == "twilio" else "demo")

    @property
    def is_spanish(self) -> bool:
        return self.language.lower().startswith("es")

    @property
    def pet_verified(self) -> bool:
        return self.pet is not None

    @property
    def can_reprompt(self) -> bool:
        return (
            self.status == "active" and not self.transfer_pending and self.handoff is None
            and self.consecutive_silence_reprompts < 2
        )

    def resume_caller_turn(self) -> None:
        self.partial_prompt = None
        self.consecutive_silence_reprompts = 0

    def next_id(self) -> int:
        self._seq += 1
        return self._seq

    # ---- transcript ---------------------------------------------------------
    def add_caller(self, text: str, lang: str | None = None, kind: str = "speech") -> dict:
        self.consecutive_error_recoveries = 0
        entry = {
            "id": self.next_id(), "role": "caller", "text": text, "lang": lang or self.language,
            "kind": kind, "at": time.time(),
        }
        self.transcript.append(entry)
        if kind == "speech":
            self.history.append({"role": "user", "content": text})
        return entry

    def add_agent(self, text: str) -> dict:
        entry = {
            "id": self.next_id(), "role": "agent", "text": text, "lang": self.language, "spoken": None,
            "rolledBack": None, "interruptedAtMs": None, "at": time.time(),
        }
        self.transcript.append(entry)
        self.history.append({"role": "assistant", "content": text})
        return entry

    def add_system(self, text: str) -> dict:
        entry = {"id": self.next_id(), "role": "system", "text": text, "lang": self.language, "at": time.time()}
        self.transcript.append(entry)
        return entry

    def apply_interrupt(self, utterance_until: str, duration_ms: int | None) -> dict | None:
        """Roll back the unread tail of the agent's last utterance."""
        for entry in reversed(self.transcript):
            if entry["role"] != "agent":
                continue
            if entry.get("rolledBack") is not None:
                return None
            spoken, tail = rollback(entry["text"], utterance_until or "")
            entry["spoken"] = spoken
            entry["rolledBack"] = tail
            entry["interruptedAtMs"] = duration_ms
            # The model should only "remember" what the caller actually heard.
            for msg in reversed(self.history):
                if msg["role"] == "assistant":
                    msg["content"] = (spoken + " [caller interrupted]").strip()
                    break
            return {"spoken": spoken, "rolledBack": tail, "entryId": entry["id"]}
        return None

    def log_frame(self, direction: str, data: dict) -> None:
        self.frames.append({"dir": direction, "at": time.time(), "data": data})
        self.frames_seen += 1
        if len(self.frames) > MAX_FRAMES:
            del self.frames[: len(self.frames) - MAX_FRAMES]

    # ---- snapshot -----------------------------------------------------------
    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        locked_for = max(0, math.ceil(self.pin_locked_until - now))
        failures = 0 if self.pin_locked_until and not locked_for else self.pin_failures
        return {
            "sessionId": self.session_id,
            "mode": self.mode,
            "demo": self.demo,
            "status": self.status,
            "language": self.language,
            "startedAt": self.started_at,
            "now": now,
            "caller": self.caller,
            "llm": self.llm,
            "pin": {
                "buffer": self.pin_buffer,
                "failures": failures,
                "remaining": max(0, 5 - failures),
                "lockedFor": locked_for,
                "verified": self.pet_verified,
            },
            "pet": self.pet,
            "slots": {
                "species": self.slots.species,
                "weightKg": self.slots.weight_kg,
                "toxin": self.slots.toxin,
                "amount": self.slots.amount,
                "unit": self.slots.unit,
                "minutesSinceIngestion": self.slots.minutes_since(now),
                "symptoms": sorted(self.slots.symptoms),
                "parts": self.slots.parts,
            },
            "assessment": self.assessment,
            "assessmentHistory": [
                {"doseMgKg": a["doseMgKg"], "tier": a["tier"], "revision": a.get("revision")}
                for a in self.assessment_history
            ],
            "clinics": self.clinics,
            "recommendedClinic": self.recommended_clinic,
            "case": self.case,
            "revisions": self.revisions,
            "sms": self.sms,
            "handoff": self.handoff,
            "transferPending": self.transfer_pending,
            "redFlag": self.red_flag,
            "directory": self.directory_kind,
            "partialPrompt": self.partial_prompt,
            "transcript": self.transcript,
            "tools": self.tools,
            "voiceTelemetry": self.voice_telemetry.snapshot(),
            "frames": self.frames[-80:],
        }
