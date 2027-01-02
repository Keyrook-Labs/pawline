"""Pawline backend test-suite: toxicology maths, TwiML, security, PIN lockout, barge-in, handoff, E2E."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from server import reference
from server import toxicology as tx
from server.config import Settings
from server.db import Database
from server.llm import (
    AnthropicEngine, MockTriageEngine, OpenAIEngine, amount_phrase, detect_language_switch, make_engine,
    parse_utterance,
)
from server.main import SessionRegistry, create_app
from server.security import (
    SlidingWindowLimiter, compute_twilio_signature, same_origin, validate_twilio_signature,
)
from server.session import CallSession, rollback, spoken_prefix_index
from server.telemetry import TurnTiming, percentiles
from server.tools import ToolRunner, build_whisper

AUTH = "test_auth_token_0123456789abcdef"
BISCUIT_KG = 18.0  # PIN 2409 record (39.7 lb)
BISCUIT_PIN = "2409"
STATED_22LB_KG = 9.98  # unverified caller: "my 22 lb golden retriever"
MOCHI_KG = 4.2  # PIN 6280 record (9.3 lb)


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
    base = dict(db_path=str(tmp_path / "pawline-test.db"), end_playback_grace_seconds=0.05, static_dir=str(tmp_path / "no-static"))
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


DEMO_TS = Path(__file__).resolve().parent.parent / "web" / "src" / "lib" / "demo.ts"


def demo_constant(name: str) -> str:
    """Read a string literal from web/src/lib/demo.ts so the backend replays exactly what the UI sends."""
    m = re.search(rf'export const {name} = "([^"]*)";', DEMO_TS.read_text(encoding="utf-8"))
    assert m, f"{name} missing from demo.ts"
    return m.group(1)


DEMO_PIN = demo_constant("DEMO_PIN")
DEMO_STEP_2 = demo_constant("DEMO_REPORT")
DEMO_STEP_3 = demo_constant("DEMO_CUT_IN")


# =============================================================== toxicology maths

def test_weight_conversions_match_demo_records():
    assert tx.lb_to_kg(22) == STATED_22LB_KG
    assert tx.lb_to_kg(9.5) == 4.31
    assert tx.kg_to_lb(MOCHI_KG) == 9.3
    assert tx.kg_to_lb(9.98) == 22.0
    assert tx.kg_to_lb(BISCUIT_KG) == 39.7


def test_all_twelve_toxins_modelled_for_dogs_and_cats():
    assert set(tx.TOXINS) == {
        "dark_chocolate", "milk_chocolate", "baking_chocolate", "xylitol", "ibuprofen",
        "grapes_raisins", "lilies", "peace_lily", "calla_lily", "peruvian_lily",
        "lily_of_the_valley", "acetaminophen",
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
    assert tx.TOXINS["xylitol"].mg_per_unit["piece"] == 1000
    assert tx.TOXINS["ibuprofen"].mg_per_unit["tablet"] == 200


def test_unverified_22lb_half_bar_dark_chocolate_is_monitor():
    r = tx.assess("dark_chocolate", "dog", STATED_22LB_KG, 0.5, "bar", 15)
    assert r["totalMg"] == 171.0
    assert r["doseMgKg"] == 17.1
    assert r["tier"] == "SAFE_MONITOR"
    assert r["nextThresholdMgKg"] == 20


def test_unverified_22lb_two_bars_dark_chocolate_is_critical():
    r = tx.assess("dark_chocolate", "dog", STATED_22LB_KG, 2, "bar", 15, ["tremors"])
    assert r["totalMg"] == 684.0
    assert r["doseMgKg"] == 68.5
    assert r["band"] == "SEIZURE / CRITICAL"
    assert r["tier"] == "CRITICAL_ER"


def test_demo_rev1_three_bars_dark_chocolate_is_urgent_cardiac():
    r = tx.assess("dark_chocolate", "dog", BISCUIT_KG, 3, "bar", 15)
    assert (r["totalMg"], r["doseMgKg"], r["band"], r["tier"]) == (1026.0, 57.0, "CARDIAC", "URGENT_ER")
    assert r["nextThresholdMgKg"] == 60


def test_demo_rev2_four_squares_baking_chocolate_is_critical():
    r = tx.assess("baking_chocolate", "dog", BISCUIT_KG, 4, "square", 15, ["tremors"])
    assert (r["totalMg"], r["doseMgKg"], r["band"], r["tier"]) == (1560.0, 86.7, "SEIZURE / CRITICAL", "CRITICAL_ER")
    assert r["escalatedBySymptoms"] is False  # the dose alone is critical; the tremors confirm it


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
    milk = tx.assess("milk_chocolate", "dog", STATED_22LB_KG, 1, "oz")
    baking = tx.assess("baking_chocolate", "dog", STATED_22LB_KG, 2, "square")
    assert milk["doseMgKg"] == 5.8 and milk["tier"] == "SAFE_MONITOR"
    assert baking["doseMgKg"] == 78.2 and baking["tier"] == "CRITICAL_ER"


@pytest.mark.parametrize(
    "pieces,band,tier",
    [(0.5, "SUB-THRESHOLD", "VET_CALLBACK"), (1, "HYPOGLYCEMIA", "CRITICAL_ER"), (5, "HEPATIC NECROSIS", "CRITICAL_ER")],
)
def test_xylitol_hypoglycemia_and_hepatic_thresholds(pieces, band, tier):
    r = tx.assess("xylitol", "dog", STATED_22LB_KG, pieces, "piece")
    assert r["doseMgKg"] == round(pieces * 1000 / STATED_22LB_KG, 1)
    assert r["band"] == band and r["tier"] == tier


@pytest.mark.parametrize(
    "tabs,band,tier",
    [(1, "SUB-THRESHOLD", "VET_CALLBACK"), (3, "GI ULCER", "URGENT_ER"), (5, "RENAL", "URGENT_ER"),
     (9, "CNS / CRITICAL", "CRITICAL_ER")],
)
def test_ibuprofen_dog_bands(tabs, band, tier):
    r = tx.assess("ibuprofen", "dog", STATED_22LB_KG, tabs, "tablet")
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
    dog = tx.assess("lilies", "dog", STATED_22LB_KG, 3, "flower")
    assert cat["tier"] == "CRITICAL_ER" and "KIDNEY" in cat["band"]
    assert dog["tier"] == "SAFE_MONITOR" and dog["band"] == "MILD GI ONLY"


def test_acetaminophen_cats_critical_from_10_mg_per_kg():
    low = tx.assess("acetaminophen", "cat", 4.31, 30, "mg")
    high = tx.assess("acetaminophen", "cat", 4.31, 0.25, "tablet")
    assert low["doseMgKg"] == 7.0 and low["tier"] == "URGENT_ER"
    assert high["doseMgKg"] == 18.9 and high["tier"] == "CRITICAL_ER"


def test_acetaminophen_dogs_critical_from_75_mg_per_kg():
    assert tx.assess("acetaminophen", "dog", STATED_22LB_KG, 1, "tablet")["tier"] == "VET_CALLBACK"
    r = tx.assess("acetaminophen", "dog", STATED_22LB_KG, 3, "tablet")
    assert r["doseMgKg"] == 97.7 and r["tier"] == "CRITICAL_ER"
    assert tx.assess("acetaminophen", "dog", STATED_22LB_KG, 2, "extra_strength")["totalMg"] == 1000


def test_symptoms_raise_tier_floor_even_at_safe_dose():
    r = tx.assess("milk_chocolate", "dog", 30, 0.5, "oz", 10, ["tremors"])
    assert r["doseTier"] == "SAFE_MONITOR"
    assert r["tier"] == "CRITICAL_ER" and r["escalatedBySymptoms"] is True
    assert tx.assess("milk_chocolate", "dog", 30, 0.5, "oz", 10, ["vomiting"])["tier"] == "VET_CALLBACK"


def test_never_advises_home_emesis_and_cites_contraindications():
    late = tx.assess("dark_chocolate", "dog", STATED_22LB_KG, 2, "bar", 150)
    assert late["emesis"]["homeInduction"] is False
    assert any("120 minutes" in c for c in late["emesis"]["contraindications"])
    assert late["emesis"]["vetMayConsider"] is False
    seizing = tx.assess("xylitol", "dog", STATED_22LB_KG, 3, "piece", 10, ["seizure"])
    assert any("aspiration" in c for c in seizing["emesis"]["contraindications"])
    caustic = tx.emesis_guidance("dog", 5, [], caustic=True)
    assert any("Caustic" in c for c in caustic["contraindications"])
    cat = tx.assess("lilies", "cat", MOCHI_KG, 1, "leaf", 5)
    assert any("Hydrogen peroxide" in c for c in cat["emesis"]["contraindications"])
    assert any("Do not induce vomiting" in d for d in late["doNot"])


def test_emesis_window_clock_counts_down():
    r = tx.assess("dark_chocolate", "dog", STATED_22LB_KG, 0.5, "bar", 15)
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
    p = parse_utterance("Wait — he actually ate TWO bars, not half a bar, and he's shaking!")
    assert (p.amount, p.unit) == (2, "bar")
    assert "tremors" in p.symptoms and p.correction


def test_demo_bilingual_cut_in_switches_substance_not_language():
    p = parse_utterance(DEMO_STEP_3)
    assert p.toxin == "baking_chocolate" and (p.amount, p.unit) == (4, "square")
    assert "tremors" in p.symptoms and p.correction
    assert detect_language_switch(DEMO_STEP_3, "en-US") is None
    report = parse_utterance(DEMO_STEP_2)
    assert (report.toxin, report.amount, report.unit, report.minutes_ago) == ("dark_chocolate", 3, "bar", 15)


def test_unverified_caller_species_weight_and_amount():
    p = parse_utterance("My 22 lb golden retriever just ate half a bar of 70% dark chocolate!")
    assert p.species == "dog" and p.weight_kg == STATED_22LB_KG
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
    assert 'partialPrompts="true"' in x and 'partialPromptOnHangup="false"' in x
    assert 'events="speaker-events"' in x
    assert 'interruptible="true"' in x
    assert 'dtmfDetection="true"' in x
    assert re.search(r'<Connect action="http://testserver/twiml/handoff">', x)
    assert 'url="ws://testserver/ws/relay"' in x
    assert '<Language code="en-US"' in x and 'voice="en-US-Neural2-F"' in x
    assert '<Language code="es-US"' in x and 'voice="es-US-Neural2-A"' in x
    assert 'name="caller" value="+12065550100"' in x


def test_voice_twiml_keeps_speaker_subscription_even_when_check_ins_disabled(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, silence_reprompt_seconds=0))) as c:
        body = c.post("/twiml/voice").text
        assert 'events="speaker-events"' in body
        assert 'partialPromptOnHangup="false"' in body


def test_handoff_twiml_dials_vet_with_private_whisper(tmp_path, clock):
    settings = make_settings(tmp_path, er_vet_number="+12065550111", twilio_from_number="+12065550000")
    with TestClient(create_app(settings, clock=clock)) as c:
        data = json.dumps({"reason": "er_vet_handoff", "caseId": "PAW-4091", "revision": 2, "language": "en-US"})
        x = c.post("/twiml/handoff", data={"CallSid": "CA1", "HandoffData": data}).text
        assert ('<Dial action="http://testserver/twilio/dial-status?case=PAW-4091&amp;rev=2" method="POST" timeout="25" '
                'answerOnBridge="true" callerId="+12065550000">') in x
        assert ('<Number url="http://testserver/twilio/vet-whisper?case=PAW-4091&amp;rev=2" method="POST">+12065550111'
                '</Number></Dial></Response>') in x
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
    res = r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    assert res["pet"]["name"] == "Biscuit" and res["pet"]["weightKg"] == BISCUIT_KG
    assert res["pet"]["allergies"] == "Sulfa drugs" and res["pet"]["age"] == "11 months"
    r2, _ = runner_for(tmp_path, clock)
    r2.session.session_id = "SIM-other"
    mochi = r2.call("lookup_pet_record", {"pin": "6280"})["pet"]
    assert (mochi["species"], mochi["weightKg"], mochi["owner"], mochi["chronic"]) == ("cat", MOCHI_KG, "Carlos Mendez", "Mild asthma")


def test_retired_v2_seed_rows_are_removed_on_startup(tmp_path):
    path = str(tmp_path / "upgrade.db")
    old = Database(path)
    old.conn.execute("INSERT INTO pets VALUES ('3104','Biscuit','dog','Golden Retriever','male',22,9.98,'11 months',"
                     "'Maya Chen',NULL,'Sulfa drugs',NULL,'Northgate Family Vet')")
    old.conn.execute("INSERT INTO clinics VALUES ('cascade','Cascade 24h Vet ER','1420 Alder Way N','+1',3.1,8,1,0,0.68,0.3,'CAS')")
    old.close()
    db = Database(path)
    assert db.pet_by_pin("3104") is None and db.pet_by_pin("2409")["weight_kg"] == 18.0
    assert [c["id"] for c in db.clinics()] == ["lakeunion", "harborview", "metro"]


def test_pin_five_failures_lock_for_sixty_seconds(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    remaining = [r.call("lookup_pet_record", {"pin": "0000"})["attemptsRemaining"] for _ in range(5)]
    assert remaining == [4, 3, 2, 1, 0]
    locked = r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    assert locked["locked"] is True and locked["found"] is False and 0 < locked["retryInSeconds"] <= 60
    clock.advance(59)
    assert r.call("lookup_pet_record", {"pin": BISCUIT_PIN})["locked"] is True
    clock.advance(2)
    assert r.call("lookup_pet_record", {"pin": BISCUIT_PIN})["found"] is True
    assert s.pin_failures == 0


def test_pin_lockout_persists_per_caller_across_calls(tmp_path, clock):
    db = Database(str(tmp_path / "shared.db"))
    settings = make_settings(tmp_path)
    for i in range(5):
        s = CallSession(session_id=f"CA{i}", mode="twilio", caller="+12065550100")
        ToolRunner(s, db, settings, clock=clock).call("lookup_pet_record", {"pin": "9999"})
    fresh = CallSession(session_id="CA-new", mode="twilio", caller="+12065550100")
    assert ToolRunner(fresh, db, settings, clock=clock).call("lookup_pet_record", {"pin": BISCUIT_PIN})["locked"]


def test_tool_calls_are_audited_in_sqlite_wal(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 0.5, "unit": "bar"})
    r.call("calculate_toxin_risk", {"toxin": "arsenic", "amount": 1})
    rows = r.db.tool_calls("SIM-unit")
    assert [row["name"] for row in rows] == ["lookup_pet_record", "calculate_toxin_risk", "calculate_toxin_risk"]
    assert rows[2]["ok"] == 0 and all(row["latency_ms"] >= 0 for row in rows)
    assert r.db.journal_mode() == "wal"
    assert s.tools[1]["result"]["doseMgKg"] == 9.5


def test_case_revision_diff_and_bay_priority(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 3, "unit": "bar"})
    r.call("find_nearest_er_clinics", {})
    rev1 = r.call("create_or_update_triage_case", {})
    assert rev1["case"]["caseId"] == "PAW-4091" and rev1["case"]["revision"] == 1
    assert rev1["case"]["erBayPriority"] == "P2" and rev1["case"]["erClinicName"] == "Lake Union 24/7 Pet ER"
    assert r.call("create_or_update_triage_case", {})["action"] == "unchanged"
    r.call("calculate_toxin_risk", {"toxin": "baking_chocolate", "amount": 4, "unit": "square", "symptoms": ["tremors"]})
    rev2 = r.call("create_or_update_triage_case", {"reason": "barge-in"})
    diff = {d["field"]: (d["before"], d["after"]) for d in rev2["diff"]}
    assert diff["doseMgKg"] == (57.0, 86.7)
    assert diff["tier"] == ("URGENT_ER", "CRITICAL_ER")
    assert diff["erBayPriority"] == ("P2", "P1")
    assert diff["toxinName"] == ("70% dark chocolate", "unsweetened baking chocolate")
    assert diff["amount"] == ("3 bars", "4 squares")
    assert [rv["revision"] for rv in r.db.case_revisions("PAW-4091")] == [1, 2]


def test_er_clinics_and_dialysis_routing(tmp_path, clock):
    r, s = runner_for(tmp_path, clock)
    res = r.call("find_nearest_er_clinics", {})
    names = [(c["name"], c["distance_mi"], c["wait_min"]) for c in res["clinics"]]
    assert names == [("Lake Union 24/7 Pet ER", 3.1, 8), ("Harborview Animal Urgent Care", 5.4, 15),
                     ("Metro Veterinary Specialists", 8.2, 22)]
    assert res["recommendedId"] == "lakeunion"
    assert r.call("find_nearest_er_clinics", {"needs_dialysis": True})["recommendedId"] == "metro"


def test_sms_sends_via_twilio_when_configured(tmp_path, clock):
    sent = []
    r, s = runner_for(tmp_path, clock, twilio_account_sid="AC1", twilio_auth_token="x", twilio_from_number="+12065550000")
    r.sms_sender = lambda to, body: sent.append((to, body)) or "SM123"
    s.mode, s.caller = "twilio", "+12065550100"
    r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 0.5, "unit": "bar"})
    r.call("create_or_update_triage_case", {})
    card = r.call("send_sms_care_card", {})
    assert card["status"] == "sent" and card["sid"] == "SM123" and card["to"] == "•••• 0100"
    assert "9.5 mg/kg" in sent[0][1] and "PAW-4091 Rev 1" in sent[0][1]
    assert "Do NOT induce vomiting" in sent[0][1]


def test_whisper_briefing_contents():
    case = {"caseId": "PAW-4091", "revision": 2, "tier": "CRITICAL_ER", "petName": "Biscuit", "breed": "Golden Retriever",
            "species": "dog", "weightKg": 9.98, "toxinName": "70% dark chocolate", "amount": "2 bars", "totalMg": 684.0,
            "compound": "theobromine", "doseMgKg": 68.5, "minutesSinceIngestion": 15, "symptoms": "tremors",
            "allergies": "Sulfa drugs", "erBayCode": "LKU-R1", "erClinicName": "Lake Union 24/7 Pet ER"}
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
        out["pin"] = text_of(enter_pin(ws, DEMO_PIN))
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
    assert "Biscuit" in d["pin"] and "39.7-pound golden retriever" in d["pin"] and "sulfa" in d["pin"]
    assert "57.0 milligrams per kilogram" in d["rev1"] and "PAW 4091" in d["rev1"]
    assert "Lake Union 24/7 Pet ER" in d["rev1"] and "cardiac range" in d["rev1"]
    assert "vomit" in d["rev1"]
    assert "86.7 milligrams per kilogram" in d["rev2"] and "revision 2" in d["rev2"]
    assert "unsweetened baking chocolate" in d["rev2"]
    assert "connecting you to the on-call emergency vet" in d["rev2"]
    end = d["end"]
    assert end["type"] == "end"
    payload = json.loads(end["handoffData"])
    assert payload == {**payload, "reason": "er_vet_handoff", "caseId": "PAW-4091", "revision": 2,
                       "tier": "CRITICAL_ER", "doseMgKg": 86.7}
    snap = d["snapshot"]
    assert snap["status"] == "handoff"
    assert [t["name"] for t in snap["tools"]] == [
        "lookup_pet_record",
        "calculate_toxin_risk", "find_nearest_er_clinics", "create_or_update_triage_case", "send_sms_care_card",
        "calculate_toxin_risk", "find_nearest_er_clinics", "create_or_update_triage_case", "send_sms_care_card",
        "escalate_er_vet_handoff",
    ]
    assert len(snap["sms"]) == 2 and "Rev 2" in snap["sms"][1]["body"] and "86.7 mg/kg" in snap["sms"][1]["body"]
    assert snap["case"]["revision"] == 2 and snap["case"]["erBayCode"] == "LKU-R1"
    assert snap["handoff"]["handoffData"]["caseId"] == "PAW-4091"
    assert "Allergy: Sulfa drugs" in snap["handoff"]["whisper"]
    assert snap["assessmentHistory"][0]["doseMgKg"] == 57.0
    assert snap["assessmentHistory"][0]["tier"] == "URGENT_ER"


def test_barge_in_rolls_back_unread_tts_in_transcript(client):
    snap = run_demo(client)["snapshot"]
    rev1 = next(t for t in snap["transcript"] if t["role"] == "agent" and "57.0" in t["text"])
    assert rev1["spoken"] and rev1["rolledBack"]
    assert rev1["text"].startswith(rev1["spoken"])
    assert rev1["text"].endswith(rev1["rolledBack"])
    assert rev1["interruptedAtMs"] == 9300
    diff_fields = [d["field"] for d in snap["revisions"][1]["diff"]]
    assert diff_fields[:3] == ["doseMgKg", "tier", "erBayPriority"]
    assert "barge-in" in snap["revisions"][1]["reason"]
    assert "substance 70% dark chocolate → unsweetened baking chocolate" in snap["revisions"][1]["reason"]


def test_whisper_endpoint_reads_case_from_db(client):
    run_demo(client)
    x = client.post("/twilio/vet-whisper?case=PAW-4091&rev=2").text  # no session token: falls back to the stored case
    assert "<Say" in x and "86.7 milligrams per kilogram" in x and "Biscuit" in x
    assert "Unverified" in client.post("/twilio/vet-whisper?case=DROP TABLE").text
    assert client.post("/twiml/whisper?case=PAW-4091").status_code in (404, 405)  # the unscreened whisper is gone


# =============================================================== v2.1 guided replay (?demo=1)

# The inbound frames of one replay, in order. web/src/lib/demo.test.ts asserts the browser sends the same list.
REPLAY_FRAMES = ["setup", "interrupt", "dtmf", "dtmf", "dtmf", "dtmf", "prompt", "interrupt", "prompt"]


def replay(client, path: str, sid: str) -> dict:
    """Drive the exact frames the `Demo Call ▶` replay sends (constants read from web/src/lib/demo.ts)."""
    out: dict = {}
    with client.websocket_connect(path) as ws:
        ws.send_json(setup_frame(sid))
        out["greeting"] = text_of(collect(ws))
        # The first PIN key lands while the greeting is still playing.
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": out["greeting"][:30].rsplit(" ", 1)[0],
                      "durationUntilInterruptMs": 2000})
        out["pin"] = text_of(enter_pin(ws, DEMO_PIN))
        ws.send_json({"type": "prompt", "voicePrompt": DEMO_STEP_2, "lang": "en-US", "last": True})
        out["rev1"] = text_of(collect(ws))
        heard = out["rev1"][: len(out["rev1"]) // 3].rsplit(" ", 1)[0]  # cut in mid-sentence
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 4600})
        ws.send_json({"type": "prompt", "voicePrompt": DEMO_STEP_3, "lang": "en-US", "last": True})
        frames = collect(ws, stop_on_end=True)
        out["rev2"] = text_of(frames)
        out["end"] = json.loads(frames[-1]["handoffData"])
    out["sid"] = "SIM-DEMO-" + sid[4:] if "demo=1" in path else sid
    out["snapshot"] = client.get(f"/api/sessions/{out['sid']}").json()
    return out


def test_demo_flag_is_gated_to_the_browser_simulator(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    reg = app.state.registry
    with TestClient(app) as c:
        with c.websocket_connect("/ws/relay?sim=1&demo=1") as ws:
            ws.send_json(setup_frame("SIM-gate-a"))
            collect(ws)
        with c.websocket_connect("/ws/relay?sim=1&demo=true") as ws:
            ws.send_json(setup_frame("SIM-DEMO-gate-b"))  # a client can't self-label as a demo
            collect(ws)
        with c.websocket_connect("/ws/relay?demo=1") as ws:  # real-call path ignores demo=1
            ws.send_json(setup_frame("SIM-DEMO-gate-c"))
            collect(ws)
    a, b, real = reg.get("SIM-DEMO-gate-a"), reg.get("SIM-gate-b"), reg.get("CADEMO-gate-c")
    assert a is not None and a.demo and a.mode == "sim" and a.snapshot()["demo"] is True
    assert b is not None and not b.demo and reg.get("SIM-DEMO-gate-b") is None
    assert real is not None and not real.demo and real.mode == "twilio"
    assert reg.latest_id == "CADEMO-gate-c"

    locked = create_app(make_settings(tmp_path, allow_simulator=False), clock=clock)
    with TestClient(locked) as c, pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/relay?sim=1&demo=1") as ws:
            ws.receive_text()


def test_demo_replay_is_isolated_from_visitor_sessions_and_the_database(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    db, reg = app.state.db, app.state.registry
    with TestClient(app) as c:
        visitor = replay(c, "/ws/relay?sim=1", "SIM-visitor-1")
        demo = replay(c, "/ws/relay?sim=1&demo=1", "SIM-replay-1")
        assert demo["sid"] == "SIM-DEMO-replay-1" and demo["snapshot"]["demo"] is True
        # The operator `live` feed and latest-session API still point at the visitor.
        assert reg.latest_id == "SIM-visitor-1"
        assert c.get("/api/sessions/live").json()["sessionId"] == "SIM-visitor-1"
        # Fresh unsaved store: the replay wrote nothing to SQLite and didn't consume a case number.
        assert db.tool_calls("SIM-DEMO-replay-1") == [] and db.sms_for_session("SIM-DEMO-replay-1") == []
        assert [r["revision"] for r in db.case_revisions("PAW-4091")] == [1, 2]
        assert db.get_case("PAW-4091")["session_id"] == "SIM-visitor-1"
        assert db.next_case_id() == "PAW-4092"
        # Resetting a demo session never writes PIN state into the real database.
        c.post("/api/sessions/SIM-DEMO-replay-1/reset")
        assert db.pin_state("session:SIM-DEMO-replay-1") == {"failures": 0, "locked_until": 0.0}
        with db._lock:
            assert db.conn.execute("SELECT COUNT(*) FROM pin_attempts WHERE key LIKE '%DEMO%'").fetchone()[0] == 0
    assert visitor["snapshot"]["demo"] is False


def test_demo_sessions_never_reach_the_live_operator_feed(clock):
    import asyncio

    from server.main import ConsoleHub

    class FakeWS:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(text)

    hub, live, own = ConsoleHub(clock), FakeWS(), FakeWS()
    hub.add("live", live)
    hub.add("SIM-DEMO-x", own)
    asyncio.run(hub.publish(CallSession(session_id="SIM-DEMO-x", demo=True)))
    assert len(own.sent) == 1 and live.sent == []
    asyncio.run(hub.publish(CallSession(session_id="SIM-visitor")))
    assert len(live.sent) == 1


def test_demo_replay_parity_with_a_visitor_call_on_ws_relay(client):
    demo = replay(client, "/ws/relay?sim=1&demo=1", "SIM-parity-demo")
    visitor = replay(client, "/ws/relay?sim=1", "SIM-parity-visitor")
    for key in ("greeting", "pin", "rev1", "rev2"):
        assert demo[key] == visitor[key], key
    strip = lambda d: {k: v for k, v in d.items() if k != "sessionId"}  # noqa: E731
    assert strip(demo["end"]) == strip(visitor["end"])
    # The scripted crisis: PIN 2409 → Biscuit 18 kg → 57.0 mg/kg URGENT at Lake Union → barge-in → 86.7 CRITICAL.
    snap = demo["snapshot"]
    assert snap["pet"]["name"] == "Biscuit" and snap["pet"]["weightKg"] == BISCUIT_KG
    assert [(h["doseMgKg"], h["tier"]) for h in snap["assessmentHistory"]] == [(57.0, "URGENT_ER")]
    assert (snap["assessment"]["doseMgKg"], snap["assessment"]["tier"]) == (86.7, "CRITICAL_ER")
    assert snap["revisions"][0]["data"]["erClinicName"] == "Lake Union 24/7 Pet ER"
    assert snap["revisions"][0]["data"]["erBayPriority"] == "P2" and snap["case"]["erBayPriority"] == "P1"
    assert [f["data"]["type"] for f in snap["frames"] if f["dir"] == "in"] == REPLAY_FRAMES
    greeting, rev1 = [t for t in snap["transcript"] if t["role"] == "agent" and t.get("rolledBack")]
    assert greeting["text"].startswith("Pawline pet emergency line") and greeting["interruptedAtMs"] == 2000
    assert "57.0" in rev1["text"] and rev1["interruptedAtMs"] == 4600
    assert snap["handoff"]["status"] == "bridging" and len(snap["sms"]) == 2
    assert demo["end"]["caseId"] == visitor["end"]["caseId"] == "PAW-4091"  # demo store didn't consume a number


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
        first = text_of(collect(ws))
        assert "emergencia roja, crítica" in first and "No le provoque el vómito" in first and "florero?" in first
        ws.send_json({"type": "prompt", "voicePrompt": "No, solo la hoja", "last": True})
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


def test_partial_prompts_do_not_start_turns_and_bad_frames_are_tolerated(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_text("not json")
        ws.send_json({"type": "prompt", "voicePrompt": "ignored before setup", "last": True})
        ws.send_json(setup_frame("SIM-partial"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": "my dog", "last": False})
        ws.send_json({"type": "error", "description": "test error"})
        collect(ws)
    snap = client.get("/api/sessions/SIM-partial").json()
    assert [t["role"] for t in snap["transcript"]] == ["agent", "system", "agent"]
    assert snap["voiceTelemetry"]["errorRecoveryCount"] == 1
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
        assert r.headers["cache-control"] == "no-store"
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
            assert tool_msg["role"] == "tool" and '"doseMgKg": 300.6' in tool_msg["content"]
            msg = {"role": "assistant", "content": "That's 300.6 milligrams per kilogram. Go to the ER now."}
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    eng = OpenAIEngine(make_settings(tmp_path, openai_api_key="k"), clock, httpx.Client(transport=httpx.MockTransport(handler)))
    r, s = runner_for(tmp_path, clock)
    s.add_caller("he ate 3 pieces of sugar free gum")
    turn = eng.handle_prompt(s, "he ate 3 pieces of sugar free gum", r)
    assert "300.6" in turn.text and s.tools[0]["name"] == "calculate_toxin_risk"
    assert s.assessment["tier"] == "CRITICAL_ER"


# =============================================================== v2.2 feline true lily (Mochi, ?demo=2)

MOCHI_PIN = demo_constant("MOCHI_PIN")
MOCHI_REPORT = demo_constant("MOCHI_REPORT")
MOCHI_CUT_IN = demo_constant("MOCHI_CUT_IN")
LILY_ROUTES = ["petal", "leaf", "flower", "pollen", "vase water"]


def say(ws, text: str, stop_on_end: bool = False) -> list[dict]:
    ws.send_json({"type": "prompt", "voicePrompt": text, "lang": "en-US", "last": True})
    return collect(ws, stop_on_end=stop_on_end)


def mochi_replay(client, path: str, sid: str) -> dict:
    """The frames the `?demo=2` replay sends, with its strings read from web/src/lib/demo.ts."""
    out: dict = {}
    with client.websocket_connect(path) as ws:
        ws.send_json(setup_frame(sid))
        out["greeting"] = text_of(collect(ws))
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": out["greeting"][:30].rsplit(" ", 1)[0],
                      "durationUntilInterruptMs": 2000})
        out["pin"] = text_of(enter_pin(ws, MOCHI_PIN))
        frames = say(ws, MOCHI_REPORT)
        out["rev1"], out["rev1_types"] = text_of(frames), [f["type"] for f in frames]
        out["after_rev1"] = client.get(f"/api/sessions/{sid_of(path, sid)}").json()
        heard = out["rev1"][: len(out["rev1"]) // 4].rsplit(" ", 1)[0]
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 4600})
        frames = say(ws, MOCHI_CUT_IN, stop_on_end=True)
        out["rev2"], out["end"] = text_of(frames), json.loads(frames[-1]["handoffData"])
    out["snapshot"] = client.get(f"/api/sessions/{sid_of(path, sid)}").json()
    return out


def sid_of(path: str, sid: str) -> str:
    return "SIM-DEMO-" + sid[4:] if "demo=" in path else sid


def owner_facing_sentences(snapshot: dict) -> list[str]:
    texts = [t["text"] for t in snapshot["transcript"] if t["role"] == "agent"]
    texts += [m["body"] for m in snapshot["sms"]]
    checklist = (snapshot["assessment"] or {}).get("checklist", {"do": [], "dont": []})
    texts += checklist["do"] + checklist["dont"] + (snapshot["assessment"] or {}).get("doNot", [])
    return [x for t in texts for x in re.split(r"(?<=[.!?])\s+|\n", t) if x]


def assert_never_advises_home_emesis(snapshot: dict) -> None:
    negation = re.compile(r"\b(do not|don't|never|no|not)\b", re.IGNORECASE)
    for sentence in owner_facing_sentences(snapshot):
        if re.search(r"induc|make .{0,20}vomit|vomit[ao]|vómito|peroxide", sentence, re.IGNORECASE):
            assert negation.search(sentence) or re.search(r"\b(watch|signs?|changes?|si )\b", sentence, re.I), sentence
        assert not re.search(r"^(induce|give .{0,30}peroxide|make (him|her|your (cat|dog)) vomit)", sentence, re.I), sentence


@pytest.mark.parametrize("route", LILY_ROUTES)
@pytest.mark.parametrize("weight", [None, 1.5, MOCHI_KG, 11.0])
def test_any_true_lily_route_is_red_for_a_cat_at_any_weight(route, weight):
    r = tx.assess("lilies", "cat", weight, None, parts=[route])
    assert r["tier"] == "CRITICAL_ER" and r["band"] == "EMERGENCY · KIDNEY INJURY"
    assert r["anyExposure"] is True and r["erRequired"] is True and r["needsDialysis"] is True
    assert r["doseMgKg"] is None and r["totalMg"] is None and r["mgPerUnit"] is None  # no invented mg/kg
    assert r["amountText"] == route and route in r["formula"]


def test_lily_amounts_never_change_the_tier():
    for amount, unit in [(0.1, "petal"), (1, "petal"), (20, "leaf"), (0, "leaf")]:
        assert tx.assess("lilies", "cat", MOCHI_KG, amount, unit)["tier"] == "CRITICAL_ER"
    assert tx.assess("lilies", "cat", MOCHI_KG, None)["amountText"] == "amount not reported"  # not "1 leaf"


def test_feline_lily_protocol_and_sources_cite_merck_and_the_fda():
    r = tx.assess("lilies", "cat", MOCHI_KG, 1, "petal", 30, parts=["petal", "vase water"])
    plan = " ".join(r["erProtocol"])
    assert "activated charcoal" in plan and "2–3× maintenance for 48–72 hours" in plan and "dialysis" in plan
    assert "vet-induced emesis" in plan
    merck, fda = r["sources"]
    assert merck.startswith("Merck Veterinary Manual") and "pollen" not in merck  # Merck doesn't say that
    assert fda.startswith("U.S. FDA") and "pollen" in fda and "vase water" in fda and "18-hour" in fda
    assert r["amountText"] == "1 petal + vase water"


def test_species_guard_the_nephrotoxin_rule_is_feline_only():
    dog = tx.assess("lilies", "dog", STATED_22LB_KG, 3, "flower")
    assert dog["tier"] == "SAFE_MONITOR" and dog["erProtocol"] == [] and dog["sources"] == []
    assert dog["needsDialysis"] is False
    with pytest.raises(ValueError):
        tx.assess("lilies", "parrot", None, None)
    # Weight is optional only where the dose doesn't matter.
    with pytest.raises(ValueError):
        tx.assess("dark_chocolate", "cat", None, 1)
    for name in ["Easter lily", "tiger lily", "stargazer lilies", "daylily", "lirio", "azucena"]:
        assert tx.resolve_toxin(name) == "lilies", name
    for name in ["lily of the valley", "lily-of-the-valley", "lirio de los valles"]:
        assert tx.resolve_toxin(name) == "lily_of_the_valley", name
    for name in ["gloriosa lily", "flame lily"]:
        assert tx.resolve_toxin(name) is None, name


@pytest.mark.parametrize("species", ["dog", "cat"])
def test_lily_of_the_valley_goes_to_a_vet_not_to_the_true_lily_rule(client, species):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame(f"SIM-valley-{species}"))
        collect(ws)
        frames = say(ws, f"My 30 pound {species} chewed our lily of the valley", stop_on_end=True)
    reply = text_of(frames)
    assert "monitor" not in reply.lower() and frames[-1]["type"] == "end"
    snap = client.get(f"/api/sessions/SIM-valley-{species}").json()
    assert snap["assessment"]["toxin"] == "lily_of_the_valley"
    assert snap["assessment"]["tier"] == "CRITICAL_ER"
    assert snap["assessment"]["compound"] == "cardiac glycosides"
    assert snap["handoff"]["handoffData"]["reason"] == "er_vet_handoff"


def test_denying_a_lookalike_keeps_the_true_lily_flow(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-not-valley"))
        collect(ws)
        reply = text_of(say(ws, "My cat chewed an Easter lily, not lily of the valley"))
    assert "true lily" in reply and "emergency" in reply


@pytest.mark.parametrize("path", ["/ws/relay?sim=1&demo=2", "/ws/relay?sim=1"])
def test_mochi_replay_is_red_at_rev1_and_transfers_after_the_barge_in(client, path):
    d = mochi_replay(client, path, "SIM-mochi-1")
    assert "Carlos" in d["pin"] and "Mochi, your 9.3-pound domestic shorthair" in d["pin"]
    # Rev 1: red immediately, told to leave, no home emesis, one exposure question, not yet transferred.
    for phrase in ["any part of a true lily", "red, critical emergency", "Do not make her vomit at home",
                   "Head to Metro Veterinary Specialists now", "drink from the vase?"]:
        assert phrase in d["rev1"], phrase
    assert "end" not in d["rev1_types"] and "milligram" not in d["rev1"]
    first = d["after_rev1"]
    assert first["case"]["tier"] == "CRITICAL_ER" and first["case"]["erBayCode"] == "MVS-R1"
    assert first["case"]["amount"] == "1 petal" and first["transferPending"] is True and first["handoff"] is None
    # Rev 2 after the bilingual barge-in: decontamination, IV diuresis, ER transfer.
    for phrase in ["Vase water counts as a lily exposure too", "about 30 minutes ago", "decontamination at the ER now",
                   "at least 48 hours of IV fluids", "Do not make her vomit at home", "revision 2",
                   "connecting you to the on-call emergency vet"]:
        assert phrase in d["rev2"], phrase
    assert d["end"] == {**d["end"], "reason": "er_vet_handoff", "caseId": "PAW-4091", "revision": 2,
                        "tier": "CRITICAL_ER", "doseMgKg": None}
    snap = d["snapshot"]
    assert snap["status"] == "handoff" and snap["transferPending"] is False
    assert snap["case"]["amount"] == "1 petal + vase water" and snap["case"]["minutesSinceIngestion"] == 30
    diff = {x["field"]: (x["before"], x["after"]) for x in snap["revisions"][1]["diff"]}
    assert diff == {"amount": ("1 petal", "1 petal + vase water"), "minutesReported": (5, 30)}
    assert "barge-in" in snap["revisions"][1]["reason"]
    assert [t["name"] for t in snap["tools"]][-5:] == [
        "calculate_toxin_risk", "find_nearest_er_clinics", "create_or_update_triage_case", "send_sms_care_card",
        "escalate_er_vet_handoff",
    ]
    sms = snap["sms"][-1]["body"]
    assert "1 petal + vase water" in sms and "48-72 h of IV fluids" in sms and "no safe dose" in sms
    assert "Do NOT make your cat vomit at home" in sms and "mg/kg" not in sms and "None" not in sms
    whisper = snap["handoff"]["whisper"]
    assert "True lily (Lilium/Hemerocallis) exposure: 1 petal + vase water" in whisper
    assert "48 to 72 hours" in whisper and "milligrams" not in whisper and "Mild asthma" in whisper
    rev1 = next(t for t in snap["transcript"] if t["role"] == "agent" and "red, critical" in t["text"])
    assert rev1["rolledBack"] and rev1["interruptedAtMs"] == 4600
    assert [f["data"]["type"] for f in snap["frames"] if f["dir"] == "in"] == REPLAY_FRAMES
    assert_never_advises_home_emesis(snap)


def test_demo_2_is_a_replay_with_its_own_throwaway_store(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    db, reg = app.state.db, app.state.registry
    with TestClient(app) as c:
        d = mochi_replay(c, "/ws/relay?sim=1&demo=2", "SIM-iso-2")
        assert d["snapshot"]["demo"] is True and reg.latest_id is None
        assert db.tool_calls("SIM-DEMO-iso-2") == [] and db.next_case_id() == "PAW-4091"
        with c.websocket_connect("/ws/relay?sim=1&demo=3") as ws:  # unknown flags are ordinary calls
            ws.send_json(setup_frame("SIM-flag-3"))
            collect(ws)
        assert reg.get("SIM-flag-3").demo is False
        with c.websocket_connect("/ws/relay?demo=2") as ws:  # real-call path ignores it
            ws.send_json(setup_frame("CA-real"))
            collect(ws)
        assert reg.get("CA-real").demo is False


@pytest.mark.parametrize(
    "answer,revision",
    [("No", 1), ("Okay, we're leaving now, thanks", 1), ("No, she didn't drink any water", 1),
     ("No, she only drank from her water bowl", 1), ("Yes", 2), ("Yes, she drank the water", 2),
     ("I'm not sure if she drank from the vase", 2), ("There's pollen on her nose too", 2)],
)
def test_any_answer_to_the_exposure_question_transfers(client, answer, revision):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-answer"))
        collect(ws)
        enter_pin(ws, MOCHI_PIN)
        say(ws, MOCHI_REPORT)
        frames = say(ws, answer, stop_on_end=True)
    assert frames[-1]["type"] == "end" and "connecting you to the on-call emergency vet" in text_of(frames)
    snap = client.get("/api/sessions/SIM-answer").json()
    assert snap["case"]["revision"] == revision and snap["handoff"]["revision"] == revision
    assert_never_advises_home_emesis(snap)


def test_switching_language_during_the_hold_still_transfers_in_spanish(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-hold-es"))
        collect(ws)
        enter_pin(ws, MOCHI_PIN)
        say(ws, MOCHI_REPORT)
        frames = say(ws, "Español, por favor", stop_on_end=True)
    assert frames[0]["type"] == "language" and frames[-1]["type"] == "end"
    assert "veterinario de urgencias" in text_of(frames)


def test_silence_after_the_exposure_question_still_transfers(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, transfer_hold_seconds=0.2), clock=clock)) as c:
        with c.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(setup_frame("SIM-silent"))
            collect(ws)
            enter_pin(ws, MOCHI_PIN)
            say(ws, MOCHI_REPORT)
            frames = collect(ws, stop_on_end=True)  # the caller says nothing
        snap = c.get("/api/sessions/SIM-silent").json()
    assert frames[-1]["type"] == "end" and "Head to Metro Veterinary Specialists now" in text_of(frames)
    assert snap["handoff"]["handoffData"]["caseId"] == "PAW-4091" and snap["transferPending"] is False
    assert any("No answer to the exposure question" in t["text"] for t in snap["transcript"] if t["role"] == "system")


@pytest.mark.parametrize(
    "report",
    ["My cat licked the water from the lily vase", "My cat chewed a lily and she's vomiting",
     "Mi gato bebió agua del florero con lirios"],
)
def test_vase_water_or_signs_in_the_first_report_transfer_at_once(client, report):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-now"))
        collect(ws)
        frames = say(ws, report, stop_on_end=True)
    assert frames[-1]["type"] == "end"
    snap = client.get("/api/sessions/SIM-now").json()
    assert snap["case"]["tier"] == "CRITICAL_ER" and snap["case"]["revision"] == 1


def test_unverified_cat_owner_is_never_asked_for_a_weight(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-noweight"))
        collect(ws)
        reply = text_of(say(ws, "My cat ate a lily"))
    assert "red, critical" in reply and "weigh" not in reply and "None" not in reply
    snap = client.get("/api/sessions/SIM-noweight").json()
    assert snap["case"]["weightKg"] is None and snap["case"]["amount"] == "amount not reported"
    assert "kg" not in snap["sms"][-1]["body"]
    assert "None" not in snap["sms"][-1]["body"]


def test_a_lily_with_no_species_asks_cat_or_dog_first(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-nospecies"))
        collect(ws)
        assert "deadly to cats" in text_of(say(ws, "Help, the lilies got chewed"))
        assert "red, critical" in text_of(say(ws, "It's a cat"))


def test_a_second_lily_contact_keeps_the_earliest_clock(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-clock"))
        collect(ws)
        say(ws, "My cat chewed a lily petal an hour ago")
        say(ws, "Wait, she just licked the vase water too", stop_on_end=True)
    case = client.get("/api/sessions/SIM-clock").json()["case"]
    assert case["minutesSinceIngestion"] == 60 and case["amount"] == "1 petal + vase water"


def test_model_engine_cannot_drop_an_owed_transfer(tmp_path, clock):
    """An LLM that opens the lily case but forgets to escalate gets overruled on the next turn."""
    steps = iter([
        [("calculate_toxin_risk", {"toxin": "lilies", "amount": 0, "exposure_parts": ["petal"]}),
         ("find_nearest_er_clinics", {}), ("create_or_update_triage_case", {})],
        "Leave for the ER now.",
        "Okay.",
    ])

    def handler(req: httpx.Request) -> httpx.Response:
        step = next(steps)
        if isinstance(step, str):
            msg = {"role": "assistant", "content": step}
        else:
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                for i, (n, a) in enumerate(step)]}
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    eng = OpenAIEngine(make_settings(tmp_path, openai_api_key="k"), clock,
                       httpx.Client(transport=httpx.MockTransport(handler)))
    r, s = runner_for(tmp_path, clock)
    r.call("lookup_pet_record", {"pin": MOCHI_PIN})
    first = eng.handle_prompt(s, "she chewed a lily petal", r)
    assert not first.ends and s.transfer_pending is True
    second = eng.handle_prompt(s, "ok", r)
    assert second.ends and s.transfer_pending is False and s.handoff["caseId"] == "PAW-4091"


@pytest.mark.parametrize("species", ["dog", "cat"])
@pytest.mark.parametrize("toxin", ["lilies", "grapes_raisins"])
def test_dose_independent_exposures_never_report_a_dose(toxin, species):
    r = tx.assess(toxin, species, 10, 2)
    assert r["anyExposure"] and r["doseMgKg"] is None and r["totalMg"] is None
    assert r["emesis"]["homeInduction"] is False


@pytest.mark.parametrize("language", ["en", "es"])
def test_grapes_with_new_signs_escalate_without_inventing_milligrams(client, language):
    first, then = {
        "en": ("My 40 pound dog ate some grapes", "Wait, now he's shaking"),
        "es": ("Mi perro de 20 kilos comió uvas", "Espera, ahora está temblando"),
    }[language]
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-grapes-signs"))
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": first, "last": True})
        collect(ws)
        ws.send_json({"type": "prompt", "voicePrompt": then, "last": True})
        frames = collect(ws, stop_on_end=True)
        reply = text_of(frames)
    snap = client.get("/api/sessions/SIM-grapes-signs").json()
    assert snap["case"]["tier"] == "CRITICAL_ER" and frames[-1]["type"] == "end"
    spoken = [reply, snap["sms"][-1]["body"], snap["handoff"]["whisper"]]
    assert not any(re.search(r"mg/kg|milligrams|miligramos|None", x) for x in spoken), spoken


def test_no_toxin_species_or_route_ever_gets_home_emesis_advice():
    for key in tx.TOXINS:
        for species in ("dog", "cat"):
            r = tx.assess(key, species, 8, 1, minutes_since=10)
            assert r["emesis"]["homeInduction"] is False
            assert not any(re.search(r"induce|make .* vomit|peroxide", x, re.I) for x in r["checklist"]["do"])
            assert any(re.search(r"(do not|don't).*vomit", x, re.I) for x in r["checklist"]["dont"])
            if species == "cat":
                assert "cat" in r["emesis"]["instruction"] and "vomit" in r["doNot"][0]


def test_existing_database_reweighs_mochi(tmp_path):
    path = str(tmp_path / "v21.db")
    old = Database(path)
    old.conn.execute("UPDATE pets SET weight_kg = 4.31, weight_lb = 9.5 WHERE pin = '6280'")
    old.close()
    assert Database(path).pet_by_pin("6280")["weight_kg"] == MOCHI_KG


def test_a_bare_yes_is_recorded_only_if_the_caller_heard_the_question(client):
    def run(sid: str, interrupted: bool) -> dict:
        with client.websocket_connect("/ws/relay?sim=1") as ws:
            ws.send_json(setup_frame(sid))
            collect(ws)
            enter_pin(ws, MOCHI_PIN)
            reply = text_of(say(ws, MOCHI_REPORT))
            if interrupted:  # cut off long before the question: "yes" can't be answering it
                ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": reply[:40], "durationUntilInterruptMs": 3000})
            say(ws, "Yes okay, we're going", stop_on_end=True)
        return client.get(f"/api/sessions/{sid}").json()

    assert run("SIM-yes-heard", False)["case"]["amount"] == "1 petal + pollen or vase water"
    assert run("SIM-yes-cut", True)["case"]["amount"] == "1 petal"


def test_spanish_barge_in_runs_the_whole_mochi_flow(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-mochi-es"))
        collect(ws)
        say(ws, "Español, por favor")
        enter_pin(ws, MOCHI_PIN)
        first = text_of(say(ws, "Mochi acaba de morder un pétalo del lirio de Pascua"))
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": first[:50], "durationUntilInterruptMs": 4000})
        frames = say(ws, "¡Espera! También lamió el agua del florero hace treinta minutos", stop_on_end=True)
    reply = text_of(frames)
    assert "El agua del florero también es exposición al lirio" in reply and "unos 30 minutos" in reply
    assert "al menos 48 horas de suero intravenoso" in reply and frames[-1]["type"] == "end"
    snap = client.get("/api/sessions/SIM-mochi-es").json()
    assert snap["case"]["amount"] == "1 petal + vase water" and snap["case"]["minutesSinceIngestion"] == 30
    assert "Contacto hace ~30 min" in snap["sms"][-1]["body"]
    assert_never_advises_home_emesis(snap)


def test_a_dog_with_a_lily_keeps_the_plant_not_a_wrapper(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-dog-lily"))
        collect(ws)
        reply = text_of(say(ws, "My dog chewed a lily leaf"))
    assert "mild stomach upset" in reply
    snap = client.get("/api/sessions/SIM-dog-lily").json()
    assert snap["case"]["tier"] == "SAFE_MONITOR" and snap["handoff"] is None and snap["transferPending"] is False
    assert "Keep the plant or a photo of it." in snap["assessment"]["checklist"]["do"]
    assert "Bring the plant or a photo." in snap["sms"][-1]["body"]


def test_the_question_skips_pollen_when_pollen_was_already_reported(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-pollen"))
        collect(ws)
        reply = text_of(say(ws, "My cat has lily pollen all over her nose"))
    assert "drink from the vase?" in reply and "get pollen" not in reply


def test_keying_the_pin_during_the_hold_loads_the_record_and_transfers(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-pin-later"))
        collect(ws)
        say(ws, "My cat ate a lily")
        for digit in MOCHI_PIN:
            ws.send_json({"type": "dtmf", "digit": digit})
        frames = collect(ws, stop_on_end=True)
    snap = client.get("/api/sessions/SIM-pin-later").json()
    assert frames[-1]["type"] == "end" and snap["case"]["petName"] == "Mochi" and snap["case"]["revision"] == 2
    assert snap["handoff"]["revision"] == 2 and snap["transferPending"] is False


# =============================================================== web fixture parity

# web/src/lib/*.test.ts format SBAR, sheet and journey from this file, so it must be what the engine says today.
# Regenerate after an intentional change: UPDATE_FIXTURES=1 pytest -k web_fixture
WEB_FIXTURE = DEMO_TS.parent / "replay.fixture.json"
FIXTURE_KEYS = ("pet", "slots", "assessment", "case", "revisions", "recommendedClinic", "handoff", "transferPending")


def replay_states(tmp_path: Path, flag: str, pin: str, report: str, cut_in: str) -> dict:
    """Snapshots after Rev 1 and after the barge-in of one guided replay, on a frozen clock."""
    states: dict = {}
    sid = f"SIM-DEMO-fixture{flag}"

    def snap(c) -> dict:
        full = c.get(f"/api/sessions/{sid}").json()
        return {k: full[k] for k in FIXTURE_KEYS}

    with TestClient(create_app(make_settings(tmp_path), clock=FakeClock())) as c:
        with c.websocket_connect(f"/ws/relay?sim=1&demo={flag}") as ws:
            ws.send_json(setup_frame(sid))
            collect(ws)
            enter_pin(ws, pin)
            reply = text_of(say(ws, report))
            states["rev1"] = snap(c)
            ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": reply[:60], "durationUntilInterruptMs": 4600})
            say(ws, cut_in, stop_on_end=True)
            states["rev2"] = snap(c)
    return states


def test_web_fixture_matches_the_engine(tmp_path):
    built = {
        "biscuit": replay_states(tmp_path, "1", DEMO_PIN, DEMO_STEP_2, DEMO_STEP_3),
        "mochi": replay_states(tmp_path, "2", MOCHI_PIN, MOCHI_REPORT, MOCHI_CUT_IN),
    }
    if os.environ.get("UPDATE_FIXTURES"):
        WEB_FIXTURE.write_text(json.dumps(built, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(WEB_FIXTURE.read_text(encoding="utf-8")) == built


# ---------------------------------------------------------------- species guard: which animal is it?

def talk(client, sid: str, *turns: str, pin: str | None = None) -> tuple[str, dict]:
    """Say each line in turn (stopping if the call ends); return the last reply and the session."""
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame(sid))
        collect(ws)
        if pin:
            enter_pin(ws, pin)
        reply = ""
        for line in turns:
            frames = say(ws, line)
            reply = text_of(frames)
    return reply, client.get(f"/api/sessions/{sid}").json()


@pytest.mark.parametrize(
    "line",
    ["My cat just chewed our Easter lily", "Mi gata mordió un lirio", "My dog ate a lily, and so did my cat",
     "Our siamese chewed the lily"],
)
def test_a_cat_and_a_lily_on_a_dogs_record_is_never_monitor_at_home(client, line):
    reply, snap = talk(client, "SIM-guard", line, pin=BISCUIT_PIN)
    assert snap["case"]["species"] == "cat" and snap["case"]["tier"] == "CRITICAL_ER"
    assert snap["case"]["petName"] is None and snap["case"]["weightKg"] is None and snap["pet"] is None
    assert "monitor" not in reply and "Biscuit" not in reply and snap["transferPending"] is True
    assert any("Different animal" in t["text"] for t in snap["transcript"] if t["role"] == "system")


def test_the_cat_that_chewed_it_too_takes_over_the_case_and_is_transferred(client):
    reply, snap = talk(client, "SIM-too", "Biscuit chewed a lily leaf", "Wait, my cat chewed it too!", pin=BISCUIT_PIN)
    assert snap["revisions"][0]["data"]["species"] == "dog" and snap["case"]["species"] == "cat"
    assert snap["case"]["tier"] == "CRITICAL_ER" and snap["case"]["amount"] == "amount not reported"  # not Biscuit's leaf
    assert snap["handoff"] is not None and "connecting you" in reply


def test_a_dog_mention_never_downgrades_a_cats_lily(client):
    reply, snap = talk(client, "SIM-keep-cat", "My cat ate a lily", "My dog was near it as well")
    assert snap["case"]["species"] == "cat" and snap["case"]["tier"] == "CRITICAL_ER" and snap["handoff"] is not None
    _, mochi = talk(client, "SIM-keep-mochi", "Our dog knocked over the lilies and she licked the pollen", pin=MOCHI_PIN)
    assert mochi["case"]["petName"] == "Mochi" and mochi["case"]["tier"] == "CRITICAL_ER"


@pytest.mark.parametrize(
    "line",
    ["He ate three bars of dark chocolate next to the cat food", "Biscuit ate three bars of chocolate the cat knocked over",
     "My dog ate three bars of chocolate off my cat's bed", "He ate three bars of dark chocolate, we don't have a cat"],
)
def test_passing_cat_mentions_keep_the_dogs_record(client, line):
    _, snap = talk(client, "SIM-passing", line, pin=BISCUIT_PIN)
    assert snap["case"]["petName"] == "Biscuit" and snap["case"]["doseMgKg"] == 57.0


@pytest.mark.parametrize("line", ["She got into the dog's chocolate, three bars", "She ate the dog's ibuprofen, one tablet"])
def test_the_other_pets_belongings_do_not_change_species(client, line):
    _, snap = talk(client, "SIM-belongs", line, pin=MOCHI_PIN)
    assert snap["case"]["petName"] == "Mochi" and snap["case"]["species"] == "cat"


def test_my_cats_eaten_it_is_the_cat_not_a_possession(client):
    _, snap = talk(client, "SIM-contraction", "My cat's eaten a lily", pin=BISCUIT_PIN)
    assert snap["case"]["species"] == "cat" and snap["case"]["tier"] == "CRITICAL_ER"


def test_another_species_gets_its_own_weight_not_the_records(client):
    reply, snap = talk(client, "SIM-tylenol", "My cat ate a Tylenol", pin=BISCUIT_PIN)
    assert "weigh" in reply and snap["case"] is None and snap["pet"] is None
    _, snap = talk(client, "SIM-tylenol-2", "My cat ate a Tylenol", "9 pounds", pin=BISCUIT_PIN)
    assert snap["case"]["species"] == "cat" and snap["case"]["tier"] == "CRITICAL_ER" and snap["case"]["weightLb"] == 9.0
    _, dog = talk(client, "SIM-dog-on-mochi", "My dog ate a bar of milk chocolate", pin=MOCHI_PIN)
    assert dog["pet"] is None and dog["slots"]["species"] == "dog" and dog["slots"]["weightKg"] is None


def test_a_dogs_pin_cannot_rewrite_an_open_cat_lily_case(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-wrongpin"))
        collect(ws)
        say(ws, "My cat ate a lily")
        for digit in BISCUIT_PIN:
            ws.send_json({"type": "dtmf", "digit": digit})
        frames = collect(ws, stop_on_end=True)
    snap = client.get("/api/sessions/SIM-wrongpin").json()
    assert "leaving that record aside" in text_of(frames) and frames[-1]["type"] == "end"
    assert snap["case"]["species"] == "cat" and snap["case"]["tier"] == "CRITICAL_ER" and snap["pet"] is None
    assert snap["pin"]["failures"] == 0


# =============================================================== v2.3 false lilies, xylitol & redacted audit export

@pytest.mark.parametrize("phrase,expected", [
    ("peace lily", "peace_lily"),
    ("Spathiphyllum", "peace_lily"),
    ("calla lily", "calla_lily"),
    ("Zantedeschia", "calla_lily"),
    ("Peruvian lily", "peruvian_lily"),
    ("Alstroemeria", "peruvian_lily"),
    ("birch sugar", "xylitol"),
    ("sugar-free gum", "xylitol"),
])
def test_v23_toxin_aliases_resolve_cleanly(phrase, expected):
    assert tx.resolve_toxin(phrase) == expected


@pytest.mark.parametrize("species", ["cat", "dog"])
@pytest.mark.parametrize("toxin_key", ["peace_lily", "calla_lily"])
def test_peace_and_calla_lilies_are_oxalate_amber_not_aki(species, toxin_key):
    r = tx.assess(toxin_key, species, MOCHI_KG, 1, "leaf")
    assert r["tier"] == "VET_CALLBACK"
    assert r["compound"] == "insoluble calcium oxalate crystals"
    assert r["needsDialysis"] is False
    assert "not a true lily" in r["note"].lower()


@pytest.mark.parametrize("species", ["cat", "dog"])
def test_peruvian_lily_is_mild_gi_not_nephrotoxic(species):
    r = tx.assess("peruvian_lily", species, MOCHI_KG, 1, "petal")
    assert r["tier"] == "SAFE_MONITOR"
    assert r["compound"] == "tulipalin A"
    assert r["needsDialysis"] is False
    assert "not a true lily" in r["note"].lower()


def test_peace_lily_live_call_does_not_over_triage_as_aki_and_forbids_home_emesis(client):
    reply, snap = talk(client, "SIM-peace-lily", "My cat chewed a peace lily leaf 10 minutes ago")
    assert snap["assessment"]["toxin"] == "peace_lily"
    assert snap["case"]["tier"] == "VET_CALLBACK"
    assert "not a true lily" in reply.lower() or "oxalate" in reply.lower()
    assert_never_advises_home_emesis(snap)


def test_xylitol_birch_sugar_dog_hypoglycemia_and_hepatic_vs_cat_safe(client):
    # Dog: 10 kg eating 2g birch sugar -> 200 mg/kg hypoglycemia CRITICAL_ER
    dog_hypo = tx.assess("xylitol", "dog", 10.0, 2, "g")
    assert dog_hypo["doseMgKg"] == 200.0 and dog_hypo["band"] == "HYPOGLYCEMIA" and dog_hypo["tier"] == "CRITICAL_ER"
    # Dog: 10 kg eating 6g xylitol -> 600 mg/kg hepatic necrosis CRITICAL_ER
    dog_liver = tx.assess("xylitol", "dog", 10.0, 6, "g")
    assert dog_liver["doseMgKg"] == 600.0 and dog_liver["band"] == "HEPATIC NECROSIS" and dog_liver["tier"] == "CRITICAL_ER"
    # Cat: Merck reports toxicosis in dogs only
    cat = tx.assess("xylitol", "cat", MOCHI_KG, 1, "piece")
    assert cat["tier"] == "SAFE_MONITOR" and cat["anyExposure"] is True

    # Live simulated call with birch sugar on Biscuit (18 kg): 3 pieces = 3000 mg -> 166.7 mg/kg CRITICAL_ER
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-xylitol-live"))
        collect(ws)
        enter_pin(ws, BISCUIT_PIN)
        frames = say(ws, "Biscuit ate 3 pieces of sugar-free gum with birch sugar 20 minutes ago", stop_on_end=True)
    snap = client.get("/api/sessions/SIM-xylitol-live").json()
    assert snap["assessment"]["toxin"] == "xylitol"
    assert snap["assessment"]["doseMgKg"] == round(3000 / BISCUIT_KG, 1)
    assert snap["case"]["tier"] == "CRITICAL_ER" and frames[-1]["type"] == "end"


def test_audit_export_endpoint_redacts_pins_phones_and_secrets(client):
    d = mochi_replay(client, "/ws/relay?sim=1&demo=2", "SIM-audit-mochi")
    sid = sid_of("/ws/relay?sim=1&demo=2", "SIM-audit-mochi")
    resp = client.get(f"/api/sessions/{sid}/audit")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert 'attachment; filename="pawline-audit-' in resp.headers["content-disposition"]
    raw = resp.text
    assert MOCHI_PIN not in raw, "entered PIN must never leak in audit JSON"
    data = resp.json()
    assert data["schema"] == "pawline.audit/v1"
    assert data["conversationRelay"]["framesSeen"] > 0
    assert data["tools"]["count"] > 0
    assert len(data["caseRevisions"]) == 2
    assert data["sbar"]["acuity"] == "RED"
    assert all(f["data"].get("digit") == "•" for f in data["conversationRelay"]["frames"] if f["type"] == "dtmf")
    # Also test redact helper directly against spoken PINs, phones, and Twilio/API tokens
    from server.audit import redact
    cleaned = redact(
        {"from": "+12065550199", "note": "My PIN is 2409 and AC" + "a" * 32 + " sk-secretkey1234567890"},
        {"2409"},
    )
    assert cleaned["from"] == "•••• 0199"
    assert "2409" not in cleaned["note"]
    assert "aaaa" not in cleaned["note"]
    assert "sk-secretkey" not in cleaned["note"]


# =============================================================== v2.4 toxicology reference API

def tox_check(client, **body):
    return client.post("/api/toxicology/check", json=body)


def test_catalog_lists_all_twelve_toxins_with_bands_mechanisms_and_linked_sources(client):
    r = client.get("/api/toxicology/catalog")
    data = r.json()
    assert r.status_code == 200 and data["count"] == 12 and "veterinarian" in data["disclaimer"]
    assert [t["key"] for t in data["toxins"]] == list(tx.TOXINS)
    for t in data["toxins"]:
        assert t["mechanism"] and t["warnings"] and t["defaultUnit"] in [u["unit"] for u in t["units"]]
        for species in ("dog", "cat"):
            entry = t["species"][species]
            assert entry["bands"][0]["start"] == 0
            assert all(b["urgency"] in ("GREEN", "AMBER", "RED") for b in entry["bands"])
            assert entry["citations"] and all(c["url"].startswith("https://") for c in entry["citations"])
            assert any(c["text"].startswith(("Merck Veterinary Manual", "U.S. FDA")) for c in entry["citations"])
    by_key = {t["key"]: t for t in data["toxins"]}
    assert by_key["xylitol"]["species"]["dog"]["erFromMgKg"] == 100
    assert by_key["xylitol"]["species"]["cat"]["doseIndependent"] is True
    assert by_key["ibuprofen"]["species"]["cat"]["erFromMgKg"] == 25
    assert by_key["lilies"]["species"]["cat"]["bands"][0]["urgency"] == "RED"
    assert by_key["lilies"]["species"]["dog"]["bands"][0]["urgency"] == "GREEN"
    assert {u["mgPerUnit"] for u in by_key["peace_lily"]["units"]} == {None}


def test_catalog_threshold_notes_match_the_sbar_wording():
    src = (DEMO_TS.parent / "sbar.ts").read_text(encoding="utf-8")
    block = src.split("export const THRESHOLD_SOURCE", 1)[1].split("};", 1)[0]
    assert dict(re.findall(r'^\s*(\w+): "(.*)",$', block, re.MULTILINE)) == reference.THRESHOLD_NOTES


def test_check_dog_dark_chocolate_math_matches_the_live_call(client):
    r = tox_check(client, species="dog", weight_kg=18, toxin="dark_chocolate", amount=3, unit="bar",
                  minutes_since_ingestion=15)
    body = r.json()
    assert r.status_code == 200
    assert (body["doseMgKg"], body["totalMg"], body["urgency"], body["tier"]) == (57.0, 1026, "AMBER", "URGENT_ER")
    assert body["formula"] == "3 bars × 342 mg = 1026 mg ÷ 18.00 kg"
    assert body["emesis"]["homeInduction"] is False and body["emesis"]["windowRemainingMin"] == 105
    assert "adenosine" in body["mechanism"] and "Chocolate Toxicosis" in body["citations"][0]["text"]
    assert "theobromine only" in body["warnings"][0] and "signs are not considered" in body["scope"]
    squares = tox_check(client, species="dog", weight_kg=18, toxin="baking_chocolate", amount=4, unit="square").json()
    assert squares["doseMgKg"] == 86.7 and squares["urgency"] == "RED"


@pytest.mark.parametrize("grams,dose,urgency,band", [
    (0.999, 99.9, "AMBER", "SUB-THRESHOLD"),
    (1, 100.0, "RED", "HYPOGLYCEMIA"),
    (4.99, 499.0, "RED", "HYPOGLYCEMIA"),
    (5, 500.0, "RED", "HEPATIC NECROSIS"),
])
def test_check_dog_xylitol_100_and_500_mg_per_kg_tiers(client, grams, dose, urgency, band):
    body = tox_check(client, species="dog", toxin="xylitol", weight_kg=10, amount=grams, unit="g").json()
    assert (body["doseMgKg"], body["urgency"], body["band"]) == (dose, urgency, band)
    assert any("500 mg/kg or more" in step for step in body["erProtocol"]) is (band == "HEPATIC NECROSIS")


@pytest.mark.parametrize("toxin,urgency,tier", [
    ("lilies", "RED", "CRITICAL_ER"),
    ("peace_lily", "AMBER", "VET_CALLBACK"),
    ("peruvian_lily", "GREEN", "SAFE_MONITOR"),
])
def test_check_separates_cat_easter_lily_peace_lily_and_peruvian_lily(client, toxin, urgency, tier):
    body = tox_check(client, species="cat", toxin=toxin).json()
    assert (body["urgency"], body["tier"]) == (urgency, tier)
    assert body["doseMgKg"] is None and body["totalMg"] is None and body["emesis"]["homeInduction"] is False
    assert any("FDA" in c["text"] for c in body["citations"])


def test_check_agrees_with_the_engine_for_every_toxin_and_species(client):
    for key in tx.TOXINS:
        for species in ("dog", "cat"):
            body = tox_check(client, species=species, toxin=key, weight_kg=8, amount=2).json()
            expected = tx.assess(key, species, 8, 2)
            for field in ("tier", "doseMgKg", "totalMg", "formula", "band", "erProtocol", "emesis"):
                assert body[field] == expected[field], (key, species, field)


@pytest.mark.parametrize("override,field", [
    ({"species": "ferret"}, "species"),
    ({"species": None}, "species"),
    ({"toxin": "antifreeze"}, "toxin"),
    ({"weight_kg": None}, "weight_kg"),
    ({"weight_kg": 0}, "weight_kg"),
    ({"weight_kg": 121}, "weight_kg"),
    ({"weight_kg": "5"}, "weight_kg"),
    ({"weight_kg": True}, "weight_kg"),
    ({"amount": None}, "amount"),
    ({"amount": -1}, "amount"),
    ({"amount": 2_000_000}, "amount"),
    ({"unit": "bar"}, "unit"),  # the engine would silently swap in the default unit
    ({"minutes_since_ingestion": -5}, "minutes_since_ingestion"),
    ({"symptoms": ["tremors"]}, "symptoms"),  # not considered here, so never silently ignored
])
def test_check_rejects_bad_input_with_422(client, override, field):
    r = tox_check(client, **{"species": "dog", "toxin": "ibuprofen", "weight_kg": 5, "amount": 1} | override)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize("raw,status", [
    ('{"species":"dog","toxin":"ibuprofen","weight_kg":NaN,"amount":1}', 422),
    ('{"species":"dog","toxin":"ibuprofen","weight_kg":5,"amount":Infinity}', 422),
    ('{"species":"dog","toxin":"ibuprofen","weight_kg":5,"amount":1,"minutes_since_ingestion":1e400}', 422),
    ('{"\\ud800": 1}', 422),
    ("not json", 400),
])
def test_check_answers_4xx_to_unserialisable_or_malformed_bodies(client, raw, status):
    r = client.post("/api/toxicology/check", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == status


def test_reference_api_needs_no_console_key_and_opens_no_session(tmp_path, clock):
    app = create_app(make_settings(tmp_path, console_api_key="s3cret"), clock=clock)
    with TestClient(app) as c:
        assert c.get("/api/toxicology/catalog").status_code == 200
        assert c.post("/api/toxicology/check", json={"species": "cat", "toxin": "lilies"}).status_code == 200
    assert app.state.registry.latest() is None


def test_server_and_web_package_are_version_2_15_0(client):
    assert client.get("/api/health").json()["version"] == "2.15.1"
    for name in ("package.json", "package-lock.json"):
        package = json.loads((DEMO_TS.parents[2] / name).read_text(encoding="utf-8"))
        assert package["version"] == "2.15.1"
        assert package.get("packages", {}).get("", package)["version"] == "2.15.1"


# =============================================================== v2.7 voice telemetry and preflight

@pytest.mark.parametrize("values,expected", [
    ([], {"count": 0, "p50": None, "p95": None}),
    ([0], {"count": 1, "p50": 0, "p95": 0}),
    ([30, 10], {"count": 2, "p50": 20, "p95": 29}),
    ([100, 20, 0], {"count": 3, "p50": 20, "p95": 92}),
])
def test_voice_latency_percentiles(values, expected):
    assert percentiles(values) == expected


def test_voice_turn_keeps_tool_offsets_and_spends_zero_on_no_tools():
    turn = TurnTiming("speech", 10, lambda: 10.120)
    turn.record_tool(10.012, 10.023)
    turn.record_tool(10.030, 10.031)
    turn.first_token = 92
    assert turn.finish() == {
        "kind": "speech", "agentEntryId": None, "firstTokenMs": 92, "speechEndToFirstTokenMs": 92,
        "toolExecMs": 12, "totalTurnMs": 120,
        "toolSpans": [{"offsetMs": 12, "durationMs": 11}, {"offsetMs": 30, "durationMs": 1}],
    }
    keypad = TurnTiming("dtmf", 10, lambda: 10.001, first_token=0.8).finish()
    assert keypad["speechEndToFirstTokenMs"] is None and keypad["firstTokenMs"] == 0.8
    assert keypad["toolExecMs"] == 0 and keypad["toolSpans"] == []


@pytest.mark.parametrize("path,sid", [
    ("/ws/relay", "CA" + "a" * 32),
    ("/ws/relay?sim=1&demo=1", "SIM-voice-timing"),
])
def test_voice_telemetry_on_twilio_and_guided_replay_matches_audit(client, path, sid):
    call = replay(client, path, sid)
    telemetry = call["snapshot"]["voiceTelemetry"]
    assert telemetry["scope"] == "relay"
    assert [turn["kind"] for turn in telemetry["turns"]] == ["greeting", "dtmf", "speech", "speech"]
    for turn in telemetry["turns"]:
        assert 0 <= turn["firstTokenMs"] <= turn["totalTurnMs"]
        assert turn["toolExecMs"] == pytest.approx(sum(s["durationMs"] for s in turn["toolSpans"]))
        assert all(s["offsetMs"] + s["durationMs"] <= turn["totalTurnMs"] + 0.001 for s in turn["toolSpans"])
        expected = turn["firstTokenMs"] if turn["kind"] == "speech" else None
        assert turn["speechEndToFirstTokenMs"] == expected
    assert telemetry["turns"][1]["toolSpans"] and telemetry["turns"][2]["toolSpans"]
    assert telemetry["heardOnlyRollbackCount"] == 2
    assert [b["agentEntryId"] for b in telemetry["bargeIns"]] == [
        telemetry["turns"][0]["agentEntryId"], telemetry["turns"][2]["agentEntryId"],
    ]
    assert all(b["rolledBackChars"] > 0 and 0 <= b["bargeInCutoverMs"] < 2000 for b in telemetry["bargeIns"])
    assert {key: data["count"] for key, data in telemetry["summary"].items()} == {
        "speechEndToFirstTokenMs": 2, "toolExecMs": 4, "totalTurnMs": 4, "bargeInCutoverMs": 2,
    }
    audit = client.get(f'/api/sessions/{call["sid"]}/audit').json()
    assert audit["voiceTelemetry"] == telemetry
    assert all(any(t["id"] == b["agentEntryId"] and t["rolledBack"] for t in audit["transcript"])
               for b in telemetry["bargeIns"])


def test_cutover_is_published_after_history_rollback_and_ignores_duplicate_interrupts(tmp_path, clock, monkeypatch):
    monotonic = FakeClock(10.0)
    original = CallSession.apply_interrupt

    def apply_interrupt(session, heard, played):
        result = original(session, heard, played)
        if result:
            assert session.history[-1]["content"] == f"{heard} [caller interrupted]"
        monotonic.advance(0.018)
        return result

    monkeypatch.setattr(CallSession, "apply_interrupt", apply_interrupt)
    app = create_app(make_settings(tmp_path), clock=clock, timer=monotonic)
    sid = "SIM-cutover"
    with TestClient(app) as c, c.websocket_connect(f"/ws/console/{sid}") as console, \
            c.websocket_connect("/ws/relay?sim=1") as ws:
        assert console.receive_json()["type"] == "waiting"
        ws.send_json(setup_frame(sid))
        greeting = text_of(collect(ws))
        assert console.receive_json()["session"]["voiceTelemetry"]["bargeIns"] == []
        heard = greeting.split()[0]
        interrupted = {"type": "interrupt", "utteranceUntilInterrupt": heard, "durationUntilInterruptMs": 4600}
        ws.send_json(interrupted)
        snap = console.receive_json()["session"]
        telemetry = snap["voiceTelemetry"]
        barge = telemetry["bargeIns"][0]
        assert barge["bargeInCutoverMs"] == 18
        assert telemetry["summary"]["bargeInCutoverMs"] == {"count": 1, "p50": 18, "p95": 18}
        agent = next(t for t in snap["transcript"] if t["id"] == barge["agentEntryId"])
        assert agent["spoken"] == heard and agent["interruptedAtMs"] == 4600
        ws.send_json(interrupted)
        assert console.receive_json()["session"]["voiceTelemetry"] == telemetry
        ws.send_json({"type": "prompt", "voicePrompt": "partial speech", "last": False})
        partial = console.receive_json()["session"]
        assert partial["partialPrompt"] == "partial speech"
        assert partial["voiceTelemetry"] == telemetry
        ws.send_json({"type": "prompt", "voicePrompt": "  ", "last": True})
        cleared = console.receive_json()["session"]
        assert cleared["partialPrompt"] is None
        assert cleared["voiceTelemetry"] == telemetry
        ws.send_json({"type": "dtmf", "digit": "2"})
        assert console.receive_json()["session"]["voiceTelemetry"] == telemetry
        for digit in "40":
            ws.send_json({"type": "dtmf", "digit": digit})
            assert console.receive_json()["session"]["voiceTelemetry"] == telemetry
        fully_heard = text_of(enter_pin(ws, "9"))
        keypad = console.receive_json()["session"]["voiceTelemetry"]
        assert keypad["turns"][-1]["kind"] == "dtmf"
        ws.send_json({**interrupted, "utteranceUntilInterrupt": fully_heard})
        complete = console.receive_json()["session"]["voiceTelemetry"]
        assert complete["bargeIns"][-1]["rolledBackChars"] == 0
        assert complete["heardOnlyRollbackCount"] == 1


def test_preflight_demo_is_deterministic_and_write_probe_leaves_no_rows(client):
    db = client.app.state.db
    rows_before = [tuple(r) for r in db.conn.execute("SELECT * FROM counters")]
    first = client.get("/api/preflight")
    second = client.get("/api/preflight")
    assert first.status_code == 200 and first.content == second.content
    assert first.headers["cache-control"] == "no-store"
    assert first.json() == {
        "version": "2.15.1", "status": "demo", "webhookSignature": "disabled",
        "conversationRelay": {"path": "/ws/relay", "status": "registered", "simulator": "enabled"},
        "voiceSdk": "demo", "llm": {"requested": "auto", "active": "mock", "status": "demo"},
        "sqlite": {"write": "ok"}, "sms": "demo", "erTransfer": "fallback",
    }
    assert not db.conn.in_transaction
    assert [tuple(r) for r in db.conn.execute("SELECT * FROM counters")] == rows_before


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_preflight_reports_only_fixed_statuses_even_with_all_live_secrets(tmp_path, provider):
    private = {
        "twilio_account_sid": "AC" + "a" * 32, "twilio_auth_token": "authTokenFixture-DoNotEcho",
        "twilio_api_key": "SK" + "b" * 32, "twilio_api_secret": "apiSecretFixture-DoNotEcho",
        "twilio_twiml_app_sid": "AP" + "c" * 32, "twilio_from_number": "+12065550123",
        "er_vet_number": "+12065550124", "openai_api_key": "openaiFixture-DoNotEcho",
        "anthropic_api_key": "anthropicFixture-DoNotEcho", "console_api_key": "consoleFixture-DoNotEcho",
        "gemini_api_key": "geminiFixture-DoNotEcho", "gemini_model": "gemini-private-model",
        "public_base_url": "https://privateFixture-DoNotEcho.example",
        "openai_model": "openai-private-model", "anthropic_model": "anthropic-private-model",
    }
    app = create_app(make_settings(tmp_path, validate_signature=True, llm_provider=provider, allow_simulator=False,
                                   **private))
    with TestClient(app) as c:
        response = c.get("/api/preflight?token=never-echo-query", headers={"x-console-api-key": "never-echo-header"})
        assert response.status_code == 200
        assert response.json() == {
            "version": "2.15.1", "status": "ready", "webhookSignature": "enforced",
            "conversationRelay": {"path": "/ws/relay", "status": "registered", "simulator": "disabled"},
            "voiceSdk": "configured", "llm": {"requested": provider, "active": provider, "status": "configured"},
            "sqlite": {"write": "ok"}, "sms": "configured", "erTransfer": "configured",
        }
        assert all(secret not in response.text for secret in private.values())
        assert "never-echo" not in response.text
        assert c.post("/twiml/voice").status_code == 403


@pytest.mark.parametrize("provider,requested", [
    ("anthropic", "anthropic"), ("openai", "openai"), ("gemini", "gemini"), ("opaque-secret-value", "unsupported"),
])
def test_preflight_reports_missing_credentials_and_real_sqlite_write_failure(tmp_path, provider, requested):
    app = create_app(make_settings(tmp_path, validate_signature=True, llm_provider=provider,
                                   twilio_account_sid="AC" + "a" * 32))
    with TestClient(app) as c:
        conn = app.state.db.conn
        conn.execute("PRAGMA query_only=ON")
        response = c.get("/api/preflight")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "degraded"
        assert data["webhookSignature"] == "missing-auth-token"
        assert data["llm"] == {"requested": requested, "active": "mock", "status": "fallback"}
        assert data["voiceSdk"] == "demo" and data["sms"] == "demo"
        assert data["sqlite"] == {"write": "failed"} and not conn.in_transaction
        assert str(tmp_path) not in response.text and "opaque-secret-value" not in response.text
        assert app.state.db.journal_mode() == "wal"
        conn.execute("PRAGMA query_only=OFF")
        assert c.get("/api/preflight").json()["sqlite"]["write"] == "ok"


def test_preflight_checks_actual_websocket_registration(client):
    routes = client.app.router.routes
    relay = next(route for route in routes if getattr(route, "path", None) == "/ws/relay")
    routes.remove(relay)
    result = client.get("/api/preflight").json()
    assert result["status"] == "degraded" and result["conversationRelay"]["status"] == "missing"


def test_voice_telemetry_ui_contract_is_bound_to_snapshot_and_print_footer():
    src = DEMO_TS.parent.parent
    app = (src / "App.tsx").read_text()
    strip = (src / "components/VoiceTelemetryStrip.tsx").read_text()
    intake = (src / "components/IntakeSheet.tsx").read_text()
    css = (src / "styles.css").read_text()
    assert '<VoiceTelemetryStrip telemetry={snap?.voiceTelemetry}' in app
    assert 'voiceTelemetry: snap?.voiceTelemetry' in app
    assert 'Voice Latency &amp; Barge-In Telemetry' in strip and 'Heard-only rollbacks' in strip
    assert 'toolSpans' in strip and 'voice-telemetry-track' in strip and '.voice-telemetry-track' in css
    assert re.search(r'<footer className="ip-foot">.*\{b\.voiceLatency\}.*</footer>', intake, re.S)


# web/src/lib/toxGuide.test.ts renders these. Regenerate after an intentional change:
# UPDATE_FIXTURES=1 pytest -k toxicology_fixture
TOX_FIXTURE = DEMO_TS.parent / "toxicology.fixture.json"


def test_web_toxicology_fixture_matches_the_api(client):
    checks = {
        "biscuit": {"species": "dog", "toxin": "baking_chocolate", "weight_kg": 18, "amount": 4, "unit": "square",
                    "minutes_since_ingestion": 15},
        "catLily": {"species": "cat", "toxin": "lilies"},
    }
    built = {"catalog": client.get("/api/toxicology/catalog").json(),
             "checks": {name: tox_check(client, **body).json() for name, body in checks.items()}}
    if os.environ.get("UPDATE_FIXTURES"):
        TOX_FIXTURE.write_text(json.dumps(built, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(TOX_FIXTURE.read_text(encoding="utf-8")) == built


# =============================================================== v2.4 browser simulator isolation

PHONE_SID = "CA" + "0123456789abcdef" * 2


@pytest.mark.parametrize("path", ["/ws/relay?sim=1", "/ws/relay?sim=1&demo=1"])
@pytest.mark.parametrize("ids", [
    {"callSid": PHONE_SID},
    {"sessionId": PHONE_SID},
    {"callSid": "", "sessionId": "VXSIM-abc"},
    {"callSid": "sim-lowercase"},
    {"callSid": 12345},
])
def test_simulator_refuses_non_sim_ids_with_1008(tmp_path, clock, path, ids):
    app = create_app(make_settings(tmp_path), clock=clock)
    with TestClient(app) as c:
        with c.websocket_connect(path) as ws:
            ws.send_json({"type": "setup", **ids})
            with pytest.raises(WebSocketDisconnect) as refused:
                ws.receive_json()
    assert refused.value.code == 1008
    assert app.state.registry.latest() is None and not app.state.registry._items


@pytest.mark.parametrize("path,prefix", [("/ws/relay?sim=1", "SIM-"), ("/ws/relay?sim=1&demo=2", "SIM-DEMO-")])
def test_simulator_names_an_anonymous_setup(tmp_path, clock, path, prefix):
    app = create_app(make_settings(tmp_path), clock=clock)
    with TestClient(app) as c:
        with c.websocket_connect(path) as ws:
            ws.send_json({"type": "setup"})
            assert "Pawline" in text_of(collect(ws))
    (sid,) = app.state.registry._items
    assert sid.startswith(prefix) and len(sid) == len(prefix) + 32


def test_a_browser_setup_cannot_take_over_a_live_phone_call(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    registry = app.state.registry
    with TestClient(app) as c:
        with c.websocket_connect("/ws/relay") as phone:
            phone.send_json(setup_frame(PHONE_SID))
            collect(phone)
            call = registry.get(PHONE_SID)
            with c.websocket_connect("/ws/relay?sim=1") as browser:
                browser.send_json(setup_frame("SIM-first"))
                collect(browser)
                browser.send_json(setup_frame(PHONE_SID))  # a second setup that names the phone call
                with pytest.raises(WebSocketDisconnect) as refused:
                    browser.receive_json()
            assert refused.value.code == 1008
            assert registry.get(PHONE_SID) is call and call.mode == "twilio" and call.status == "active"


def test_browser_calls_leave_the_live_operator_feed_to_phone_calls(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path), clock=clock)) as c:
        with c.websocket_connect("/ws/relay") as phone:
            phone.send_json(setup_frame("CA-phone"))
            collect(phone)
            with c.websocket_connect("/ws/console/live") as operator:
                live_snap = operator.receive_json()["session"]
                assert live_snap["mode"] == "twilio" and live_snap["sessionId"].startswith("••••")
                with c.websocket_connect("/ws/relay?sim=1") as browser:
                    browser.send_json(setup_frame("SIM-visitor"))
                    collect(browser)
                    say(browser, "My dog ate a bar of milk chocolate")
                say(phone, "My cat chewed a peace lily leaf")
                next_snap = operator.receive_json()["session"]
                assert next_snap["mode"] == "twilio" and next_snap["sessionId"].startswith("••••")
            live_rest = c.get("/api/sessions/live").json()
            assert live_rest["mode"] == "twilio" and live_rest["sessionId"].startswith("••••")
            assert c.get("/api/sessions/SIM-visitor").status_code == 200  # the visitor keeps its own feed


def test_a_flood_of_browser_calls_cannot_evict_a_phone_call(monkeypatch):
    monkeypatch.setattr("server.main.MAX_SESSIONS", 3)
    registry = SessionRegistry()
    registry.create(CallSession(session_id="CA-phone", mode="twilio"))
    for i in range(10):
        registry.create(CallSession(session_id=f"SIM-{i}"))
    assert registry.latest().session_id == "CA-phone"
    assert [k for k in ("CA-phone", "SIM-7", "SIM-8", "SIM-9") if registry.get(k)] == ["CA-phone", "SIM-8", "SIM-9"]


def test_only_a_phone_call_sends_a_real_text(tmp_path, clock):
    sent = []
    r, s = runner_for(tmp_path, clock, twilio_account_sid="AC1", twilio_auth_token="x", twilio_from_number="+12065550000")
    r.sms_sender = lambda to, body: sent.append(to) or "SM1"
    r.call("lookup_pet_record", {"pin": BISCUIT_PIN})
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 1, "unit": "bar"})
    r.call("create_or_update_triage_case", {})
    card = r.call("send_sms_care_card", {"to": "+19005550100"})  # a model talked into a number on the browser line
    assert s.mode == "sim" and card["status"] == "preview" and card["to"] is None and sent == []


# =============================================================== v2.4 audit export: phone numbers as people write them

@pytest.mark.parametrize("number", [
    "+12065550123", "+1 206 555 0123", "+44 20 7946 0958", "206-555-0123", "(206) 555 0123", "206.555.0123",
    "2065550123", "555-0123",
])
def test_audit_masks_phone_numbers_however_they_are_written(number):
    from server.audit import redact
    cleaned = redact({"voicePrompt": f"call me back at {number}, please"}, set())["voicePrompt"]
    assert number not in cleaned and f"•••• {number[-4:]}, please" in cleaned


def test_audit_leaves_clinical_text_and_ids_alone():
    from server.audit import redact
    for text in ("3 bars × 342 mg = 1026 mg ÷ 18.00 kg", "GI 100–125, renal 175–300 mg/kg", "PAW-4091 · 1420 Fairview",
                 "2027-01-15T08:00:00.000+00:00", "SIM-DEMO-0123456789012345abcdef", "57.0 → 86.7 (+29.7)"):
        assert redact({"text": text}, set())["text"] == text
    # A number ending in the caller's PIN digits keeps neither.
    assert redact("I'm on 206-555-2409", {"2409"}) == "I'm on •••• ••••"


def test_audit_export_of_a_call_holds_no_phone_number(client):
    _, snap = talk(client, "SIM-callback", "My dog ate a bar of milk chocolate, call me on 206-555-0123",
                   pin=BISCUIT_PIN)
    assert "206-555-0123" in snap["transcript"][-2]["text"]  # the live console still shows what was said
    raw = client.get("/api/sessions/SIM-callback/audit").text
    assert "206-555-0123" not in raw and not re.search(r"206 555 0\d{3}", raw)


# =============================================================== v2.5 audit export: invisible characters split nothing

# Built at run time, so no credential-shaped literal sits in the repository.
FAKE_SID = "AC" + "0123456789abcdef" * 2
FAKE_KEY_SID = "SK" + "fedcba9876543210" * 2
FAKE_LLM_KEY = "sk-" + "ant-abcdefghij1234567890"
INVISIBLE = ["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u034f", "\u180e", "\u202a", "\u2066",
             "\ufe0f", "\u3164", "\U000e0020", "\x01"]


def split_by(mark: str, text: str) -> str:
    return mark.join(text)


@pytest.mark.parametrize("mark", INVISIBLE, ids=lambda c: f"U+{ord(c):04X}")
def test_audit_masks_a_phone_number_and_keys_split_by_an_invisible_character(mark):
    from server.audit import redact
    phone, sid, key_sid, llm_key = (split_by(mark, s) for s in ("+12065550199", FAKE_SID, FAKE_KEY_SID, FAKE_LLM_KEY))
    cleaned = redact({"text": f"call {phone} sid {sid} key {key_sid} model {llm_key}", "from": phone}, set())
    assert cleaned == {"text": "call •••• 0199 sid •••• key •••• model ••••", "from": "•••• 0199"}


@pytest.mark.parametrize("text", [
    "Call\u200b206-555-0199",  # an invisible word break in front of the number
    "\u202a+1 206 555 0199\u202cnow",  # bidi marks around it, as phone apps paste numbers
    "Call\u200b206\u00ad555\u00ad0199",  # split and glued at once
    "Call\u200b555\u200b-0199",  # local 7-digit form
    "4091\u200b206\u200b555\u200b0199",
])
def test_audit_masks_a_number_that_removing_the_character_would_glue_to_its_neighbour(text):
    from server.audit import redact
    cleaned = redact({"text": text}, set())["text"]
    assert "•••• 0199" in cleaned and not re.search(r"206|555|\d{5}", cleaned)


def test_audit_masks_glued_keys_and_split_pins():
    from server.audit import redact
    # A model key has no fixed length, so it takes the glued word with it.
    for secret, rest in ((FAKE_SID, "end"), (FAKE_KEY_SID, "end"), (FAKE_LLM_KEY, "")):
        assert redact(f"token\u200b{split_by(chr(0x200b), secret)}\u200bend", set()) == f"token••••{rest}"
    assert redact("My PIN is 2\u200b4\u200b0\u200b9", set()) == "My PIN is ••••"
    assert redact("keyed 2\u200b4\u200b0\u200b9", {"2409"}) == "keyed ••••"
    assert redact("pin\u200b1\u200b2\u200b3\u200b4", set()) == "pin••••"
    assert redact("PIN\u200b2409", set()) == "PIN••••"
    for dose in ("Miniature Pinscher\u200b 1026 mg", "codeine\u00ad 1000 mg"):
        assert "••••" not in redact(dose, set())


def test_audit_still_folds_fullwidth_forms():
    from server.audit import redact
    assert redact("call \uff12\uff10\uff16\uff0d\uff15\uff15\uff15\uff0d\uff10\uff11\uff19\uff19", set()) == "call •••• 0199"


@pytest.mark.parametrize("text", [
    "¿Cuántos gramos? Mi gata lamió el agua del jarrón hace 30 minutos; ¡el niño se preocupó!",
    "Señora Muñoz: 1º informe, ½ barra de chocolate… 86.7 mg/kg · Rev 1 → Rev 2",
    "Biscuit ate 3 bars × 342 mg = 1026 mg ÷ 18.00 kg at 1420 Fairview Ave N",
])
def test_audit_keeps_english_and_spanish_text_intact(text):
    from server.audit import redact
    for written in (text, unicodedata.normalize("NFD", text)):
        assert redact(written, {"2409"}) == written
    # A hidden character costs only itself: accents, ordinals and clinical figures stay as written.
    assert redact(text.replace(" ", " \u200b"), {"2409"}) == text


def test_audit_hidden_class_covers_every_unicode_format_character_and_no_whitespace():
    from server.audit import HIDDEN_RE
    formats = [chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) == "Cf"]
    assert len(formats) > 150 and [f"U+{ord(c):04X}" for c in formats if not HIDDEN_RE.fullmatch(c)] == []
    assert not HIDDEN_RE.search(" \t\n\r\x0b\x0c\x85\u00a0\u2028\u3000")


def test_audit_endpoint_holds_no_phone_number_or_key_split_by_invisible_characters(client):
    phone, sid = "+1\u200b206\u200b555\u200b0199", "AC" + "\u200b" + FAKE_SID[2:]
    key_sid, llm_key = "SK" + "\u00ad" + FAKE_KEY_SID[2:], "sk-" + "\ufeff" + FAKE_LLM_KEY[3:]
    spoken = (f"My dog ate a bar of milk chocolate, call {phone} or 206\u00ad555\u00ad0142, "
              f"sid {sid} key {key_sid} model {llm_key}")
    _, snap = talk(client, "SIM-invisible", spoken, pin=BISCUIT_PIN)
    assert phone in snap["transcript"][-2]["text"]  # the live console still shows what arrived
    resp = client.get("/api/sessions/SIM-invisible/audit")
    prompts = [f["data"]["voicePrompt"] for f in resp.json()["conversationRelay"]["frames"] if f["type"] == "prompt"]
    assert prompts == ["My dog ate a bar of milk chocolate, call •••• 0199 or •••• 0142, "
                       "sid •••• key •••• model ••••"]
    visible = re.sub("[\u200b\u00ad\ufeff]", "", resp.text)
    assert visible == resp.text
    for leaked in ("2065550", "206555", FAKE_SID[2:], FAKE_KEY_SID[2:], FAKE_LLM_KEY[3:]):
        assert leaked not in visible



# =============================================================== v2.6 red flags: transfer first, maths second

def engine_case(tmp_path: Path, clock: FakeClock, *turns: str) -> tuple[CallSession, object]:
    """Run caller lines through the offline engine on a fresh simulator session; return it and the last turn."""
    runner, s = runner_for(tmp_path, clock)
    engine = MockTriageEngine(clock)
    turn = None
    for line in turns:
        s.add_caller(line)
        turn = engine.handle_prompt(s, line, runner)
        s.add_agent(turn.text)
    return s, turn


def test_a_seizure_with_known_chocolate_transfers_without_asking_for_a_weight(client):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-seizure"))
        collect(ws)
        frames = say(ws, "My dog ate dark chocolate and is having a seizure", stop_on_end=True)
    reply = text_of(frames)
    assert frames[-1]["type"] == "end" and json.loads(frames[-1]["handoffData"])["reason"] == "er_vet_handoff"
    assert "With a seizure, we don't wait for a dose calculation" in reply and "70% dark chocolate" in reply
    assert "weigh" not in reply and "how much" not in reply.lower()
    snap = client.get("/api/sessions/SIM-seizure").json()
    assert snap["status"] == "handoff" and snap["handoff"]["status"] == "bridging"
    assert snap["redFlag"]["signs"] == ["seizure"] and snap["redFlag"]["toxin"] == "dark_chocolate"
    assert "Active seizure" in snap["handoff"]["whisper"] and "weight not reported" in snap["handoff"]["whisper"]


@pytest.mark.parametrize(
    "line,sign",
    [
        ("My dog ate milk chocolate and collapsed", "collapse"),
        ("My dog got into ibuprofen and now he won't wake up", "unconscious"),
        ("He ate grapes and he's struggling to breathe", "difficulty breathing"),
        ("She chewed the xylitol gum and she's bleeding heavily", "severe bleeding"),
        ("He ate some chocolate and his belly is really swollen", "bloated abdomen"),
        ("My dog ate ibuprofen and her gums are turning blue", "cyanosis"),
        ("Mi perro comió chocolate y está convulsionando", "seizure"),
        ("My puppy ate something, he is unresponsive", "unconscious"),
    ],
)
def test_every_life_threatening_sign_goes_straight_to_the_vet(tmp_path, clock, line, sign):
    s, turn = engine_case(tmp_path, clock, line)
    assert turn.ends and s.handoff is not None and sign in s.slots.symptoms
    assert s.case is None and s.red_flag and sign in s.red_flag["signs"]
    spoken = turn.text.lower()
    assert ("vomit" in spoken or "vómito" in spoken) and "how much" not in spoken and "weigh" not in spoken
    assert "cuánto" not in spoken


@pytest.mark.parametrize(
    "line",
    [
        "My dog ate dark chocolate. Can chocolate cause seizures?",
        "My dog ate dark chocolate but he's not having a seizure",
        "My dog ate dark chocolate. He had a seizure last year.",
        "My dog ate dark chocolate, should I watch for tremors?",
        "My dog ate dark chocolate, is he going to collapse?",
    ],
)
def test_a_sign_asked_about_denied_or_long_past_is_not_an_emergency(tmp_path, clock, line):
    s, turn = engine_case(tmp_path, clock, line)
    assert s.handoff is None and not turn.ends and not s.slots.symptoms & tx.CRITICAL_SIGNS
    assert "weigh" in turn.text


@pytest.mark.parametrize("line", ["I think he might be having a seizure", "He had a seizure 5 minutes ago"])
def test_a_possible_or_recent_seizure_still_transfers(tmp_path, clock, line):
    s, turn = engine_case(tmp_path, clock, "My dog ate dark chocolate", line)
    assert turn.ends and s.handoff is not None


def test_a_red_flag_with_every_fact_known_is_scored_then_transferred(tmp_path, clock):
    s, turn = engine_case(tmp_path, clock, "My 20 kg dog ate one bar of milk chocolate and he's having a seizure")
    assert turn.ends and s.case["tier"] == "CRITICAL_ER" and s.case["doseMgKg"] == 4.5
    assert "seizure" in s.case["symptoms"] and "4.5 milligrams per kilogram" in s.handoff["whisper"]


def test_a_red_flag_said_with_the_pin_loads_the_record_for_the_vet(tmp_path, clock):
    s, turn = engine_case(tmp_path, clock, "My PIN is 2409 and he is having a seizure")
    assert turn.ends and s.pet["name"] == "Biscuit" and "Biscuit" in s.handoff["whisper"]
    assert "Allergy: Sulfa drugs" in s.handoff["whisper"] and "18 kilogram dog" in s.handoff["whisper"]


def test_a_model_engine_never_waits_on_the_model_for_a_red_flag(tmp_path, clock):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "How much does he weigh?"}]})

    settings = make_settings(tmp_path, llm_provider="anthropic", anthropic_api_key="test-key")
    engine = AnthropicEngine(settings, clock, client=httpx.Client(transport=httpx.MockTransport(handler)))
    runner, s = runner_for(tmp_path, clock)
    s.add_caller("My dog ate chocolate and is having a seizure")
    turn = engine.handle_prompt(s, "My dog ate chocolate and is having a seizure", runner)
    assert turn.ends and s.handoff is not None and calls == []


# =============================================================== v2.6 count × strength

def test_three_800_mg_ibuprofen_tablets_for_a_10_kg_dog_is_240_mg_per_kg_and_critical(client):
    reply, snap = talk(client, "SIM-ibu", "My 10 kg dog ate three 800 mg ibuprofen tablets")
    assert snap["case"]["doseMgKg"] == 240.0 and snap["case"]["totalMg"] == 2400
    assert snap["case"]["tier"] == "CRITICAL_ER" and snap["handoff"] is not None
    assert snap["case"]["amount"] == "3 × 800 mg tablets"
    assert snap["assessment"]["formula"] == "3 × 800 mg tablets = 2400 mg ÷ 10.00 kg"
    assert "Three 800 milligram tablets" in reply and "240.0 milligrams per kilogram" in reply
    assert "connecting you to the on-call emergency vet" in reply
    assert "3 × 800 mg tablets" in snap["sms"][-1]["body"]


@pytest.mark.parametrize(
    "line,total_mg",
    [
        ("my 10 kg dog ate 2 500mg pills of tylenol", 1000),
        ("my 10 kg dog ate four 200 mg ibuprofen", 800),
        ("my 10 kg dog ate 3 x 800 mg ibuprofen", 2400),
        ("my 10 kg dog ate three ibuprofen 800 mg", 2400),
        ("my 10 kg dog ate three tablets of 800 mg ibuprofen", 2400),
        ("my 10 kg dog ate three pills, 800 mg each, of advil", 2400),
        ("my 10 kg dog ate 800 mg ibuprofen, three of them", 2400),
        ("the ibuprofen tablets are 800 mg and my 10 kg dog ate three", 2400),
        ("my 10 kg dog ate two or three 800 mg ibuprofen tablets", 2400),
        ("my 10 kg dog ate a couple of 800 mg motrin", 1600),
        ("my 10 kg dog ate half of an 800 mg tablet of ibuprofen", 400),
        ("my 10 kg dog ate two 200 mg and one 800 mg ibuprofen", 1200),
        ("my 10 kg dog ate 800mg of ibuprofen", 800),
        ("my 10 kg dog ate 1,500 mg of ibuprofen", 1500),
        ("my 10 kg dog ate 2400 mg of ibuprofen", 2400),
        ("my 10 kg dog took 1 g of acetaminophen", 1000),
        ("my 10 kg dog ate two 500 mg extra strength tylenol", 1000),
        ("mi perro de 10 kilos comió tres pastillas de ibuprofeno de 800 mg", 2400),
    ],
)
def test_counts_multiply_strengths_into_total_milligrams(tmp_path, clock, line, total_mg):
    s, _ = engine_case(tmp_path, clock, line)
    assert s.case["totalMg"] == total_mg and s.case["doseMgKg"] == total_mg / 10, s.case


@pytest.mark.parametrize(
    "line,dose",
    [
        ("my 10 kg dog ate half a 100g bar of dark chocolate", 40.2),
        ("my 10 kg dog ate two 100 g bars of milk chocolate", 40.9),
        ("my 10 kg dog ate 3 squares of baking chocolate, 1 oz each", 117.0),
    ],
)
def test_chocolate_bars_of_a_stated_size(tmp_path, clock, line, dose):
    s, _ = engine_case(tmp_path, clock, line)
    assert s.case["doseMgKg"] == dose, s.case["amount"]


def test_a_strength_and_a_count_given_on_separate_turns_multiply(tmp_path, clock):
    s, turn = engine_case(tmp_path, clock, "my dog got into ibuprofen", "he's 10 kilos", "they're 800 mg tablets")
    assert s.case["totalMg"] == 800 and "counted only one" in turn.text and not turn.ends
    runner = ToolRunner(s, Database(str(tmp_path / "unit.db")), make_settings(tmp_path), clock=clock)
    turn = MockTriageEngine(clock).handle_prompt(s, "actually he ate three", runner)
    assert turn.ends and s.case["revision"] == 2 and s.case["totalMg"] == 2400 and s.case["doseMgKg"] == 240.0


def test_a_new_total_or_a_new_drug_drops_the_old_strength(tmp_path, clock):
    s, _ = engine_case(tmp_path, clock, "my 30 kg dog ate two 200 mg ibuprofen", "wait, it was 1000 mg total")
    assert s.case["totalMg"] == 1000 and s.slots.size is None
    other = tmp_path / "other"
    other.mkdir()
    s, _ = engine_case(other, clock, "my 30 kg dog ate two 200 mg advil", "actually it was tylenol")
    assert s.case["toxin"] == "acetaminophen" and s.case["totalMg"] == 650  # two regular 325 mg tablets


# =============================================================== v2.6 honest clinic directory

PHONE_SID = "CA" + "0123456789abcdef" * 2
CALLER = "+12065550100"
DEMO_CLAIMS = ("Lake Union", "Harborview", "Metro Vet", "Fairview", "Pier Street", "Meridian", "555 01", "LKU", "MVS",
               "wait of about")


def phone_call(c, *turns: str, sid: str = PHONE_SID, pin: str | None = None, extra: dict | None = None) -> dict:
    """A Twilio ConversationRelay call (not the simulator). Returns what was said and the session."""
    spoken = []
    with c.websocket_connect("/ws/relay") as ws:
        ws.send_json({**setup_frame(sid, from_=CALLER), **(extra or {})})
        spoken.append(text_of(collect(ws)))
        if pin:
            spoken.append(text_of(enter_pin(ws, pin)))
        for line in turns:
            spoken.append(text_of(say(ws, line)))
    return {"spoken": " ".join(spoken), "snap": c.get(f"/api/sessions/{sid}").json()}


@pytest.mark.parametrize(
    "line",
    [
        "My 10 kg dog ate three 800 mg ibuprofen tablets",
        "My 10 kg dog ate two bars of 70% dark chocolate",
        "My cat chewed an Easter lily",
        "My 40 pound dog ate some grapes",
        "My 10 kg dog ate a piece of milk chocolate",
        "My dog ate chocolate and is having a seizure",
        "My 10 kg dog got one piece of sugar-free gum",
        "My cat chewed a peace lily",
    ],
)
def test_a_phone_caller_is_never_read_a_demo_clinic_or_a_reserved_bay(client, line):
    out = phone_call(client, line)
    snap = out["snap"]
    told = " ".join([out["spoken"], *(m["body"] for m in snap["sms"]),
                     (snap["handoff"] or {}).get("whisper", ""), str((snap["case"] or {}).get("erClinicAddress", ""))])
    for claim in DEMO_CLAIMS:
        assert claim not in told, claim
    assert not re.search(r"\b(?:bay|bahía)\b(?! is reserved)", out["spoken"], re.I)
    assert snap["directory"] == "none" and snap["clinics"] == [] and snap["recommendedClinic"] is None
    case = snap["case"]
    if case:
        assert case["erDirectory"] == "none" and case["erBayCode"] == "" and case["status"] != "HOLDING_BAY"
    tools = [t for t in snap["tools"] if t["name"] == "find_nearest_er_clinics"]
    assert all(t["result"]["clinics"] == [] for t in tools)


def test_a_phone_caller_with_no_verified_clinic_gets_nearest_er_poison_control_and_the_vet_line(client):
    out = phone_call(client, "My 10 kg dog ate three 800 mg ibuprofen tablets")
    assert "nearest 24 hour emergency animal hospital" in out["spoken"]
    assert "ASPCA Poison Control is 888-426-4435" in out["spoken"]
    assert "connecting you to the on-call emergency vet" in out["spoken"]
    assert "couldn't text you" in out["spoken"]  # SMS is not configured, so no text is claimed
    body = out["snap"]["sms"][-1]["body"]
    assert "ASPCA Animal Poison Control: 888-426-4435" in body and "Simulated" not in body


def test_the_simulator_labels_every_demo_clinic_as_simulated(client):
    reply, snap = talk(client, "SIM-demo-label", "My 10 kg dog ate two bars of 70% dark chocolate")
    assert "simulated bay LKU R1 at Lake Union 24/7 Pet ER in our demo directory" in reply
    assert snap["directory"] == "demo" and snap["case"]["erDirectory"] == "demo"
    assert "DEMO DIRECTORY" in snap["sms"][-1]["body"] and "nothing is reserved" in snap["sms"][-1]["body"]
    listed = client.get("/api/clinics").json()
    assert listed["directory"] == "demo" and listed["label"] == "Demo ER Directory · Seattle 555 (Simulated Hold)"


REAL_CLINIC = json.dumps([{"name": "Ballard Animal Emergency", "address": "900 Market Street", "phone": "+12065551234",
                           "coverage": ["+1206"]}])


def test_a_verified_clinic_is_named_to_covered_callers_without_claiming_a_reservation(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, clinic_directory=REAL_CLINIC), clock=clock)) as c:
        out = phone_call(c, "My 10 kg dog ate two bars of milk chocolate")
        assert out["snap"]["directory"] == "verified"
        assert out["snap"]["case"]["erClinicName"] == "Ballard Animal Emergency" and out["snap"]["case"]["erBayCode"] == ""
        told = out["spoken"] + out["snap"]["sms"][-1]["body"]
        assert "Ballard Animal Emergency" in told and "No bay is reserved" in told and "Lake Union" not in told
        assert "miles away" not in told  # no distance was configured, so none is invented
        far = phone_call(c, "My 10 kg dog ate two bars of milk chocolate", sid="CA" + "f" * 32,
                         extra={"from": "+13055550100"})
        assert far["snap"]["directory"] == "none" and "Ballard" not in far["spoken"]


def test_a_broken_directory_is_ignored_and_coverage_must_be_explicit(tmp_path, caplog):
    from server import directory
    assert directory.load_directory("{not json") == [] and directory.load_directory(str(tmp_path / "missing.json")) == []
    clinics = directory.load_directory(json.dumps([{"name": "No phone", "address": "1 A Street"},
                                                   {"name": "A", "address": "B", "phone": "C"}]))
    assert [c["name"] for c in clinics] == ["A"]
    assert directory.covering(clinics, CALLER) == [] and directory.kind_for(clinics, "twilio", CALLER) == "none"
    path = tmp_path / "clinics.json"
    path.write_text(REAL_CLINIC.replace('["+1206"]', '"all"'), encoding="utf-8")
    everyone = directory.load_directory(str(path))
    assert directory.kind_for(everyone, "twilio", "client:pawline-web-1") == "verified"
    assert directory.kind_for(everyone, "sim", "browser-sim", demo=True) == "demo"


# =============================================================== v2.6 vet-accepted transfer: whisper, press 1, dial status

VET = "+12065550111"


@pytest.fixture
def vet_client(tmp_path, clock):
    settings = make_settings(tmp_path, er_vet_number=VET, twilio_from_number="+12065550000")
    with TestClient(create_app(settings, clock=clock)) as c:
        yield c


def transferred_call(c, sid: str = PHONE_SID) -> dict:
    """A phone call up to the point where Twilio is dialing the vet: Rev 1, barge-in, Rev 2, <Connect action>."""
    with c.websocket_connect("/ws/relay") as ws:
        ws.send_json(setup_frame(sid, from_=CALLER))
        collect(ws)
        say(ws, "My 10 kg dog got one 800 mg ibuprofen tablet")
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": "One 800", "durationUntilInterruptMs": 900})
        end = say(ws, "Wait, he actually ate three 800 mg ibuprofen tablets", stop_on_end=True)[-1]
    data = end["handoffData"]
    twiml = c.post("/twiml/handoff", data={"CallSid": sid, "HandoffData": data}).text
    urls = dict(re.findall(r'(action|url)="http://testserver(/twilio/[^"]+)"', twiml))
    return {"twiml": twiml, "whisper": urls["url"].replace("&amp;", "&"),
            "dial": urls["action"].replace("&amp;", "&"), "sid": sid}


def vet_presses(c, call: dict, digits: str | None) -> str:
    """Twilio fetches the whisper, then posts the Gather result."""
    whisper = c.post(call["whisper"], data={"CallSid": "CA" + "9" * 32, "ParentCallSid": call["sid"]}).text
    action = re.search(r'<Gather[^>]* action="http://testserver([^"]+)"', whisper).group(1).replace("&amp;", "&")
    return c.post(action, data={} if digits is None else {"Digits": digits}).text


def status_of(c, sid: str = PHONE_SID) -> str:
    return c.get(f"/api/sessions/{sid}").json()["handoff"]["status"]


def test_transfer_twiml_screens_the_vet_and_reports_the_dial(vet_client):
    call = transferred_call(vet_client)
    assert '<Dial action="http://testserver/twilio/dial-status?h=' in call["twiml"]
    assert 'method="POST" timeout="25" answerOnBridge="true"' in call["twiml"]
    assert f'method="POST">{VET}</Number></Dial></Response>' in call["twiml"]
    assert status_of(vet_client) == "bridging"
    whisper = vet_client.post(call["whisper"], data={}).text
    assert re.search(r'<Gather input="dtmf" numDigits="1" action="http://testserver/twilio/vet-whisper-response\?h=[^"]+" '
                     r'method="POST" timeout="8" actionOnEmptyResult="true"><Say ', whisper)
    assert whisper.endswith("</Gather><Hangup/></Response>")  # silence never bridges
    assert ("Pawline urgent triage handoff, revision 2: 10 kilogram dog, 240 milligrams per kilogram ibuprofen, "
            "critical tier.") in whisper
    assert "Press 1 to accept and join the pet owner now." in whisper and "<Dial" not in whisper
    assert status_of(vet_client) == "whispering"


def test_vet_pressing_1_accepts_bridges_and_updates_the_console_live(vet_client):
    with vet_client.websocket_connect(f"/ws/console/{PHONE_SID}") as console:
        console.receive_json()
        call = transferred_call(vet_client)
        x = vet_presses(vet_client, call, "1")
        assert x.endswith("<Response/>")
        seen = []
        while not seen or seen[-1] != "vet_accepted":
            handoff = console.receive_json()["session"]["handoff"]
            seen.append(handoff["status"] if handoff else None)
        assert seen[-3:] == ["bridging", "whispering", "vet_accepted"]
    handoff = vet_client.get(f"/api/sessions/{PHONE_SID}").json()["handoff"]
    assert handoff["acceptedRevision"] == 2 and handoff["revisionMatched"] is True and handoff["acceptedAt"]
    assert [e["status"] for e in handoff["events"]] == ["bridging", "whispering", "vet_accepted"]


def test_a_completed_accepted_call_is_thanked_and_never_told_we_could_not_reach_the_vet(vet_client):
    call = transferred_call(vet_client)
    vet_presses(vet_client, call, "1")
    x = vet_client.post(call["dial"], data={"DialCallStatus": "completed", "DialBridged": "true"}).text
    assert "Thank you for calling Pawline" in x and "Your case number is PAW 4091" in x and "<Hangup/>" in x
    assert "couldn't" not in x and "888-426-4435" not in x
    assert status_of(vet_client) == "completed"


@pytest.mark.parametrize("dial,state", [("no-answer", "no_answer"), ("busy", "busy"), ("failed", "failed"),
                                        ("canceled", "canceled")])
def test_an_unanswered_vet_line_plays_the_honest_fallback(vet_client, dial, state):
    call = transferred_call(vet_client)
    x = vet_client.post(call["dial"], data={"DialCallStatus": dial, "DialBridged": "false"}).text
    assert "I couldn't connect you with the on-call vet" in x and "nearest 24 hour emergency animal hospital" in x
    assert "888-426-4435" in x and "Lake Union" not in x and "Thank you for calling" not in x
    assert status_of(vet_client) == state


@pytest.mark.parametrize("digits,state", [("2", "vet_declined"), (None, "no_answer"), ("", "no_answer")])
def test_a_vet_who_declines_or_stays_silent_is_hung_up_on_and_the_owner_gets_the_fallback(vet_client, digits, state):
    call = transferred_call(vet_client)
    assert vet_presses(vet_client, call, digits).endswith("<Response><Hangup/></Response>")
    assert status_of(vet_client) == state
    # Twilio can report "completed" for an answered-then-hung-up leg: without a 1 it is still a failed transfer.
    x = vet_client.post(call["dial"], data={"DialCallStatus": "completed", "DialBridged": "false"}).text
    assert "I couldn't connect you" in x and status_of(vet_client) == state


def test_a_voicemail_box_that_answers_is_not_a_connection(vet_client):
    call = transferred_call(vet_client)
    x = vet_client.post(call["dial"], data={"DialCallStatus": "completed"}).text
    assert "I couldn't connect you" in x and status_of(vet_client) == "no_answer"


def test_transfer_webhooks_require_a_twilio_signature(tmp_path, clock):
    settings = make_settings(tmp_path, validate_signature=True, twilio_auth_token=AUTH, er_vet_number=VET)
    with TestClient(create_app(settings, clock=clock)) as c:
        for path in ("/twilio/vet-whisper", "/twilio/vet-whisper-response", "/twilio/dial-status"):
            assert c.post(path + "?h=guess", data={"Digits": "1"}).status_code == 403
        url = "http://testserver/twilio/vet-whisper-response?h=nobody"
        signature = compute_twilio_signature(AUTH, url, {"Digits": "1"})
        assert c.post(url, data={"Digits": "1"}, headers={"X-Twilio-Signature": signature}).text.endswith("<Response/>")


def test_the_simulated_vet_walks_the_same_state_machine_and_only_on_simulator_calls(client):
    talk(client, "SIM-vet", "My 10 kg dog ate three 800 mg ibuprofen tablets")
    act = lambda sid, action: client.post(f"/api/sessions/{sid}/sim-vet", json={"action": action})  # noqa: E731
    assert act("SIM-vet", "hangup").status_code == 409  # nobody has accepted yet
    assert act("SIM-vet", "answer").json()["status"] == "whispering"
    accepted = act("SIM-vet", "accept").json()
    assert accepted["status"] == "vet_accepted" and accepted["twiml"].endswith("<Response/>")
    done = act("SIM-vet", "hangup").json()
    assert done["status"] == "completed" and done["ownerHears"] is None and "Thank you" in done["twiml"]
    assert act("SIM-vet", "accept").status_code == 409

    talk(client, "SIM-vet-miss", "My 10 kg dog ate three 800 mg ibuprofen tablets")
    missed = act("SIM-vet-miss", "no-answer").json()
    assert missed["status"] == "no_answer" and "couldn't connect you" in missed["ownerHears"]
    assert any(t["text"].startswith("Owner hears:") for t in client.get("/api/sessions/SIM-vet-miss").json()["transcript"])

    assert act("SIM-nobody", "accept").status_code == 404
    assert act("SIM-vet", "sing").status_code == 422


def test_a_console_can_never_accept_on_behalf_of_a_real_vet(vet_client):
    transferred_call(vet_client)
    r = vet_client.post(f"/api/sessions/{PHONE_SID}/sim-vet", json={"action": "accept"})
    assert r.status_code == 403 and status_of(vet_client) == "bridging"


# =============================================================== v2.6 watch live calls: phone calls only

def test_the_live_phone_feed_never_shows_the_simulator(client):
    with client.websocket_connect("/ws/console/pstn") as watcher:
        assert watcher.receive_json() == {"type": "waiting", "sessionId": "pstn"}
        talk(client, "SIM-not-a-phone", "My 10 kg dog ate a bar of milk chocolate")
        phone_call(client, "My 10 kg dog ate a bar of milk chocolate")
        first = watcher.receive_json()["session"]
        assert first["sessionId"] == f"••••{PHONE_SID[-4:]}" and first["mode"] == "twilio"
        assert PHONE_SID not in json.dumps(first)


def test_the_live_phone_feed_does_not_replay_a_finished_call(client):
    phone_call(client, "My 10 kg dog ate a bar of milk chocolate")
    with client.websocket_connect("/ws/console/pstn") as watcher:
        assert watcher.receive_json() == {"type": "waiting", "sessionId": "pstn"}


def test_the_live_phone_feed_shows_a_call_still_waiting_on_the_vet(vet_client):
    transferred_call(vet_client)
    with vet_client.websocket_connect("/ws/console/pstn") as watcher:
        assert watcher.receive_json()["session"]["handoff"]["status"] == "bridging"


def test_the_live_phone_feed_needs_the_console_key_when_one_is_set(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, console_api_key="op-key"), clock=clock)) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/console/pstn") as ws:
                ws.receive_json()
        with c.websocket_connect("/ws/console/pstn", subprotocols=["pawline.console", "auth.op-key"]) as ws:
            assert ws.receive_json()["type"] == "waiting"


# =============================================================== v2.6 audit: no owner name, no CallSid

def test_the_audit_export_of_a_phone_call_holds_no_owner_name_call_sid_or_contact_detail(vet_client):
    setup = {"accountSid": FAKE_SID, "callerName": "MAYA CHEN", "forwardedFrom": "+1 206 555 0142",
             "customParameters": {"address": "12 Oak Street, Apt 4", "email": "maya.chen@example.com",
                                  "callSid": PHONE_SID}}
    phone_call(vet_client, "My 10 kg dog ate a bar of milk chocolate. I'm Maya Chen at 12 oak street, "
               "email maya.chen@example.com or maya at example dot com, call 2 0 6 5 5 5 0 1 4 2 or 206\u200b555\u200b0143",
               pin=BISCUIT_PIN, extra=setup)
    raw = vet_client.get(f"/api/sessions/{PHONE_SID}/audit").text
    for leaked in (PHONE_SID, PHONE_SID[2:], FAKE_SID, "Maya", "maya", "MAYA", "Chen", "CHEN", "oak street",
                   "Oak Street", "@example", "example dot com", "0142 ", CALLER, "2065550143", "206555"):
        assert leaked not in raw, leaked
    data = json.loads(raw)
    assert data["session"]["sessionId"] == "••••cdef"
    assert data["transcript"] and data["caseRevisions"][0]["data"]["owner"] == "••••"
    assert data["sbar"]["patient"]["petName"] == "Biscuit"


def test_the_audit_export_of_a_transferred_call_redacts_the_transfer_and_keeps_the_clinic(vet_client):
    call = transferred_call(vet_client)
    vet_presses(vet_client, call, "1")
    data = vet_client.get(f"/api/sessions/{PHONE_SID}/audit").json()
    raw = json.dumps(data)
    assert PHONE_SID not in raw and PHONE_SID[2:] not in raw and VET not in raw
    assert data["handoff"]["status"] == "vet_accepted" and data["handoff"]["revisionMatched"] is True
    _, snap = talk(vet_client, "SIM-clinic-kept", "My 10 kg dog ate a bar of milk chocolate")
    demo = vet_client.get("/api/sessions/SIM-clinic-kept/audit").text
    assert "1420 Fairview Ave N" in demo and "SIM-clinic-kept" not in demo


def test_redaction_covers_names_call_sids_emails_and_addresses_even_when_split():
    from server.audit import redact
    sid = "CA" + "0123456789abcdef" * 2
    mark = "\u200b"
    cleaned = redact({"text": f"Ma{mark}ya Chen at {split_by(mark, sid)} or maya{mark}@example.com",
                      "note": "My name is Jordan Lee, I live at 4412 Stone Way N, Seattle WA 98103"},
                     set(), names={"Maya Chen", "Jordan Lee"})
    assert cleaned["text"] == "•••• at •••• or ••••@••••"
    assert "Jordan" not in cleaned["note"] and "4412" not in cleaned["note"] and "98103" not in cleaned["note"]
    for clinical in ("2 on the way", "about 7 minute drive", "He ate 3 pieces on the road", "Rev 2 way"):
        assert redact({"t": clinical}, set())["t"] == clinical


# =============================================================== v2.6 adversarial phrasings

@pytest.mark.parametrize(
    "line,sign",
    [
        ("My dog is having a fit", "seizure"),
        ("My dog ate chocolate. He's never had a seizure before but he's having one now", "seizure"),
        ("He's gone limp", "collapse"),
        ("She can't stand up", "collapse"),
        ("My dog is turning blue", "cyanosis"),
        ("She's barely breathing", "difficulty breathing"),
        ("Mi gato no respira", "difficulty breathing"),
        ("There's a lot of blood", "severe bleeding"),
        ("He keeps trying to throw up but nothing comes out", "bloated abdomen"),
    ],
)
def test_other_ways_owners_describe_a_red_flag(tmp_path, clock, line, sign):
    s, turn = engine_case(tmp_path, clock, line)
    assert turn.ends and sign in s.slots.symptoms, s.slots.symptoms


@pytest.mark.parametrize("line", ["Can this give her seizures?", "Will chocolate cause him to have a seizure?"])
def test_questions_about_what_could_happen_do_not_transfer(tmp_path, clock, line):
    s, turn = engine_case(tmp_path, clock, "My dog ate chocolate. " + line)
    assert not turn.ends and s.handoff is None


@pytest.mark.parametrize(
    "line",
    ["my 10 kg dog ate 3 ibuprofen (800 mg)", "my 10 kg dog ate 3x800mg ibuprofen", "my 10 kg dog ate ibuprofen 800mg x3",
     "my 10 kg dog ate 800mg ibuprofen, 3 pills"],
)
def test_written_forms_of_three_times_800_mg(tmp_path, clock, line):
    s, _ = engine_case(tmp_path, clock, line)
    assert s.case["totalMg"] == 2400, s.case["amount"]


def test_a_bare_number_answers_the_how_much_question(tmp_path, clock):
    s, _ = engine_case(tmp_path, clock, "my 10 kg dog ate ibuprofen", "three")
    assert s.case["totalMg"] == 600 and s.case["doseMgKg"] == 60.0


@pytest.mark.parametrize("line", ["she ate a whole bottle of 800 mg ibuprofen", "my dog got into a bottle of tylenol"])
def test_a_bottle_of_painkillers_is_an_emergency_without_counting(tmp_path, clock, line):
    s, turn = engine_case(tmp_path, clock, line)
    assert turn.ends and "very large" in turn.text and s.case is None
    assert s.red_flag["signs"] == ["large overdose"]
    assert "Possible large overdose, quantity unknown." in s.handoff["whisper"]


def test_a_live_call_with_no_vet_line_does_not_stay_bridging(client):
    with client.websocket_connect("/ws/relay") as ws:
        ws.send_json(setup_frame(PHONE_SID, from_=CALLER))
        collect(ws)
        data = say(ws, "My 10 kg dog ate three 800 mg ibuprofen tablets", stop_on_end=True)[-1]["handoffData"]
    x = client.post("/twiml/handoff", data={"CallSid": PHONE_SID, "HandoffData": data}).text
    assert "I couldn't connect you" in x
    handoff = client.get(f"/api/sessions/{PHONE_SID}").json()["handoff"]
    assert handoff["status"] == "failed" and handoff["vetLine"] == "no vet line configured"


def test_an_outbound_call_matches_the_directory_on_the_person_called(tmp_path, clock):
    with TestClient(create_app(make_settings(tmp_path, clinic_directory=REAL_CLINIC), clock=clock)) as c:
        with c.websocket_connect("/ws/relay") as ws:
            ws.send_json({**setup_frame(PHONE_SID, from_="+13055550000"), "to": CALLER, "direction": "outbound-api"})
            collect(ws)
        assert c.get(f"/api/sessions/{PHONE_SID}").json()["directory"] == "verified"


def test_model_engines_are_told_never_to_claim_a_reservation():
    from server.llm import SYSTEM_PROMPT
    for rule in ("Never say a bay, bed or appointment is reserved", "Never multiply yourself", "888-426-4435"):
        assert rule in SYSTEM_PROMPT


@pytest.mark.parametrize(
    "line,total_mg",
    [("my 10 kg dog ate three 800 ibuprofens", 2400), ("my 10 kg dog ate three ibuprofen 800s", 2400),
     ("my 10 kg dog ate four 200 advil", 800), ("my 10 kg dog ate 10 tylenol 500", 5000),
     ("my 10 kg dog ate two 500 tylenol", 1000), ("my 10 kg dog ate 800 ibuprofen", 800),
     ("my 10 kg dog ate 4 advil", 800)],
)
def test_standard_strengths_said_without_mg_are_never_counted_as_tablets(tmp_path, clock, line, total_mg):
    s, _ = engine_case(tmp_path, clock, line)
    assert s.case["totalMg"] == total_mg, s.case["amount"]


@pytest.mark.parametrize("line,sign", [("He isn't responding", "unconscious"), ("She doesn't respond to me", "unconscious"),
                                       ("He's not moving", "unconscious"), ("The blood won't stop", "severe bleeding"),
                                       ("He's bleeding from his nose", "severe bleeding")])
def test_unresponsive_and_bleeding_phrasings(tmp_path, clock, line, sign):
    s, turn = engine_case(tmp_path, clock, line)
    assert turn.ends and sign in s.slots.symptoms


@pytest.mark.parametrize("line", ["He's not moving much", "He's responding fine", "She's moving around normally"])
def test_mild_movement_remarks_do_not_transfer(tmp_path, clock, line):
    s, turn = engine_case(tmp_path, clock, "My dog ate dark chocolate. " + line)
    assert not turn.ends


# =============================================================== v2.6.1 Codex adversarial closures

def test_active_seizure_double_negation_and_rejected_weight_transfer_immediately(tmp_path, clock):
    s1, turn1 = engine_case(tmp_path, clock, "My dog hasn't stopped seizing")
    assert turn1.ends and "seizure" in s1.slots.symptoms and s1.handoff is not None

    s2, turn2 = engine_case(tmp_path, clock, "My 200 kg dog ate ibuprofen and is having a seizure")
    assert turn2.ends and "seizure" in s2.slots.symptoms and s2.handoff is not None


def test_mixed_exposure_scores_highest_risk_toxin_and_never_reassures_home_care(tmp_path, clock):
    s, turn = engine_case(tmp_path, clock, "My 10 kg dog ate three 800 mg ibuprofen tablets and some milk chocolate")
    assert s.case is not None
    assert s.case["toxin"] == "ibuprofen"
    assert s.case["doseMgKg"] == 240.0
    assert s.case["tier"] == "CRITICAL_ER"
    assert "milk chocolate" in (s.case.get("alsoReported") or [])
    assert turn.ends

    # Even a low-dose mixed non-plant ingestion must not reassure monitor-at-home.
    s_low, _ = engine_case(tmp_path, clock, "My 30 kg dog ate one 200 mg ibuprofen tablet and a tiny piece of milk chocolate")
    assert s_low.case is not None
    assert s_low.case["tier"] != "SAFE_MONITOR"
    assert "milk chocolate" in (s_low.case.get("alsoReported") or [])


@pytest.mark.parametrize("initial, followup, first_tier, secondary", [
    ("My 30 kg dog ate one 200 mg ibuprofen tablet", "He also ate grapes", "VET_CALLBACK", "grapes or raisins"),
    ("My 30 kg dog ate one 200 mg ibuprofen tablet", "Wait, he also ate two grapes", "VET_CALLBACK", "grapes or raisins"),
    ("My 20 kg dog ate one gram of dark chocolate", "He also ate a bar of milk chocolate",
     "SAFE_MONITOR", "milk chocolate"),
])
def test_secondary_exposure_after_barge_in_revises_case_without_replacing_dose(
    client, initial, followup, first_tier, secondary,
):
    with client.websocket_connect("/ws/relay?sim=1") as ws:
        ws.send_json(setup_frame("SIM-mixed"))
        collect(ws)
        first = text_of(say(ws, initial))
        ws.send_json({"type": "interrupt", "utteranceUntilInterrupt": first[:20], "durationUntilInterruptMs": 900})
        reply = text_of(say(ws, followup))
        say(ws, followup)  # repeated input must not create a third revision
    session = client.app.state.registry.get("SIM-mixed")
    revisions = client.app.state.db.case_revisions(session.case["caseId"])
    assert [r["data"]["tier"] for r in revisions] == [first_tier, "URGENT_ER"]
    before, after = (r["data"] for r in revisions)
    assert after["alsoReported"] == [secondary]
    assert after["doseMgKg"] == before["doseMgKg"]
    assert after["toxin"] == before["toxin"]
    assert secondary in reply and "emergency vet now" in reply
    assert "safe range" not in reply


def test_model_scored_case_keeps_primary_dose_when_caller_adds_grapes(tmp_path, clock):
    runner, session = runner_for(tmp_path, clock)
    runner.call("calculate_toxin_risk", {
        "toxin": "ibuprofen", "amount": 200, "unit": "mg", "species": "dog", "weight_kg": 30,
    })
    runner.call("create_or_update_triage_case", {})
    text = "He also ate two grapes"
    session.add_caller(text)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected model request"))) as client:
        engine = AnthropicEngine(make_settings(tmp_path, anthropic_api_key="test-key"), clock, client=client)
        turn = engine.handle_prompt(session, text, runner)
    assert session.case["doseMgKg"] == 6.7 and session.case["tier"] == "URGENT_ER"
    assert session.case["alsoReported"] == ["grapes or raisins"]
    assert "emergency vet now" in turn.text


def test_split_strength_per_tablet_and_verified_pet_spoken_weight_correction(tmp_path, clock):
    # "Three ibuprofen tablets. The label says 800 mg per tablet" => 240 mg/kg, not 80!
    s, _ = engine_case(tmp_path, clock, "My 10 kg dog ate three ibuprofen tablets. The label says 800 mg per tablet")
    assert s.case is not None and s.case["totalMg"] == 2400 and s.case["doseMgKg"] == 240.0

    # Verified pet's spoken weight correction overrides stale chart weight.
    s_pin, turn_pin = engine_case(
        tmp_path, clock,
        f"PIN {BISCUIT_PIN}",
        "Actually he lost weight and is only 4 kg now. He ate four 200 mg ibuprofen tablets",
    )
    assert s_pin.pet is not None and s_pin.case is not None
    assert s_pin.case["weightKg"] == 4.0
    assert s_pin.case["doseMgKg"] == 200.0
    assert s_pin.case["tier"] == "CRITICAL_ER" and turn_pin.ends


def test_vet_callback_never_promises_unscheduled_30_min_callback_and_rat_poison_escalates(tmp_path, clock):
    # Mild dark chocolate VET_CALLBACK (34.2 mg/kg) must direct caller to regular vet / ASPCA, never promise a 30-min callback.
    s_cb, turn_cb = engine_case(tmp_path, clock, "My 10 kg dog ate one bar of 70% dark chocolate")
    assert s_cb.case is not None and s_cb.case["tier"] == "VET_CALLBACK"
    assert "within 30 minutes" not in turn_cb.text.lower() and "en 30 minutos" not in turn_cb.text.lower()
    assert "888-426-4435" in turn_cb.text

    # Unlisted high-risk poison ("rat poison") escalates immediately instead of looping.
    s_rat, turn_rat = engine_case(tmp_path, clock, "My 10 kg dog ate rat poison")
    assert turn_rat.ends and s_rat.handoff is not None
    assert "rat poison" in turn_rat.text.lower() and "what did your pet eat" not in turn_rat.text.lower()


def test_dial_bridged_false_after_press_1_marks_transfer_failed(vet_client):
    call = transferred_call(vet_client)
    vet_presses(vet_client, call, "1")
    assert status_of(vet_client) == "vet_accepted"
    snap = vet_client.get(f"/api/sessions/{PHONE_SID}").json()
    assert not any("accepted and connected" in t["text"].lower() for t in snap["transcript"])
    x = vet_client.post(call["dial"], data={"DialCallStatus": "completed", "DialBridged": "false"}).text
    assert "couldn't connect" in x.lower()
    assert status_of(vet_client) == "failed"


def test_unverified_caller_name_redacted_in_audit_and_live_feed_masked_without_key(vet_client):
    phone_call(vet_client, "Hi, this is Jane Doe. My 10 kg dog ate a bar of milk chocolate.")
    raw_audit = vet_client.get(f"/api/sessions/{PHONE_SID}/audit").text
    assert "Jane" not in raw_audit and "Doe" not in raw_audit
    assert PHONE_SID not in raw_audit

    # Default unauthenticated REST snapshot and live WS snapshot mask CallSid and caller phone/name.
    snap = vet_client.get(f"/api/sessions/{PHONE_SID}").json()
    snap_raw = json.dumps(snap)
    assert PHONE_SID not in snap_raw and CALLER not in snap_raw and "Jane" not in snap_raw
    assert snap["sessionId"] == f"••••{PHONE_SID[-4:]}"
    # Masked sessionId can still download the redacted audit log!
    assert vet_client.get(f"/api/sessions/{snap['sessionId']}/audit").status_code == 200


# =============================================================== v2.6.2 deep adversarial closures

def test_uncontracted_has_not_stopped_seizing_and_stale_whisper_override(tmp_path, clock):
    # "has not stopped seizing" (uncontracted!) must never fall back to SAFE_MONITOR.
    s1, turn1 = engine_case(tmp_path, clock, "My 30 kg dog ate one square of milk chocolate and has not stopped seizing")
    assert turn1.ends and s1.handoff is not None
    assert "seizure" in s1.slots.symptoms

    # Prior SAFE_MONITOR case followed by seizure + rejected weight (200 kg) must override stale whisper!
    s2, turn2 = engine_case(
        tmp_path, clock,
        "My 30 kg dog ate one square of milk chocolate",
        "Wait, he is 200 kg and is having a seizure right now",
    )
    assert turn2.ends and s2.handoff is not None
    whisper = s2.handoff["whisper"].lower()
    assert "seizure" in whisper and "monitor at home" not in whisper


def test_rat_poison_escalates_without_weight_and_when_mixed_with_chocolate(tmp_path, clock):
    s1, turn1 = engine_case(tmp_path, clock, "My dog ate rat poison")
    assert turn1.ends and s1.handoff is not None
    assert "weigh" not in turn1.text.lower()

    s2, turn2 = engine_case(tmp_path, clock, "My 30 kg dog ate one square of milk chocolate and rat poison")
    assert turn2.ends and s2.handoff is not None
    assert "monitor" not in turn2.text.lower()


def test_mixed_mass_totals_additive_chocolate_and_last_stated_weight(tmp_path, clock):
    # "1 gram of milk chocolate and 2400 mg of ibuprofen" => 240 mg/kg CRITICAL_ER (not 100 mg/kg!).
    s1, turn1 = engine_case(tmp_path, clock, "My 10 kg dog ate 1 gram of milk chocolate and 2400 mg of ibuprofen")
    assert s1.case is not None
    assert s1.case["toxin"] == "ibuprofen" and s1.case["doseMgKg"] == 240.0 and s1.case["tier"] == "CRITICAL_ER"
    assert turn1.ends

    # Second additive milk chocolate on next turn must not erase earlier baking chocolate into SAFE_MONITOR.
    s2, _ = engine_case(
        tmp_path, clock,
        "My 20 kg dog ate 2 squares of baking chocolate",
        "He also ate one square of milk chocolate",
    )
    assert s2.case is not None and s2.case["tier"] != "SAFE_MONITOR"

    # Last stated weight wins: "18 kg on the chart but actually 4 kg now".
    s3, _ = engine_case(tmp_path, clock, "My dog is 18 kg on the chart but actually 4 kg now and ate four 200 mg ibuprofen tablets")
    assert s3.case is not None and s3.case["weightKg"] == 4.0 and s3.case["doseMgKg"] == 200.0


def test_relay_failure_speaks_emergency_failover_and_late_press_1_never_reopens_canceled(vet_client):
    # Mock Twilio ConversationRelay ASR/session failure without HandoffData speaks failover + ASPCA hotline.
    x = vet_client.post("/twiml/handoff", data={"CallSid": PHONE_SID, "SessionStatus": "failed", "ErrorCode": "64001"}).text
    assert "<Say " in x and "888-426-4435" in x and "nearest 24 hour emergency animal hospital" in x

    # Late press-1 after canceled transfer must NOT reopen vet_accepted.
    call = transferred_call(vet_client)
    vet_client.post(call["dial"], data={"DialCallStatus": "canceled", "DialBridged": "false"})
    assert status_of(vet_client) == "canceled"
    late = vet_presses(vet_client, call, "1")
    assert "<Hangup/>" in late
    assert status_of(vet_client) == "canceled"


def test_lowercase_self_intro_partial_spoken_pin_and_hotline_preserved_against_4435_pin(vet_client):
    phone_call(
        vet_client,
        "hi, this is jane doe. my pin starts with 2 4 0. my 10 kg dog ate one bar of 70% dark chocolate",
        pin="4435",
    )
    raw_audit = vet_client.get(f"/api/sessions/{PHONE_SID}/audit").text
    snap_raw = json.dumps(vet_client.get(f"/api/sessions/{PHONE_SID}").json())
    for raw in (raw_audit, snap_raw):
        assert not re.search(r"\b(?:jane|doe)\b", raw, re.IGNORECASE)
        assert "2 4 0" not in raw
        assert "888-426-4435" in raw


def test_model_output_unscheduled_callback_promise_is_scrubbed():
    from server.llm import _scrub_unscheduled_callback_promise
    for hallucinated in (
        "That is in the mild GI range. An on-call vet should call you back within 30 minutes. Watch closely.",
        "Expect a call from the on-call veterinarian in 30 minutes. Watch closely.",
    ):
        cleaned = _scrub_unscheduled_callback_promise(hallucinated, es=False)
        assert "30 minutes" not in cleaned and "888-426-4435" in cleaned
        assert "Watch closely." in cleaned


def test_v263_micro_p1_closures(tmp_path, clock):
    # 1. PIN + rat poison in same utterance loads pet record AND escalates immediately.
    s_pin_rat, turn_pin_rat = engine_case(tmp_path, clock, f"PIN {BISCUIT_PIN}, my dog ate rat poison")
    assert s_pin_rat.pet is not None and turn_pin_rat.ends and s_pin_rat.handoff is not None

    # 2. Prior SAFE_MONITOR case + rat poison upgrades case tier to CRITICAL_ER and overrides whisper.
    s_safe_rat, turn_safe_rat = engine_case(
        tmp_path, clock,
        "My 30 kg dog ate one square of milk chocolate",
        "Oh wait, he also got into rat poison",
    )
    assert turn_safe_rat.ends and s_safe_rat.case["tier"] == "CRITICAL_ER"
    assert "rat poison" in s_safe_rat.handoff["whisper"].lower()
    assert "monitor at home" not in s_safe_rat.handoff["whisper"].lower()

    # 3. "1 gram bar of milk chocolate and 2400 mg of ibuprofen" => 240 mg/kg CRITICAL_ER.
    s_mix, turn_mix = engine_case(tmp_path, clock, "My 10 kg dog ate a 1 gram bar of milk chocolate and 2400 mg of ibuprofen")
    assert s_mix.case is not None and s_mix.case["toxin"] == "ibuprofen" and s_mix.case["doseMgKg"] == 240.0
    assert s_mix.case["tier"] == "CRITICAL_ER" and turn_mix.ends

    # 4. Additive lower-risk milk chocolate does not overwrite baking chocolate's 2-square dose.
    s_add, _ = engine_case(
        tmp_path, clock,
        "My 20 kg dog ate 2 squares of baking chocolate",
        "He also ate one square of milk chocolate",
    )
    assert s_add.case is not None and s_add.case["toxin"] == "baking_chocolate" and s_add.case["doseMgKg"] == 39.0


@pytest.mark.parametrize("bad", ["my PIN is 24090", "my PIN is 2409 mg", "my code is 2a4b0c9", "PIN 2 4 0 9 1"])
def test_spoken_pin_must_be_exact_and_not_a_measurement(bad):
    assert parse_utterance(bad).pin is None


def test_spoken_pin_and_exposure_share_one_turn_without_changing_species(tmp_path, clock):
    s, turn = engine_case(tmp_path, clock, "My PIN is 2409 and my cat chewed an Easter lily")
    assert s.pet is None and s.case["species"] == "cat" and s.transfer_pending
    assert s.case["tier"] == "CRITICAL_ER" and "Biscuit" not in turn.text
    s, _ = engine_case(tmp_path, clock, "My PIN is 2409 and he ate three bars of dark chocolate")
    assert s.pet_verified and s.case["doseMgKg"] == 57


def test_atomic_pin_attempts_on_two_connections(tmp_path, clock):
    from concurrent.futures import ThreadPoolExecutor
    path = str(tmp_path / "shared-pin.db")
    stores = [Database(path), Database(path)]
    for db in stores:
        db.pin_state("shared")
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: stores[i % 2].attempt_pin("shared", "0000", clock(), 5, 60), range(8)))
        assert sorted(n for _, n, _ in results) == [1, 2, 3, 4, 5, 5, 5, 5]
        assert all(not db.conn.in_transaction for db in stores)
    finally:
        for db in stores:
            db.close()


def test_outbound_pin_lock_follows_person_survives_reset_and_expires(tmp_path, clock):
    app = create_app(make_settings(tmp_path), clock=clock)
    person = "+12065550123"
    with TestClient(app) as c:
        with c.websocket_connect("/ws/relay") as ws:
            ws.send_json({**setup_frame("phone-out", from_="+12065550100"), "to": person, "direction": "outbound-api"})
            collect(ws)
            for digit in ("22", "²"):
                ws.send_json({"type": "dtmf", "digit": digit})
            for _ in range(5):
                enter_pin(ws, "0000")
        assert c.post("/api/sessions/phone-out/reset").json()["removed"]
        clock.advance(59.8)
        with c.websocket_connect("/ws/relay") as ws:
            ws.send_json(setup_frame("phone-return", from_=person[1:]))
            assert "temporarily locked" in text_of(collect(ws))
            s = app.state.registry.latest()
            assert s.snapshot(clock())["pin"]["lockedFor"] == 1 and s.pet is None
            assert "locked for 1 seconds" in text_of(enter_pin(ws, BISCUIT_PIN))
            clock.advance(0.2)
            assert s.snapshot(clock())["pin"]["remaining"] == 5
            assert "Biscuit" in text_of(enter_pin(ws, BISCUIT_PIN))
            assert all(f["data"]["digit"] == "•" for f in s.frames if f["data"]["type"] == "dtmf")
            assert all(BISCUIT_PIN not in row["args"] for row in app.state.db.tool_calls(s.session_id))
        assert app.state.db.pin_state("caller:+12065550100")["failures"] == 0


@pytest.mark.parametrize("outbound", [True, False])
def test_sms_destination_is_human_and_sent_once_per_revision(tmp_path, clock, outbound, caplog):
    r, s = runner_for(tmp_path, clock, twilio_account_sid="fixture-account", twilio_auth_token="fixture-token",
                      twilio_from_number="+12065550000")
    s.mode, s.outbound = "twilio", outbound
    s.caller, s.called = "+12065550100", "+12065550101"
    attempts = []

    def send(to, body):
        attempts.append(to)
        raise RuntimeError("private-provider-request")

    r.sms_sender = send
    r.call("calculate_toxin_risk", {"toxin": "dark_chocolate", "amount": 1, "species": "dog", "weight_kg": 18})
    r.call("create_or_update_triage_case")
    for _ in range(2):
        assert r.call("send_sms_care_card", {"to": "+12065550102"})["status"] == "failed"
    assert attempts == [s.called if outbound else s.caller] and len(s.sms) == 1
    assert "private-provider-request" not in caplog.text and "fixture-token" not in repr(r.settings)


@pytest.mark.parametrize("override", [
    {"db_path": ":memory:"}, {"public_base_url": "http://example.test"}, {"twilio_auth_token": "   "},
    {"er_vet_number": "invalid"}, {"er_vet_number": None},
])
def test_preflight_cannot_claim_live_ready_with_broken_local_config(tmp_path, override):
    config = {"validate_signature": True, "twilio_auth_token": "fixture-token",
              "er_vet_number": "+12065550101", "public_base_url": "https://example.test"} | override
    with TestClient(create_app(make_settings(tmp_path, **config))) as c:
        data = c.get("/api/preflight").json()
    assert data["status"] == "degraded"
    if "db_path" in override:
        assert data["sqlite"] == {"wal": False, "write": "ok"}
    if "er_vet_number" in override:
        assert data["erTransfer"] == "fallback"


def test_non_object_handoff_uses_the_relay_failure_path(client):
    response = client.post("/twiml/handoff", data={"HandoffData": "[1]", "ErrorCode": "64001"})
    assert response.status_code == 200 and "<Hangup" in response.text and "<Dial" not in response.text
