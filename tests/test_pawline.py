"""Pawline backend test-suite: toxicology maths, TwiML, security, PIN lockout, barge-in, handoff, E2E."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from server import toxicology as tx
from server.config import Settings
from server.db import Database
from server.llm import (
    AnthropicEngine, MockTriageEngine, OpenAIEngine, amount_phrase, detect_language_switch, make_engine,
    parse_utterance,
)
from server.main import create_app
from server.security import (
    SlidingWindowLimiter, compute_twilio_signature, same_origin, validate_twilio_signature,
)
from server.session import CallSession, rollback, spoken_prefix_index
from server.tools import ToolRunner, build_whisper

AUTH = "test_auth_token_0123456789abcdef"
BISCUIT_KG = 9.98
MOCHI_KG = 4.31


class FakeClock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def make_settings(tmp_path: Path, **kw) -> Settings:
    base = dict(db_path=str(tmp_path / "pawline-test.db"), static_dir=str(tmp_path / "no-static"))
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def client(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    with TestClient(app) as c:
        yield c


def runner_for(tmp_path, clock, **kw) -> tuple[ToolRunner, CallSession]:
    s = CallSession(session_id="SIM-unit")
    return ToolRunner(s, Database(str(tmp_path / "unit.db")), make_settings(tmp_path, **kw), clock=clock), s


def collect(ws, stop_on_end: bool = False) -> list[dict]:
    """Receive relay frames until the final text token (and the end frame, if requested)."""
    frames = []
    while True:
        f = ws.receive_json()
        frames.append(f)
        if f["type"] == "end":
            return frames
        if f["type"] == "text" and f["last"] and not stop_on_end:
            return frames


def text_of(frames: list[dict]) -> str:
    return "".join(f["token"] for f in frames if f["type"] == "text")


def setup_frame(sid: str = "SIM-test-0001", **kw) -> dict:
    return {"type": "setup", "sessionId": "VX" + sid, "callSid": sid, "from": kw.get("from_", "browser-sim"),
            "to": "pawline", "direction": "inbound", "customParameters": {}}


def enter_pin(ws, pin: str) -> list[dict]:
    for d in pin:
        ws.send_json({"type": "dtmf", "digit": d})
    return collect(ws)


DEMO_STEP_2 = "Biscuit just ate half a bar of 70% dark chocolate about 15 minutes ago."
DEMO_STEP_3 = "Wait — he actually ate TWO bars, not half a bar, and he's shaking!"


# =============================================================== toxicology maths

def test_weight_conversions_match_demo_records():
    assert tx.lb_to_kg(22) == BISCUIT_KG
    assert tx.lb_to_kg(9.5) == MOCHI_KG
    assert tx.kg_to_lb(9.98) == 22.0


def test_all_eight_toxins_modelled_for_dogs_and_cats():
    assert set(tx.TOXINS) == {
        "dark_chocolate", "milk_chocolate", "baking_chocolate", "xylitol", "ibuprofen",
        "grapes_raisins", "lilies", "acetaminophen",
    }
    for tox in tx.TOXINS.values():
        assert set(tox.bands) == {"dog", "cat"}
        for bands in tox.bands.values():
            starts = [b.start for b in bands]
            assert starts[0] == 0 and starts == sorted(starts)


def test_theobromine_content_per_ounce():
    assert tx.TOXINS["dark_chocolate"].mg_per_unit["oz"] == 228
    assert tx.TOXINS["milk_chocolate"].mg_per_unit["oz"] == 58
    assert tx.TOXINS["baking_chocolate"].mg_per_unit["oz"] == 390
    assert tx.TOXINS["xylitol"].mg_per_unit["piece"] == 300
    assert tx.TOXINS["ibuprofen"].mg_per_unit["tablet"] == 200


def test_demo_rev1_half_bar_dark_chocolate_is_monitor():
    r = tx.assess("dark_chocolate", "dog", BISCUIT_KG, 0.5, "bar", 15)
    assert r["totalMg"] == 171.0
    assert r["doseMgKg"] == 17.1
    assert r["tier"] == "SAFE_MONITOR"
    assert r["nextThresholdMgKg"] == 20


def test_demo_rev2_two_bars_dark_chocolate_is_critical():
    r = tx.assess("dark_chocolate", "dog", BISCUIT_KG, 2, "bar", 15, ["tremors"])
    assert r["totalMg"] == 684.0
    assert r["doseMgKg"] == 68.5
    assert r["band"] == "SEIZURE / CRITICAL"
    assert r["tier"] == "CRITICAL_ER"


@pytest.mark.parametrize(
    "dose,tier,band",
    [(19.9, "SAFE_MONITOR", "SAFE"), (20.0, "VET_CALLBACK", "MILD GI"), (40.0, "URGENT_ER", "CARDIAC"),
     (60.0, "CRITICAL_ER", "SEIZURE / CRITICAL")],
)
def test_dark_chocolate_threshold_boundaries(dose, tier, band):
    weight = 228 / dose  # 1 oz of 70% dark chocolate lands exactly on the dose
    r = tx.assess("dark_chocolate", "dog", weight, 1, "oz")
    assert r["tier"] == tier and r["band"] == band


def test_milk_vs_baking_chocolate_same_weight_different_tiers():
    milk = tx.assess("milk_chocolate", "dog", BISCUIT_KG, 1, "oz")
    baking = tx.assess("baking_chocolate", "dog", BISCUIT_KG, 2, "square")
    assert milk["doseMgKg"] == 5.8 and milk["tier"] == "SAFE_MONITOR"
    assert baking["doseMgKg"] == 78.2 and baking["tier"] == "CRITICAL_ER"


@pytest.mark.parametrize("pieces,tier", [(1, "VET_CALLBACK"), (3, "URGENT_ER"), (20, "CRITICAL_ER")])
def test_xylitol_hypoglycemia_and_hepatic_thresholds(pieces, tier):
    r = tx.assess("xylitol", "dog", BISCUIT_KG, pieces, "piece")
    assert r["doseMgKg"] == round(pieces * 300 / BISCUIT_KG, 1)
    assert r["tier"] == tier


@pytest.mark.parametrize(
    "tabs,band,tier",
    [(1, "SUB-THRESHOLD", "VET_CALLBACK"), (3, "GI ULCER", "URGENT_ER"), (5, "RENAL", "URGENT_ER"),
     (9, "CNS / CRITICAL", "CRITICAL_ER")],
)
def test_ibuprofen_dog_bands(tabs, band, tier):
    r = tx.assess("ibuprofen", "dog", BISCUIT_KG, tabs, "tablet")
    assert (r["band"], r["tier"]) == (band, tier)


def test_ibuprofen_cats_are_twice_as_sensitive():
    dose_weight = 200 / 30  # 30 mg/kg
    dog = tx.assess("ibuprofen", "dog", dose_weight, 1, "tablet")
    cat = tx.assess("ibuprofen", "cat", dose_weight, 1, "tablet")
    assert dog["tier"] == "VET_CALLBACK"
    assert cat["tier"] == "URGENT_ER" and cat["band"] == "GI ULCER"


def test_grapes_any_ingestion_is_urgent_er_in_dogs():
    one = tx.assess("grapes_raisins", "dog", 30, 1, "grape")
    assert one["anyExposure"] is True and one["tier"] == "URGENT_ER"
    assert one["needsDialysis"] is True
    assert tx.assess("grapes_raisins", "cat", MOCHI_KG, 1, "grape")["tier"] == "VET_CALLBACK"


def test_lilies_emergency_in_cats_but_mild_gi_in_dogs():
    cat = tx.assess("lilies", "cat", MOCHI_KG, 1, "pollen")
    dog = tx.assess("lilies", "dog", BISCUIT_KG, 3, "flower")
    assert cat["tier"] == "CRITICAL_ER" and "KIDNEY" in cat["band"]
    assert dog["tier"] == "SAFE_MONITOR" and dog["band"] == "MILD GI ONLY"


def test_acetaminophen_cats_critical_from_10_mg_per_kg():
    low = tx.assess("acetaminophen", "cat", MOCHI_KG, 30, "mg")
    high = tx.assess("acetaminophen", "cat", MOCHI_KG, 0.25, "tablet")
    assert low["doseMgKg"] == 7.0 and low["tier"] == "URGENT_ER"
    assert high["doseMgKg"] == 18.9 and high["tier"] == "CRITICAL_ER"


def test_acetaminophen_dogs_critical_from_75_mg_per_kg():
    assert tx.assess("acetaminophen", "dog", BISCUIT_KG, 1, "tablet")["tier"] == "VET_CALLBACK"
    r = tx.assess("acetaminophen", "dog", BISCUIT_KG, 3, "tablet")
    assert r["doseMgKg"] == 97.7 and r["tier"] == "CRITICAL_ER"
    assert tx.assess("acetaminophen", "dog", BISCUIT_KG, 2, "extra_strength")["totalMg"] == 1000


def test_symptoms_raise_tier_floor_even_at_safe_dose():
    r = tx.assess("milk_chocolate", "dog", 30, 0.5, "oz", 10, ["tremors"])
    assert r["doseTier"] == "SAFE_MONITOR"
    assert r["tier"] == "CRITICAL_ER" and r["escalatedBySymptoms"] is True
    assert tx.assess("milk_chocolate", "dog", 30, 0.5, "oz", 10, ["vomiting"])["tier"] == "VET_CALLBACK"


def test_never_advises_home_emesis_and_cites_contraindications():
    late = tx.assess("dark_chocolate", "dog", BISCUIT_KG, 2, "bar", 150)
    assert late["emesis"]["homeInduction"] is False
    assert any("120 minutes" in c for c in late["emesis"]["contraindications"])
    assert late["emesis"]["vetMayConsider"] is False
    seizing = tx.assess("xylitol", "dog", BISCUIT_KG, 3, "piece", 10, ["seizure"])
    assert any("aspiration" in c for c in seizing["emesis"]["contraindications"])
    caustic = tx.emesis_guidance("dog", 5, [], caustic=True)
    assert any("Caustic" in c for c in caustic["contraindications"])
    cat = tx.assess("lilies", "cat", MOCHI_KG, 1, "leaf", 5)
    assert any("Hydrogen peroxide" in c for c in cat["emesis"]["contraindications"])
    assert any("Do not induce vomiting" in d for d in late["doNot"])


def test_emesis_window_clock_counts_down():
    r = tx.assess("dark_chocolate", "dog", BISCUIT_KG, 0.5, "bar", 15)
    assert r["emesis"]["windowRemainingMin"] == 105
    assert r["emesis"]["vetMayConsider"] is True


@pytest.mark.parametrize(
    "args",
    [("arsenic", "dog", 10, 1), ("dark_chocolate", "parrot", 10, 1), ("dark_chocolate", "dog", 0, 1),
     ("dark_chocolate", "dog", 10, -1)],
)
def test_invalid_inputs_are_rejected(args):
    with pytest.raises(ValueError):
        tx.assess(*args)


# =============================================================== parsing & language

def test_barge_in_correction_parses_two_bars_not_half():
    p = parse_utterance(DEMO_STEP_3)
    assert (p.amount, p.unit) == (2, "bar")
    assert "tremors" in p.symptoms and p.correction


def test_unverified_caller_species_weight_and_amount():
    p = parse_utterance("My 22 lb golden retriever just ate half a bar of 70% dark chocolate!")
    assert p.species == "dog" and p.weight_kg == BISCUIT_KG
    assert p.toxin == "dark_chocolate" and (p.amount, p.unit) == (0.5, "bar")
    assert p.minutes_ago == 5


def test_symptom_negation_and_spoken_pin():
    assert parse_utterance("he's not shaking at all").symptoms == set()
    assert parse_utterance("my PIN is 3 1 0 4").pin == "3104"
    assert parse_utterance("my cat chewed a lily leaf an hour ago").minutes_ago == 60


def test_spanish_detection_and_explicit_switch():
    assert detect_language_switch("Español, por favor", "en-US") == "es-US"
    assert detect_language_switch("Mi perro comió dos barras de chocolate hace 20 minutos", "en-US") == "es-US"
    assert detect_language_switch("My dog ate chocolate", "en-US") is None
    assert detect_language_switch("English please", "es-US") == "en-US"
    assert amount_phrase(0.5, "bar", es=True) == "media barra"
    assert amount_phrase(2, "bar") == "two bars"


# =============================================================== barge-in rollback

def test_spoken_prefix_alignment_ignores_tts_punctuation_and_case():
    full = "Okay. Half a bar is about 171 milligrams, which works out to 17.1 milligrams per kilogram."
    spoken, tail = rollback(full, "okay half a bar is about 171 milligrams")
    assert spoken == "Okay. Half a bar is about 171 milligrams,"
    assert tail.startswith("which works out")
    assert spoken_prefix_index(full, "") == 0
    assert rollback(full, full) == (full, "")


def test_session_interrupt_rewrites_llm_history():
    s = CallSession(session_id="SIM-x")
    s.add_agent("First sentence. Second sentence that was never heard.")
    res = s.apply_interrupt("First sentence.", 1200)
    assert res["rolledBack"] == "Second sentence that was never heard."
    assert s.transcript[-1]["interruptedAtMs"] == 1200
    assert s.history[-1]["content"] == "First sentence. [caller interrupted]"
    assert s.apply_interrupt("again", 10) is None  # only the live utterance can be rolled back


# =============================================================== HMAC-SHA1 signatures

def test_signature_matches_twilio_sdk_validator():
    url = "https://pawline.example.com/twiml/voice"
    params = {"CallSid": "CA123", "From": "+12065550100", "To": "+12065550199"}
    ours = compute_twilio_signature(AUTH, url, params)
    assert RequestValidator(AUTH).validate(url, params, ours)
    assert validate_twilio_signature(AUTH, url, params, ours)


def test_signature_rejects_tampering_and_missing_values():
    url = "https://pawline.example.com/twiml/voice"
    sig = compute_twilio_signature(AUTH, url, {"From": "+1"})
    assert not validate_twilio_signature(AUTH, url, {"From": "+2"}, sig)
    assert not validate_twilio_signature(AUTH, url, {"From": "+1"}, None)
    assert not validate_twilio_signature(None, url, {"From": "+1"}, sig)
    port_sig = compute_twilio_signature(AUTH, "https://pawline.example.com:443/twiml/voice", {})
    assert validate_twilio_signature(AUTH, url, {}, port_sig)


def test_twiml_endpoints_enforce_signature(tmp_path, clock):
    settings = make_settings(tmp_path, validate_signature=True, twilio_auth_token=AUTH,
                             public_base_url="https://pawline.example.com")
    with TestClient(create_app(settings, clock=clock)) as c:
        params = {"CallSid": "CA1", "From": "+12065550100"}
        assert c.post("/twiml/voice", data=params).status_code == 403
        bad = c.post("/twiml/voice", data=params, headers={"X-Twilio-Signature": "nope"})
        assert bad.status_code == 403
        sig = compute_twilio_signature(AUTH, "https://pawline.example.com/twiml/voice", params)
        ok = c.post("/twiml/voice", data=params, headers={"X-Twilio-Signature": sig})
        assert ok.status_code == 200 and "wss://pawline.example.com/ws/relay" in ok.text


def test_relay_websocket_requires_signature_for_real_calls(tmp_path, clock):
    settings = make_settings(tmp_path, validate_signature=True, twilio_auth_token=AUTH,
                             public_base_url="https://pawline.example.com")
    with TestClient(create_app(settings, clock=clock)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/relay") as ws:
                ws.receive_json()
        sig = compute_twilio_signature(AUTH, "wss://pawline.example.com/ws/relay", {})
        with c.websocket_connect("/ws/relay", headers={"X-Twilio-Signature": sig}) as ws:
            ws.send_json(setup_frame("CA-signed"))
            assert "Pawline" in text_of(collect(ws))


def test_simulator_can_be_disabled(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, allow_simulator=False), clock=clock)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/relay?sim=1") as ws:
                ws.receive_json()


# =============================================================== TwiML

def test_voice_twiml_conversation_relay_attributes(client):
    r = client.post("/twiml/voice", data={"CallSid": "CA1", "From": "+12065550100"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    x = r.text
    assert 'reportInputDuringAgentSpeech="any"' in x
    assert 'interruptible="true"' in x
    assert 'dtmfDetection="true"' in x
    assert re.search(r'<Connect action="http://testserver/twiml/handoff">', x)
    assert 'url="ws://testserver/ws/relay"' in x
    assert '<Language code="en-US"' in x and 'voice="en-US-Neural2-F"' in x
    assert '<Language code="es-US"' in x and 'voice="es-US-Neural2-A"' in x
    assert 'name="caller" value="+12065550100"' in x


def test_handoff_twiml_dials_vet_with_private_whisper(tmp_path, clock):
    settings = make_settings(tmp_path, er_vet_number="+12065550111", twilio_from_number="+12065550000")
    with TestClient(create_app(settings, clock=clock)) as c:
        data = json.dumps({"reason": "er_vet_handoff", "caseId": "PAW-4091", "revision": 2, "language": "en-US"})
        x = c.post("/twiml/handoff", data={"CallSid": "CA1", "HandoffData": data}).text
        assert '<Dial timeout="25" answerOnBridge="true" callerId="+12065550000">' in x
        assert '<Number url="http://testserver/twiml/whisper?case=PAW-4091&amp;rev=2" method="POST">+12065550111</Number>' in x
        assert x.index("<Say") < x.index("<Dial")


def test_handoff_twiml_without_vet_line_or_payload(client):
    data = json.dumps({"reason": "er_vet_handoff", "caseId": "PAW-1", "revision": 1, "language": "es-US"})
    x = client.post("/twiml/handoff", data={"HandoffData": data}).text
    assert "<Dial" not in x and "<Hangup/>" in x and "es-US-Neural2-A" in x and "No cuelgue" in x
    assert client.post("/twiml/handoff", data={"CallSid": "CA1"}).text.endswith("<Response><Hangup/></Response>")
    assert "<Hangup/>" in client.post("/twiml/handoff", data={"HandoffData": "{not json"}).text


# =============================================================== PIN + tools

def test_pin_lookup_loads_biscuit_and_mochi(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    res = r.call("lookup_pet_record", {"pin": "3104"})
    assert res["pet"]["name"] == "Biscuit" and res["pet"]["weightKg"] == BISCUIT_KG
    assert res["pet"]["allergies"] == "Sulfa drugs" and res["pet"]["age"] == "11 months"
    r2, _ = runner_for(tmp_path, clock)
    r2.session.session_id = "SIM-other"
    mochi = r2.call("lookup_pet_record", {"pin": "6280"})["pet"]
    assert (mochi["species"], mochi["weightKg"], mochi["owner"], mochi["chronic"]) == ("cat", MOCHI_KG, "Carlos Mendez", "Mild asthma")


def test_pin_five_failures_lock_for_sixty_seconds(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    remaining = [r.call("lookup_pet_record", {"pin": "0000"})["attemptsRemaining"] for _ in range(5)]
    assert remaining == [4, 3, 2, 1, 0]
    locked = r.call("lookup_pet_record", {"pin": "3104"})
    assert locked["locked"] is True and locked["found"] is False and 0 < locked["retryInSeconds"] <= 60
    clock.advance(59)
    assert r.call("lookup_pet_record", {"pin": "3104"})["locked"] is True
    clock.advance(2)
    assert r.call("lookup_pet_record", {"pin": "3104"})["found"] is True
    assert s.pin_failures == 0


def test_pin_lockout_persists_per_caller_across_calls(tmp_path, clock):
    db = Database(str(tmp_path / "shared.db"))
    settings = make_settings(tmp_path)
    for i in range(5):
        s = CallSession(session_id=f"CA{i}", mode="twilio", caller="+12065550100")
        ToolRunner(s, db, settings, clock=clock).call("lookup_pet_record", {"pin": "9999"})
    fresh = CallSession(session_id="CA-new", mode="twilio", caller="+12065550100")
    assert ToolRunner(fresh, db, settings, clock=clock).call("lookup_pet_record", {"pin": "3104"})["locked"]


def test_tool_calls_are_audited_in_sqlite_wal(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    r.call("lookup_pet_record", {"pin": "3104"})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 0.5, "unit": "bar"})
    r.call("calculate_toxin_risk", {"toxin": "arsenic", "amount": 1})
    rows = r.db.tool_calls("SIM-unit")
    assert [row["name"] for row in rows] == ["lookup_pet_record", "calculate_toxin_risk", "calculate_toxin_risk"]
    assert rows[2]["ok"] == 0 and all(row["latency_ms"] >= 0 for row in rows)
    assert r.db.journal_mode() == "wal"
    assert s.tools[1]["result"]["doseMgKg"] == 17.1


def test_case_revision_diff_and_bay_priority(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    r.call("lookup_pet_record", {"pin": "3104"})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 0.5, "unit": "bar"})
    r.call("find_nearest_er_clinics", {})
    rev1 = r.call("create_or_update_triage_case", {})
    assert rev1["case"]["caseId"] == "PAW-4091" and rev1["case"]["revision"] == 1
    assert rev1["case"]["erBayPriority"] == "P4" and rev1["case"]["erClinicName"] == "Cascade 24h Vet ER"
    assert r.call("create_or_update_triage_case", {})["action"] == "unchanged"
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 2, "unit": "bar", "symptoms": ["tremors"]})
    rev2 = r.call("create_or_update_triage_case", {"reason": "barge-in"})
    diff = {d["field"]: (d["before"], d["after"]) for d in rev2["diff"]}
    assert diff["doseMgKg"] == (17.1, 68.5)
    assert diff["tier"] == ("SAFE_MONITOR", "CRITICAL_ER")
    assert diff["erBayPriority"] == ("P4", "P1")
    assert [rv["revision"] for rv in r.db.case_revisions("PAW-4091")] == [1, 2]


def test_er_clinics_and_dialysis_routing(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    res = r.call("find_nearest_er_clinics", {})
    names = [(c["name"], c["distance_mi"], c["wait_min"]) for c in res["clinics"]]
    assert names == [("Cascade 24h Vet ER", 3.1, 8), ("Harborview Animal Urgent Care", 5.4, 15),
                     ("Metro Veterinary Specialists", 8.2, 22)]
    assert res["recommendedId"] == "cascade"
    assert r.call("find_nearest_er_clinics", {"needs_dialysis": True})["recommendedId"] == "metro"


def test_sms_sends_via_twilio_when_configured(tmp_path, clock):
    sent = []
    r, s = runner_for(tmp_path, clock, twilio_account_sid="AC1", twilio_auth_token="x", twilio_from_number="+12065550000")
    r.sms_sender = lambda to, body: sent.append((to, body)) or "SM123"
    s.mode, s.caller = "twilio", "+12065550100"
    r.call("lookup_pet_record", {"pin": "3104"})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 0.5, "unit": "bar"})
    r.call("create_or_update_triage_case", {})
    card = r.call("send_sms_care_card", {})
    assert card["status"] == "sent" and card["sid"] == "SM123" and card["to"] == "•••• 0100"
    assert "17.1 mg/kg" in sent[0][1] and "PAW-4091 Rev 1" in sent[0][1]
    assert "Do NOT induce vomiting" in sent[0][1]


def test_whisper_briefing_contents():
    case = {"caseId": "PAW-4091", "revision": 2, "tier": "CRITICAL_ER", "petName": "Biscuit", "breed": "Golden Retriever",
            "species": "dog", "weightKg": 9.98, "toxinName": "70% dark chocolate", "amount": "2 bars", "totalMg": 684.0,
            "compound": "theobromine", "doseMgKg": 68.5, "minutesSinceIngestion": 15, "symptoms": "tremors",
            "allergies": "Sulfa drugs", "erBayCode": "CAS-R1", "erClinicName": "Cascade 24h Vet ER"}
    w = build_whisper(case, "es-US")
    assert "68.5 milligrams per kilogram" in w and "revision 2" in w and "Allergy: Sulfa drugs" in w
    assert "Owner is speaking Spanish" in w
    assert "Unverified caller" in build_whisper(None)


# =============================================================== end-to-end relay

def run_demo(client) -> dict:
    out: dict = {}
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame())
        out["greeting"] = text_of(collect(ws))
        out["pin"] = text_of(enter_pin(ws, "3104"))
        ws.send_json({"type": "prompt", "voicePrompt": DEMO_STEP_2, "lang": "en-US", "last": True})
        out["rev1"] = text_of(collect(ws))
        heard = out["rev1"][:140]
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 9300})
        ws.send_json({"type": "prompt", "voicePrompt": DEMO_STEP_3, "lang": "en-US", "last": True})
        frames = collect(ws, stop_on_end=True)
        out["rev2"] = text_of(frames)
        out["end"] = frames[-1]
    out["snapshot"] = client.get("/api/sessions/SIM-test-0001").json()
    return out


def test_full_call_flow_pin_rev1_barge_in_rev2_handoff(client):
    d = run_demo(client)
    assert "4-digit clinic PIN" in d["greeting"] and "Para español" in d["greeting"]
    assert "Biscuit" in d["pin"] and "22-pound golden retriever" in d["pin"] and "sulfa" in d["pin"]
    assert "17.1 milligrams per kilogram" in d["rev1"] and "PAW 4091" in d["rev1"]
    assert "vomit" in d["rev1"]
    assert "68.5 milligrams per kilogram" in d["rev2"] and "revision 2" in d["rev2"]
    assert "connecting you to the on-call emergency vet" in d["rev2"]
    end = d["end"]
    assert end["type"] == "end"
    payload = json.loads(end["handoffData"])
    assert payload == {**payload, "reason": "er_vet_handoff", "caseId": "PAW-4091", "revision": 2,
                       "tier": "CRITICAL_ER", "doseMgKg": 68.5}
    snap = d["snapshot"]
    assert snap["status"] == "handoff"
    assert [t["name"] for t in snap["tools"]] == [
        "lookup_pet_record",
        "calculate_toxin_risk", "find_nearest_er_clinics", "create_or_update_triage_case", "send_sms_care_card",
        "calculate_toxin_risk", "find_nearest_er_clinics", "create_or_update_triage_case", "send_sms_care_card",
        "escalate_er_vet_handoff",
    ]
    assert len(snap["sms"]) == 2 and "Rev 2" in snap["sms"][1]["body"] and "68.5 mg/kg" in snap["sms"][1]["body"]
    assert snap["case"]["revision"] == 2 and snap["case"]["erBayCode"] == "CAS-R1"
    assert snap["handoff"]["handoffData"]["caseId"] == "PAW-4091"
    assert "Allergy: Sulfa drugs" in snap["handoff"]["whisper"]
    assert snap["assessmentHistory"][0]["doseMgKg"] == 17.1


def test_barge_in_rolls_back_unread_tts_in_transcript(client):
    snap = run_demo(client)["snapshot"]
    rev1 = next(t for t in snap["transcript"] if t["role"] == "agent" and "17.1" in t["text"])
    assert rev1["spoken"] and rev1["rolledBack"]
    assert rev1["text"].startswith(rev1["spoken"])
    assert rev1["text"].endswith(rev1["rolledBack"])
    assert rev1["interruptedAtMs"] == 9300
    diff_fields = [d["field"] for d in snap["revisions"][1]["diff"]]
    assert diff_fields[:3] == ["doseMgKg", "tier", "erBayPriority"]
    assert "barge-in" in snap["revisions"][1]["reason"]


def test_whisper_endpoint_reads_case_from_db(client):
    run_demo(client)
    x = client.post("/twiml/whisper?case=PAW-4091&rev=2").text
    assert "<Say" in x and "68.5 milligrams per kilogram" in x and "Biscuit" in x
    assert "Unverified" in client.post("/twiml/whisper?case=DROP TABLE").text


def test_live_spanish_switch_mid_call(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-es"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": "Español, por favor", "last": True})
        frames = collect(ws)
        assert frames[0] == {"type": "language", "ttsLanguage": "es-US", "transcriptionLanguage": "es-US"}
        assert "seguimos en español" in text_of(frames)
        assert all(f["lang"] == "es-US" for f in frames if f["type"] == "text")
        enter_pin(ws, "6280")
        ws.send_json({"type": "prompt", "voicePrompt": "Mochi mordió una hoja de lirio hace 10 minutos", "last": True})
        frames = collect(ws, stop_on_end=True)
        assert "veterinario de urgencias" in text_of(frames)
        assert frames[-1]["type"] == "end"
    snap = client.get("/api/sessions/SIM-es").json()
    assert snap["language"] == "es-US" and snap["case"]["tier"] == "CRITICAL_ER"
    assert "Vaya a:" in snap["sms"][-1]["body"]


def test_unverified_caller_grapes_routes_to_dialysis_center(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-grapes"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": "My 40 pound lab ate a handful of raisins", "last": True})
        reply = text_of(collect(ws))
    assert "no safe amount" in reply and "Metro Veterinary Specialists" in reply
    snap = client.get("/api/sessions/SIM-grapes").json()
    assert snap["case"]["tier"] == "URGENT_ER" and snap["handoff"] is None
    assert snap["pet"] is None and snap["case"]["weightKg"] == 18.14


def test_slot_filling_asks_for_missing_information(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-slots"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": "Help, my pet got into something", "last": True})
        assert "dog or a cat" in text_of(collect(ws))
        ws.send_json({"type": "prompt", "voicePrompt": "a cat, about 10 pounds", "last": True})
        assert "What did your pet eat" in text_of(collect(ws))
        ws.send_json({"type": "prompt", "voicePrompt": "she ate some ibuprofen", "last": True})
        assert "how much" in text_of(collect(ws)).lower()
        ws.send_json({"type": "prompt", "voicePrompt": "one tablet", "last": True})
        reply = text_of(collect(ws))
    assert "44.1 milligrams per kilogram" in reply and "stomach-ulcer" in reply


def test_dtmf_wrong_pin_then_lockout_over_websocket(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-lock"))
        collect(ws)
        assert "4 tries left" in text_of(enter_pin(ws, "1111"))
        for _ in range(4):
            last = text_of(enter_pin(ws, "1111"))
        assert "locked for 60 seconds" in last
        snap = client.get("/api/sessions/SIM-lock").json()
        assert snap["pin"]["remaining"] == 0 and snap["pin"]["lockedFor"] == 60


def test_partial_prompts_ignored_and_bad_frames_tolerated(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_text("not json")
        ws.send_json({"type": "prompt", "voicePrompt": "ignored before setup", "last": True})
        ws.send_json(setup_frame("SIM-partial"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": "my dog", "last": False})
        ws.send_json({"type": "error", "description": "test error"})
    snap = client.get("/api/sessions/SIM-partial").json()
    assert [t["role"] for t in snap["transcript"]] == ["agent", "system"]
    assert snap["status"] == "ended"


# =============================================================== console + REST

def test_console_websocket_streams_snapshots(client):
    with client.websocket_connect("/ws/console/SIM-test-0001") as console:
        assert console.receive_json() == {"type": "waiting", "sessionId": "SIM-test-0001"}
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(setup_frame())
            collect(ws)
            snap = console.receive_json()
            assert snap["type"] == "snapshot" and snap["session"]["transcript"][0]["role"] == "agent"
            assert any(f["dir"] == "out" and f["data"]["type"] == "text" for f in snap["session"]["frames"])


def test_live_operator_feed_requires_console_key(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, console_api_key="s3cret"), clock=clock)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/console/live") as ws:
                ws.receive_json()
        with c.websocket_connect("/ws/console/live", subprotocols=["pawline.console", "auth.s3cret"]) as ws:
            assert ws.receive_json()["type"] == "waiting"
        with c.websocket_connect("/ws/console/live", headers={"X-Console-Api-Key": "s3cret"}) as ws:
            assert ws.receive_json()["type"] == "waiting"
        # Simulator sessions are random capabilities and stay reachable without the operator key.
        with c.websocket_connect("/ws/console/SIM-abc") as ws:
            assert ws.receive_json()["type"] == "waiting"
        assert c.get("/api/sessions/CA123").status_code == 401
        assert c.get("/api/sessions/CA123", headers={"X-Console-Api-Key": "s3cret"}).status_code == 404


def test_webrtc_token_same_origin_and_rate_limit(client):
    assert client.get("/api/twilio/token").status_code == 403
    assert client.get("/api/twilio/token", headers={"Origin": "https://evil.example"}).status_code == 403
    same = {"Origin": "http://testserver"}
    codes = [client.get("/api/twilio/token", headers=same).status_code for _ in range(11)]
    assert codes[:10] == [503] * 10
    assert codes[10] == 429


def test_webrtc_token_issued_when_configured(tmp_path, clock):
    settings = make_settings(tmp_path, twilio_account_sid="AC" + "0" * 32, twilio_api_key="SK" + "1" * 32,
                             twilio_api_secret="s" * 40, twilio_twiml_app_sid="AP" + "2" * 32)
    with TestClient(create_app(settings, clock=clock)) as c:
        r = c.get("/api/twilio/token", headers={"Referer": "http://testserver/console"})
        assert r.status_code == 200
        body = r.json()
        assert body["token"].count(".") == 2 and body["identity"].startswith("pawline-web-")
        clock.advance(3600)
        assert c.app.state.limiter.allow("testclient")[0]


def test_rate_limiter_window_and_origin_helper(clock):
    lim = SlidingWindowLimiter(2, 60, clock)
    assert lim.allow("ip")[0] and lim.allow("ip")[0]
    allowed, retry = lim.allow("ip")
    assert not allowed and retry > 0
    clock.advance(61)
    assert lim.allow("ip")[0]
    assert same_origin("https://a.example/x", "a.example", [])
    assert same_origin("https://b.example", "a.example", ["https://b.example"])
    assert not same_origin(None, "a.example", [])


def test_health_clinics_reset_and_outbound(client, tmp_path):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["db"] == "wal" and h["llm"] == "mock"
    assert h["voices"] == {"en-US": "en-US-Neural2-F", "es-US": "es-US-Neural2-A"}
    assert len(client.get("/api/clinics").json()["clinics"]) == 3
    assert client.get("/api/sessions/SIM-missing").status_code == 404
    run_demo(client)
    assert client.post("/api/sessions/SIM-test-0001/reset").json() == {"ok": True, "removed": True}
    assert client.get("/api/sessions/SIM-test-0001").status_code == 404
    assert client.post("/api/call/outbound", json={"to": "555"}).status_code == 422
    assert client.post("/api/call/outbound", json={"to": "+12065550100"}).status_code == 503
    assert client.get("/api/health").headers["x-content-type-options"] == "nosniff"


def test_outbound_requires_console_key_when_configured(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, console_api_key="k"), clock=clock)) as c:
        assert c.post("/api/call/outbound", json={"to": "+12065550100"}).status_code == 401


# =============================================================== LLM providers

def test_make_engine_falls_back_to_mock_without_keys(tmp_path):
    assert isinstance(make_engine(make_settings(tmp_path, llm_provider="anthropic")), MockTriageEngine)
    assert make_engine(make_settings(tmp_path, llm_provider="openai")).name == "mock"
    assert make_engine(make_settings(tmp_path, llm_provider="anthropic", anthropic_api_key="k")).name == "anthropic"


def test_anthropic_engine_degrades_to_deterministic_on_api_error(tmp_path, clock):
    transport = httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "boom"}))
    eng = AnthropicEngine(make_settings(tmp_path, anthropic_api_key="k"), clock, httpx.Client(transport=transport))
    r, s = runner_for(tmp_path, clock)
    s.history.append({"role": "user", "content": "x"})
    turn = eng.handle_prompt(s, "My 22 lb golden retriever just ate half a bar of 70% dark chocolate!", r)
    assert "17.1 milligrams per kilogram" in turn.text


def test_openai_engine_executes_tool_calls(tmp_path, clock):
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        body = json.loads(req.content)
        assert body["model"] == "gpt-4.1-mini" and body["tools"][0]["type"] == "function"
        if calls["n"] == 1:
            args = json.dumps({"toxin": "xylitol", "amount": 3, "unit": "piece", "species": "dog", "weight_kg": 9.98})
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "calculate_toxin_risk", "arguments": args}}]}
        else:
            tool_msg = body["messages"][-1]
            assert tool_msg["role"] == "tool" and '"doseMgKg": 90.2' in tool_msg["content"]
            msg = {"role": "assistant", "content": "That's 90.2 milligrams per kilogram. Go to the ER now."}
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    eng = OpenAIEngine(make_settings(tmp_path, openai_api_key="k"), clock, httpx.Client(transport=httpx.MockTransport(handler)))
    r, s = runner_for(tmp_path, clock)
    s.add_caller("he ate 3 pieces of sugar free gum")
    turn = eng.handle_prompt(s, "he ate 3 pieces of sugar free gum", r)
    assert "90.2" in turn.text and s.tools[0]["name"] == "calculate_toxin_risk"
    assert s.assessment["tier"] == "URGENT_ER"
