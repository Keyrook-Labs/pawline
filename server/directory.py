"""Which veterinary ERs a caller may be told about.

The seeded Seattle clinics are a demo directory: their 555 numbers, wait times and "bays" are invented, so they are only
ever shown in the browser simulator, labelled as simulated. A real caller hears a clinic only if the operator configured
it in ``PAWLINE_CLINIC_DIRECTORY_JSON`` and it covers that caller. Otherwise they are told to go to their nearest 24-hour
emergency hospital and given ASPCA Animal Poison Control. Pawline has no clinic booking API, so it never says a bay or bed
is reserved with any real clinic.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger("pawline.directory")

DEMO = "demo"
VERIFIED = "verified"
NONE = "none"

DEMO_LABEL = "Demo ER Directory · Seattle 555 (Simulated Hold)"
VERIFIED_LABEL = "Configured clinic directory · no bay reserved"
NONE_LABEL = "No verified clinic for this caller"
LABELS = {DEMO: DEMO_LABEL, VERIFIED: VERIFIED_LABEL, NONE: NONE_LABEL}

# ASPCA Animal Poison Control Center, 24/7. A consultation fee may apply.
APCC_PHONE = "888-426-4435"
NEAREST_ER = "your nearest 24-hour emergency animal hospital"

_PREFIX = re.compile(r"^\+\d{1,11}$")


def _coverage(value: object) -> str | list[str] | None:
    """``"all"`` or caller-ID prefixes such as ``["+1206"]``. Anything else covers nobody."""
    if value == "all":
        return "all"
    if isinstance(value, list):
        prefixes = [str(p) for p in value if _PREFIX.match(str(p))]
        return prefixes or None
    return None


def _entry(raw: object, index: int) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name, address, phone = (str(raw.get(k) or "").strip() for k in ("name", "address", "phone"))
    if not (name and address and phone):
        return None
    number = raw.get("distance_mi")
    wait = raw.get("wait_min")
    return {
        "id": f"verified-{index}", "name": name[:80], "address": address[:160], "phone": phone[:32],
        "distance_mi": float(number) if isinstance(number, (int, float)) else None,
        "wait_min": int(wait) if isinstance(wait, (int, float)) else None,
        "oxygen": bool(raw.get("oxygen", False)), "dialysis": bool(raw.get("dialysis", False)),
        "coverage": _coverage(raw.get("coverage")),
    }


def load_directory(source: str | None) -> list[dict]:
    """Clinics from inline JSON or a JSON file path. A broken entry is skipped, never guessed at."""
    if not source or not source.strip():
        return []
    text = source.strip()
    try:
        if not text.startswith("["):
            text = Path(text).read_text(encoding="utf-8")
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("expected a JSON array of clinics")
    except (OSError, ValueError) as exc:
        log.warning("PAWLINE_CLINIC_DIRECTORY_JSON ignored: %s", exc)
        return []
    clinics = [c for i, raw in enumerate(data) if (c := _entry(raw, i))]
    if len(clinics) < len(data):
        log.warning("PAWLINE_CLINIC_DIRECTORY_JSON: skipped %d entries missing name, address or phone",
                    len(data) - len(clinics))
    return clinics


def covering(clinics: list[dict], caller: str | None) -> list[dict]:
    """The verified clinics that serve this caller. A browser or WebRTC caller has no number to match a prefix."""
    number = caller if caller and caller.startswith("+") else ""
    return [c for c in clinics
            if c["coverage"] == "all" or (number and c["coverage"] and number.startswith(tuple(c["coverage"])))]


def kind_for(clinics: list[dict], mode: str, caller: str | None, demo: bool = False) -> str:
    """Guided replays always use the demo list; a phone caller only ever gets a verified clinic or none."""
    if demo:
        return DEMO
    if covering(clinics, caller):
        return VERIFIED
    return NONE if mode == "twilio" else DEMO
