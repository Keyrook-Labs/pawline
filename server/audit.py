"""Redacted export of one call, for reading offline: relay frames, transcript, tool timings, case revisions, the vet
transfer and SBAR fields.

Redaction happens here, so the downloaded file is clean whoever asked for it. PINs, owner names, phone numbers, emails,
street addresses, Twilio SIDs (CallSid included) and API keys are masked before export.
Clinic addresses stay, since they are where the pet is going. Invisible characters are removed before matching, so they
cannot split a number or a key past the patterns.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Iterable

from . import __version__
from .db import SEED_CLINICS
from .session import CallSession

SCHEMA = "pawline.audit/v1"
MASK = "••••"
REDACTION_NOTE = ("PIN digits, owner names, phone numbers, emails, street addresses, Twilio SIDs and API keys are "
                  "masked. Clinic addresses are kept. No credentials are included.")
SECRET_KEYS = {"pin", "buffer", "accountsid", "callername", "owner", "ownername", "owner_name", "owner_phone", "email"}
PHONE_KEYS = {"from", "to", "caller", "called", "forwardedfrom"}
# Identifiers keep their last four characters, so frames can still be matched to each other.
SID_KEYS = {"callsid", "sessionid", "parentcallsid", "dialcallsid", "streamsid", "messagesid", "smssid", "sid"}
ADDRESS_KEYS = {"address", "erclinicaddress", "street", "city", "zip", "zipcode", "postalcode", "callercity",
                "callerstate", "callerzip", "fromcity", "fromstate", "fromzip", "tocity", "tostate", "tozip"}
PUBLIC_ADDRESSES = frozenset(c["address"] for c in SEED_CLINICS)
PUBLIC_HOTLINES = ("888-426-4435", "1-888-426-4435")
ACUITY = {"CRITICAL_ER": "RED", "URGENT_ER": "AMBER", "VET_CALLBACK": "AMBER", "SAFE_MONITOR": "GREEN"}

# Characters nobody sees: Unicode format (Cf) and default-ignorable code points, plus non-whitespace controls.
HIDDEN_RE = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u115f\u1160"
    "\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)
GEMINI_KEY_RE = re.compile(r"AIza[A-Za-z0-9_-]{35,}")
CREDENTIAL_FIELDS = {"geminiapikey", "xgoogapikey", "authorization", "apikey", "xapikey", "authtoken",
                     "twilioauthtoken", "accesstoken", "clientsecret", "apisecret", "xconsoleapikey"}
BEARER_RE = re.compile(r"(?i:\bbearer\s+[\w.~+/=-]+)")

_SEP = r"[\s,.-]{0,2}"
_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve)"


def _spoken_pin(keyword: str, edge: str) -> re.Pattern[str]:
    digits = rf"(?:\d{_SEP}){{1,3}}\d"
    words = rf"(?:{edge}{_WORD}{edge}[\s,-]*){{2,}}"
    return re.compile(rf"({keyword}[^0-9.?!]{{0,28}}?)({digits}|{words})", re.IGNORECASE)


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
# Twilio SIDs (account, call, key, message, recording, virtual agent...) and model provider keys.
_SID = r"(?:AC|AP|CA|CF|MM|MZ|PN|RE|SK|SM|VX)[0-9a-fA-F]{32}"
ACCOUNT_RE = re.compile(rf"\b{_SID}\b|\bsk-[A-Za-z0-9_-]{{16,}}")
# Text that carried hidden characters is matched without guards: removing those can glue a secret to its neighbour
# ("call" + U+200B + the number). A phone match then takes the rest of its digit run with it.
GLUED_PHONE_RE = re.compile("(?:" + "|".join(number for _, number, _ in _PHONES) + r")\d*")
GLUED_SPOKEN_PIN_RE = _spoken_pin(r"(?:pin|code|c[oó]digo)(?![a-z])", "")  # "Pinscher 1026 mg" is still no PIN
GLUED_ACCOUNT_RE = re.compile(rf"{_SID}|sk-[A-Za-z0-9_-]{{16,}}")

# Written and dictated emails: "maya@example.com", "maya at example dot com".
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[\w.+-]+\s+(?:at|arroba)\s+[\w-]+(?:\s+(?:dot|punto)\s+[\w-]+)*"
                      r"\s+(?:dot|punto)\s+(?:com|net|org|edu|io|co|us)\b", re.IGNORECASE)
PARTIAL_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]*")
PARTIAL_URL_RE = re.compile(
    r"\b(?:https?:/{0,2}|ftp:/?/?|www\.)\S*|"
    r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?",
    re.IGNORECASE,
)
PARTIAL_KEY_RE = re.compile(
    r"\b(?:[a-z]{2}[0-9a-f]{32}|(?:AC|AP|CA|CF|MM|MZ|PN|RE|SK|SM|VX)[0-9a-f]{8,})"
    r"|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|eyJ)[\w.-]*"
    r"|\b(?:api[ _-]*key|auth[ _-]*token|access[ _-]*token|client[ _-]*secret|"
    r"secret[ _-]*key|api[ _-]*secret|bearer)\b(?:\s+is\b)?[\s:=]+[\"']?[^\s,;\"']+"
    r"|\b[0-9a-f]{24,}\b",
    re.IGNORECASE,
)
PARTIAL_SPOKEN_PIN_RE = re.compile(
    rf"(\b(?:pin|code|c[oó]digo)\b[^.?!\d]{{0,28}}?)(\d+|\b{_WORD}\b)"
    rf"((?:[\s,-]+(?:\d+|\b{_WORD}\b))*)",
    re.IGNORECASE,
)


_UNITS = r"(?:minutes?|mins?|hours?|hrs?|miles?|mi|mg|kg|lbs?|pounds?|grams?|oz|bars?|tablets?|pills?|squares?|pieces?)\b"
_APT = r"(?:,?\s*(?:apt|apartment|unit|suite|ste)\.?\s*[\w-]+|,?\s*#\s*[\w-]+)?"
ADDRESS_RE = re.compile(
    # "12 oak street": a full street word in any case. "7 minute drive" and "2 on the way" are not addresses.
    rf"(?i:\b\d{{1,6}}[a-z]?\s+(?:(?!{_UNITS}|ago\b|of\b|the\b|on\b|in\b|at\b)[\w.'-]+\s+){{1,4}}?"
    rf"(?:street|avenue|boulevard|road|lane|court|terrace|parkway|highway)\b\.?{_APT})"
    # "1420 Fairview Ave N": abbreviations only after capitalised names.
    rf"|\b\d{{1,6}}\s+(?:[NSEW]\.?\s+)?(?:[A-ZÀ-Þ0-9][\w.'-]*\s+){{1,4}}?"
    rf"(?:St|Ave|Av|Rd|Blvd|Dr|Drive|Ln|Ct|Way|Pl|Place|Cir|Circle|Pkwy|Hwy)\b\.?(?:\s+(?:N|S|E|W|NE|NW|SE|SW)\b)?"
    rf"(?i:{_APT})"
    r"|(?i:\b(?:calle|avenida|av\.|carrera|paseo)\s+(?:[\wÀ-ÿ'.-]+\s+){0,4}?(?:n[uú]mero\s+|no\.\s*|#\s*)?\d{1,6}\b)"
    r"|\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b"
)
NAME_INTRO_RE = re.compile(
    r"(?i:\b(?:my name is|my name's|me llamo|mi nombre es))\s+([^\W\d_][\w'’-]+(?:\s+[^\W\d_][\w'’-]+){0,2})"
    r"|(?i:\b(?:this is|i'?m|i am|call me|soy))\s+([^\W\d_][\w'’-]+\s+[^\W\d_][\w'’-]+)"
)
_NON_NAME_WORDS = frozenset({
    "a", "an", "the", "my", "our", "his", "her", "your", "their", "dog", "cat", "puppy", "kitten", "pet", "vet",
    "not", "no", "very", "really", "so", "too", "just", "only", "still", "here", "there", "now", "about", "from",
    "for", "with", "at", "in", "on", "to", "calling", "worried", "scared", "panic", "panicking", "freaking",
    "unsure", "sure", "fine", "okay", "ok", "sorry", "emergency", "urgent", "seizing", "shaking", "vomiting",
    "going", "heading", "driving", "taking", "un", "una", "el", "la", "mi", "su", "perro", "gato", "muy", "estoy",
})


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).isoformat(timespec="milliseconds")


def scrub_gemini_credentials(value: Any, api_key: str | None = None) -> Any:
    """Mask Google API keys in text and credentials in named JSON fields."""
    def scrub_text(text: str) -> str:
        if api_key:
            text = text.replace(api_key, MASK)
        folded = unicodedata.normalize("NFKC", HIDDEN_RE.sub("", text))
        masked = BEARER_RE.sub(MASK, GEMINI_KEY_RE.sub(MASK, folded))
        if api_key:
            masked = masked.replace(api_key, MASK)
        return masked if masked != folded else text

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            return scrub_text(item)
        if isinstance(item, dict):
            return {scrub_text(k): MASK if re.sub(r"[-_ ]", "", HIDDEN_RE.sub("", k).lower()) in CREDENTIAL_FIELDS
                    else walk(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [walk(v) for v in item]
        return item

    return walk(value)


def redact_partial_prompt(text: str, session_id: str) -> str | None:
    """Scrub interim speech before it can enter a session. Even a lone digit may be the start of a PIN."""
    if len(text) > 4096:
        return MASK
    visible = HIDDEN_RE.sub("", text)
    glued = visible != text
    text = unicodedata.normalize("NFKC", visible).replace(session_id, MASK)
    text = PARTIAL_EMAIL_RE.sub(MASK, EMAIL_RE.sub(MASK, text))
    text = PARTIAL_URL_RE.sub(MASK, text)
    if glued:
        text = GLUED_ACCOUNT_RE.sub(MASK, text)
    text = PARTIAL_KEY_RE.sub(MASK, text)
    text = GLUED_PHONE_RE.sub(MASK, text)
    text = PARTIAL_SPOKEN_PIN_RE.sub(
        lambda m: m.group(1) + MASK if any(ch.isalpha() for ch in m.group(2) + m.group(3)) else m.group(), text
    )
    return re.sub(r"\d", "•", text).strip()[:1000] or None


def entered_pins(s: CallSession) -> set[str]:
    """Every full PIN tried on this call, right or wrong."""
    tried = (HIDDEN_RE.sub("", str(t["args"].get("pin", ""))).strip()
             for t in s.tools if t["name"] == "lookup_pet_record")
    return s.attempted_pins | {pin for pin in tried if len(pin) >= 4 and pin.isdigit()}


def name_patterns(names: Iterable[str], glued: bool) -> list[re.Pattern[str]]:
    """Each full name, then each part of it, as whole words: "Maya Chen", "Maya", "Chen"."""
    found: list[re.Pattern[str]] = []
    wanted: list[str] = []
    for name in names:
        full = " ".join(HIDDEN_RE.sub("", name).split())
        if len(full) >= 2:
            wanted += [full, *(part for part in re.split(r"[\s,]+", full) if len(part) >= 2)]
    for word in sorted(dict.fromkeys(wanted), key=len, reverse=True):
        body = r"\s+".join(map(re.escape, word.split()))
        flags = re.IGNORECASE if len(word) >= 3 else 0  # "Al" or "Jo" only as written
        found.append(re.compile(body if glued else rf"(?<![\w]){body}(?![\w])", flags))
    return found


def _mask_addresses(text: str, public: frozenset[str]) -> str:
    """Caller addresses go; the clinic's stays, since it is where the pet is headed."""
    kept: list[str] = []
    for address in sorted(public, key=len, reverse=True):
        if address and address in text:
            text = text.replace(address, chr(0xE000 + len(kept)))
            kept.append(address)
    text = ADDRESS_RE.sub(MASK, text)
    for i, address in enumerate(kept):
        text = text.replace(chr(0xE000 + i), address)
    return text


def _mask(text: str, pins: set[str], glued: bool, names: list[re.Pattern[str]], public: frozenset[str],
          ids: tuple[str, ...]) -> str:
    for session_id in ids:  # a simulator session ID opens that call's feed, wherever it is quoted
        text = text.replace(session_id, f"{MASK}{session_id[-4:]}")
    if glued:
        text = GLUED_ACCOUNT_RE.sub(MASK, text)  # before an unguarded pattern can bite digits out of a key
    text = EMAIL_RE.sub(f"{MASK}@{MASK}", text)
    text = _mask_addresses(text, public)
    # Phones first: a PIN pass could otherwise break a number apart and leave the rest of it in the file.
    # Preserve public emergency hotlines (e.g. ASPCA Animal Poison Control 888-426-4435) through EVERY redaction pass
    # (including tried PINs like 4435!).
    hotlines: list[str] = []
    for num in PUBLIC_HOTLINES:
        if num in text:
            text = text.replace(num, chr(0xE100 + len(hotlines)))
            hotlines.append(num)
    text = (GLUED_PHONE_RE if glued else PHONE_RE).sub(lambda m: f"{MASK} {m.group()[-4:]}", text)
    text = (GLUED_SPOKEN_PIN_RE if glued else SPOKEN_PIN_RE).sub(lambda m: m.group(1) + MASK, text)
    for pin in pins:
        digits = _SEP.join(pin)
        text = re.sub(digits if glued else rf"(?<![0-9A-Za-z]){digits}(?![0-9A-Za-z])", MASK, text)
    for pattern in names:
        text = pattern.sub(MASK, text)
    text = text if glued else ACCOUNT_RE.sub(MASK, text)
    for i, num in enumerate(hotlines):
        text = text.replace(chr(0xE100 + i), num)
    return text


def redact(value: Any, pins: set[str], key: str | None = None, *, names: Iterable[str] = (),
           public: Iterable[str] = PUBLIC_ADDRESSES, ids: Iterable[str] = (), gemini_key: str | None = None) -> Any:
    names, public = tuple(names), frozenset(public)
    compiled = {False: name_patterns(names, False), True: name_patterns(names, True)}
    ids = tuple(sorted((i for i in ids if i and len(i) >= 8), key=len, reverse=True))

    def walk(value: Any, key: str | None) -> Any:
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(v, key) for v in value]
        if value in (None, ""):
            return value
        lowered = (key or "").lower()
        if lowered == "digit":
            return "•"
        if lowered in SECRET_KEYS or (lowered == "buffer"):
            return MASK
        if not isinstance(value, str):
            return value
        text = HIDDEN_RE.sub("", value)
        glued = text != value
        if lowered in PHONE_KEYS and sum(c.isdigit() for c in text) >= 7:
            return f"{MASK} {text[-4:]}"
        if lowered in SID_KEYS:
            return f"{MASK}{text[-4:]}" if len(text) > 8 else MASK
        if lowered in ADDRESS_KEYS and text not in public:
            return MASK
        text = _mask(text, pins, glued, compiled[glued], public, ids)
        # Fullwidth and other compatibility forms hide digits and letters from the patterns. Fold them and look again,
        # but keep the original characters (º, ½) unless that turns something up.
        folded = unicodedata.normalize("NFKC", text)
        if folded != text and (masked := _mask(folded, pins, glued, compiled[glued], public, ids)) != folded:
            return masked
        return text

    return walk(scrub_gemini_credentials(value, gemini_key), key)


def owner_names(s: CallSession, on_file: Iterable[str] = ()) -> set[str]:
    """Every owner this call could name: records it touched, all owners on file, and self-introductions."""
    names = {(s.pet or {}).get("owner")}
    names |= {r["data"].get("owner") for r in s.revisions}
    names |= {(t["result"].get("pet") or {}).get("owner") for t in s.tools if isinstance(t.get("result"), dict)}
    names |= set(on_file)
    for entry in s.transcript:
        if entry["role"] == "caller":
            for m in NAME_INTRO_RE.finditer(entry["text"]):
                if found := (m.group(1) or m.group(2)):
                    parts = [w.strip(".,!?;:'\"") for w in found.split()]
                    if m.group(1) or (len(parts) >= 2 and all(w.lower() not in _NON_NAME_WORDS for w in parts)):
                        names.add(" ".join(parts))
    return {n for n in names if n}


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


def build_audit(s: CallSession, engine: str, now: float, owners: Iterable[str] = (),
                clinic_addresses: Iterable[str] = (), *, gemini_key: str | None = None) -> dict:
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
        "transcript": [{k: t.get(k) for k in ("id", "role", "text", "lang", "kind", "spoken", "rolledBack")}
                       for t in s.transcript],
        "voiceTelemetry": s.voice_telemetry.snapshot(),
        "handoff": s.handoff and {k: s.handoff.get(k) for k in (
            "status", "reason", "caseId", "revision", "vetLine", "whisper", "events", "acceptedAt", "acceptedRevision",
            "revisionMatched")},
        "redFlag": s.red_flag,
        "sbar": _sbar(s),
        "sms": [{k: m.get(k) for k in ("caseId", "revision", "status", "to", "body")} for m in s.sms],
    }
    public = PUBLIC_ADDRESSES | set(clinic_addresses) | {c.get("address") for c in s.clinics if c.get("address")}
    public |= {r["data"].get("erClinicAddress") for r in s.revisions if r["data"].get("erClinicAddress")}
    setup_ids = [f["data"].get(k) for f in frames if f["data"].get("type") == "setup" for k in ("callSid", "sessionId")]
    ids = [s.session_id, *(str(i) for i in setup_ids if i)]
    redacted = redact(export, entered_pins(s), names=owner_names(s, owners), public=public, ids=ids, gemini_key=gemini_key)
    return seal_audit(redacted)


def _canonical_audit_bytes(document: dict) -> bytes:
    payload = {k: v for k, v in document.items() if k != "integrity"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def seal_audit(document: dict) -> dict:
    """Attach a canonical SHA-256 tamper-evident integrity digest to a redacted audit export."""
    digest = hashlib.sha256(_canonical_audit_bytes(document)).hexdigest()
    return {**document, "integrity": {"algorithm": "SHA-256", "canonicalSha256": digest}}


def verify_audit_integrity(document: dict) -> bool:
    """Return True iff the audit document matches its canonical SHA-256 digest."""
    integrity = document.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != "SHA-256":
        return False
    expected = integrity.get("canonicalSha256")
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    actual = hashlib.sha256(_canonical_audit_bytes(document)).hexdigest()
    return actual == expected
