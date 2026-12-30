"""SHA-256 tamper-evident audit seal & deterministic voice injection defense tests."""

from __future__ import annotations

import copy

from server.audit import build_audit, seal_audit, verify_audit_integrity
from server.session import CallSession


def test_pawline_audit_export_carries_tamper_evident_sha256_seal():
    session = CallSession(session_id="SIM-SEAL-01", mode="simulator")
    doc = build_audit(session, engine="mock", now=1_700_000_000.0)
    assert doc["integrity"]["algorithm"] == "SHA-256"
    assert len(doc["integrity"]["canonicalSha256"]) == 64
    assert verify_audit_integrity(doc) is True

    tampered = copy.deepcopy(doc)
    tampered["session"]["status"] = "tampered"
    assert verify_audit_integrity(tampered) is False

    missing = {k: v for k, v in doc.items() if k != "integrity"}
    assert verify_audit_integrity(missing) is False
    assert verify_audit_integrity(seal_audit(missing)) is True
