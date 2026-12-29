"""State of the vet-accepted transfer.

    bridging → whispering → vet_accepted → completed
                          ↘ vet_declined | no_answer | busy | failed | canceled

Twilio drives it: ``<Number url>`` fetches the whisper, ``<Gather>`` posts the vet's digit and ``<Dial action>`` reports
how the call ended. The owner counts as connected only after the vet presses 1, so a voicemail box never receives them.
"""

from __future__ import annotations

from .session import CallSession

PENDING = ("bridging", "whispering")
CONNECTED = ("vet_accepted", "completed")
FAILED = ("vet_declined", "no_answer", "busy", "failed", "canceled")

_DIAL_FAILURES = {"busy": "busy", "no-answer": "no_answer", "failed": "failed", "canceled": "canceled"}

_LOG = {
    "whispering": "ER vet answered and is hearing the Rev {revision} briefing",
    "vet_accepted": "ER vet pressed 1: accepted, bridging to owner (Rev {revision})",
    "completed": "Transfer completed: bridge confirmed, owner spoke with the ER vet",
    "vet_declined": "ER vet declined the transfer",
    "no_answer": "ER vet did not accept: no answer",
    "busy": "ER vet line was busy",
    "failed": "The call to the ER vet failed",
    "canceled": "The call to the ER vet was canceled",
}


def _set(session: CallSession, status: str, now: float) -> None:
    handoff = session.handoff
    if handoff["status"] == status:
        return
    handoff["status"] = status
    handoff["events"].append({"status": status, "at": now})
    session.add_system(_LOG[status].format(revision=handoff["revision"] or "1"))
    if session.case is not None:
        session.case["status"] = ("VET_ACCEPTED" if status == "vet_accepted" else "TRANSFERRED" if status == "completed"
                                  else "HANDOFF" if status in PENDING else "TRANSFER_FAILED")


def vet_answered(session: CallSession, now: float) -> None:
    """The vet picked up and is hearing the whisper."""
    if session.handoff and session.handoff["status"] == "bridging":
        _set(session, "whispering", now)


def vet_digits(session: CallSession, digits: str, revision: int | None, now: float) -> bool:
    """The vet's answer to "Press 1". True when the call should bridge."""
    handoff = session.handoff
    if not handoff:
        return digits == "1"
    if handoff["status"] in CONNECTED:  # a retried webhook never un-accepts
        return True
    if handoff["status"] in FAILED:  # a late press-1 never reopens a failed/canceled transfer
        return False
    if digits != "1":
        _set(session, "vet_declined" if digits else "no_answer", now)
        return False
    current = session.case["revision"] if session.case else None
    heard = revision if revision is not None else handoff["revision"]
    handoff["acceptedAt"] = now
    handoff["acceptedRevision"] = heard
    handoff["revisionMatched"] = None if current is None else heard == current
    _set(session, "vet_accepted", now)
    return True


def dial_finished(session: CallSession, dial_status: str, bridged: str | None, now: float) -> bool:
    """``<Dial action>``. True only when the vet had accepted and the two were connected."""
    handoff = session.handoff
    if not handoff:
        return dial_status in ("completed", "answered") and bridged != "false"
    accepted = handoff["status"] in CONNECTED
    if accepted and dial_status in ("completed", "answered") and bridged != "false":
        _set(session, "completed", now)
        return True
    failure = _DIAL_FAILURES.get(dial_status)
    if accepted:
        _set(session, failure or "failed", now)
    elif handoff["status"] not in FAILED:
        # "completed" without a 1 is a vet who answered and hung up, or a voicemail box.
        _set(session, failure or "no_answer", now)
    return False


def is_live(session: CallSession) -> bool:
    """A call worth showing someone who starts watching now: still talking, or still being transferred."""
    if session.status == "active":
        return True
    return session.handoff is not None and session.handoff["status"] in (*PENDING, "vet_accepted")
