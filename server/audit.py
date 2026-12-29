"""Redacted export of one call, for reading offline: relay frames, tool timings, case revisions and SBAR fields.

Redaction happens here, so the downloaded file is clean whoever asked for it. PINs, phone numbers and account
identifiers are masked; settings and credentials are never read. Invisible characters are removed before matching, so
they cannot split a number or a key past the patterns.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from . import __version__
from .session import CallSession

SCHEMA = "pawline.audit/v1"
MASK = "••••"
REDACTION_NOTE = "PIN digits, phone numbers and account identifiers are masked. No credentials are included."
SECRET_KEYS = {"pin", "buffer", "accountSid", "callerName"}
PHONE_KEYS = {"from", "to", "caller", "called", "forwardedFrom"}
ACUITY = {"CRITICAL_ER": "RED", "URGENT_ER": "AMBER", "VET_CALLBACK": "AMBER", "SAFE_MONITOR": "GREEN"}

# Characters nobody sees: Unicode format (Cf) and default-ignorable code points, plus non-whitespace controls.
HIDDEN_RE = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u115f\u1160"
    "\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)

_SEP = r"[\s,.-]{0,2}"
_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve)"


def _spoken_pin(keyword: str, edge: str) -> re.Pattern[str]:
    digits = rf"(?:\d{_SEP}){{3}}\d"
    words = rf"(?:{edge}{_WORD}{edge}[\s,-]*){{4,}}"
    return re.compile(rf"({keyword}[^0-9.?!]{{0,20}}?)({digits}|{words})", re.IGNORECASE)


# E.164, plus the spaced, dashed and bracketed forms a caller says or types, each as (guard, number, guard).
_PHONES = (
    (r"(?<![\w.])", r"\+[1-9](?:[\s().-]{0,3}\d){6,14}", r"(?!\w)"),  # international
    (r"(?<![\w.+-])", r"(?:1[\s.-]?)?(?:\(\d{3}\)|\d{3}[\s.-]?)\s?\d{3}[\s.-]?\d{4}", r"(?!\w|[.-]\d)"),  # North American
    (r"(?<![\w.-])", r"\d{3}-\d{4}", r"(?!\w|-\d)"),  # local 7-digit
)
# The guards stop a match inside a longer word or number.
PHONE_RE = re.compile("|".join(before + number + after for before, number, after in _PHONES))
# "My PIN is 2 4 0 9" or "the code is two four zero nine": masked even if it is not a PIN on file.
SPOKEN_PIN_RE = _spoken_pin(r"\b(?:pin|code|c[oó]digo)\b", r"\b")
ACCOUNT_RE = re.compile(r"\b(?:AC|SK)[0-9a-fA-F]{32}\b|\bsk-[A-Za-z0-9_-]{16,}")
# Text that carried hidden characters is matched without guards: removing those can glue a secret to its neighbour
# ("call" + U+200B + the number). A phone match then takes the rest of its digit run with it.
GLUED_PHONE_RE = re.compile("(?:" + "|".join(number for _, number, _ in _PHONES) + r")\d*")
GLUED_SPOKEN_PIN_RE = _spoken_pin(r"(?:pin|code|c[oó]digo)(?![a-z])", "")  # "Pinscher 1026 mg" is still no PIN
GLUED_ACCOUNT_RE = re.compile(r"(?:AC|SK)[0-9a-fA-F]{32}|sk-[A-Za-z0-9_-]{16,}")


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).isoformat(timespec="milliseconds")


def entered_pins(s: CallSession) -> set[str]:
    """Every full PIN tried on this call, right or wrong."""
    tried = (HIDDEN_RE.sub("", str(t["args"].get("pin", ""))).strip()
             for t in s.tools if t["name"] == "lookup_pet_record")
    return {pin for pin in tried if len(pin) >= 4 and pin.isdigit()}


def _mask(text: str, pins: set[str], glued: bool) -> str:
    if glued:
        text = GLUED_ACCOUNT_RE.sub(MASK, text)  # before an unguarded pattern can bite digits out of a key
    # Phones first: a PIN pass could otherwise break a number apart and leave the rest of it in the file.
    text = (GLUED_PHONE_RE if glued else PHONE_RE).sub(lambda m: f"{MASK} {m.group()[-4:]}", text)
    text = (GLUED_SPOKEN_PIN_RE if glued else SPOKEN_PIN_RE).sub(lambda m: m.group(1) + MASK, text)
    for pin in pins:
        digits = _SEP.join(pin)
        text = re.sub(digits if glued else rf"(?<![0-9A-Za-z]){digits}(?![0-9A-Za-z])", MASK, text)
    return text if glued else ACCOUNT_RE.sub(MASK, text)


def redact(value: Any, pins: set[str], key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {k: redact(v, pins, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, pins, key) for v in value]
    if value in (None, ""):
        return value
    if key == "digit":
        return "•"
    if key in SECRET_KEYS:
        return MASK
    if not isinstance(value, str):
        return value
    text = HIDDEN_RE.sub("", value)
    glued = text != value
    if key in PHONE_KEYS and sum(c.isdigit() for c in text) >= 7:
        return f"{MASK} {text[-4:]}"
    text = _mask(text, pins, glued)
    # Fullwidth and other compatibility forms hide digits and letters from the patterns. Fold them and look again, but
    # keep the original characters (º, ½) unless that turns something up.
    folded = unicodedata.normalize("NFKC", text)
    if folded != text and (masked := _mask(folded, pins, glued)) != folded:
        return masked
    return text


def _sbar(s: CallSession) -> dict | None:
    case, a = s.case, s.assessment
    if case is None or a is None:
        return None
    handoff = s.handoff
    return {
        "caseId": case["caseId"],
        "revision": case["revision"],
        "tier": case["tier"],
        "acuity": ACUITY[case["tier"]],
        "priority": case["erBayPriority"],
        "bay": case["erBayCode"],
        "clinic": {"name": case["erClinicName"], "address": case["erClinicAddress"]},
        "patient": {k: case.get(k) for k in ("petName", "species", "breed", "weightKg", "verified")},
        "exposure": {k: a.get(k) for k in ("toxin", "toxinName", "compound", "amountText", "totalMg", "doseMgKg",
                                           "formula", "band", "assumption", "anyExposure", "symptoms")},
        "thresholdsMgKg": [] if a["anyExposure"] else a["bands"],
        "sources": a["sources"],
        "erProtocol": a["erProtocol"],
        "contraindications": a["emesis"]["contraindications"],
        "ownerChecklist": a["checklist"],
        "alsoReported": case.get("alsoReported", []),
        "earlierExposure": case.get("earlierExposure"),
        "handoff": handoff and {k: handoff.get(k) for k in ("status", "reason", "vetLine", "whisper")},
    }


def build_audit(s: CallSession, engine: str, now: float) -> dict:
    frames, tools = list(s.frames), list(s.tools)
    first = frames[0]["at"] if frames else 0.0
    dropped = s.frames_seen - len(frames)
    latencies = [t["latencyMs"] for t in tools]
    export = {
        "schema": SCHEMA,
        "generatedAt": _iso(now),
        "app": {"name": "Pawline", "version": __version__, "engine": engine},
        "redaction": REDACTION_NOTE,
        "session": {
            "sessionId": s.session_id, "mode": s.mode, "demo": s.demo, "status": s.status, "language": s.language,
            "startedAt": _iso(s.started_at), "pinVerified": s.pet is not None,
        },
        "conversationRelay": {
            "framesSeen": s.frames_seen,
            "framesIncluded": len(frames),
            "frames": [
                {"seq": dropped + i + 1, "dir": f["dir"], "offsetMs": round((f["at"] - first) * 1000),
                 "type": f["data"].get("type"), "data": f["data"]}
                for i, f in enumerate(frames)
            ],
        },
        "tools": {
            "count": len(tools),
            "totalLatencyMs": round(sum(latencies), 2),
            "maxLatencyMs": max(latencies, default=0),
            "calls": [{k: t[k] for k in ("id", "name", "ok", "latencyMs", "args", "result")} | {"at": _iso(t["at"])}
                      for t in tools],
        },
        "caseRevisions": [
            {"revision": r["revision"], "reason": r["reason"], "at": _iso(r["at"]), "diff": r["diff"], "data": r["data"]}
            for r in s.revisions
        ],
        "sbar": _sbar(s),
        "sms": [{k: m.get(k) for k in ("caseId", "revision", "status", "to", "body")} for m in s.sms],
    }
    return redact(export, entered_pins(s))
