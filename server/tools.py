"""The six audited agent tools.

Every call is timed, persisted to ``tool_calls`` in SQLite and mirrored into the
live console feed. Tools are deterministic; the LLM only chooses arguments.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

from . import toxicology as tx
from .config import Settings
from .db import Database
from .session import CallSession

log = logging.getLogger("pawline.tools")

PIN_MAX_FAILURES = 5
PIN_LOCKOUT_SECONDS = 60

DIFF_FIELDS = ["doseMgKg", "tier", "erBayPriority", "erBayCode", "toxinName", "amount", "totalMg", "symptoms", "erClinicName",
               "minutesReported", "petName", "weightKg", "alsoReported"]

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "lookup_pet_record",
        "description": "Verify a caller's 4-digit clinic PIN and load the pet record (species, weight, allergies). "
        "Locked for 60 s after 5 failed attempts.",
        "parameters": {
            "type": "object",
            "properties": {"pin": {"type": "string", "description": "Exactly 4 digits"}},
            "required": ["pin"],
        },
    },
    {
        "name": "calculate_toxin_risk",
        "description": "Deterministic mg/kg dose maths and triage tier for a pet toxin exposure. Always call this "
        "before giving any dose-related advice. Species/weight default to the verified pet. 'lilies' means true lilies "
        "only (Lilium, daylily); peace, calla and Peruvian lilies and lily of the valley have their own keys.",
        "parameters": {
            "type": "object",
            "properties": {
                "toxin": {"type": "string", "enum": sorted(tx.TOXINS)},
                "amount": {"type": "number", "description": "Quantity in the given unit, e.g. 0.5 for half a bar. "
                           "Use 0 for a plant exposure with nothing to count (pollen, vase water)."},
                "exposure_parts": {"type": "array", "items": {"type": "string",
                                   "enum": ["petal", "leaf", "flower", "pollen", "vase water"]},
                                   "description": "Plants only: every route the pet had."},
                "unit": {"type": "string", "description": "bar, oz, g, square, piece, tsp, tablet, extra_strength, grape, raisin, handful, leaf, flower, petal, pollen, mg"},
                "species": {"type": "string", "enum": ["dog", "cat"]},
                "weight_kg": {"type": "number"},
                "weight_lb": {"type": "number"},
                "minutes_since_ingestion": {"type": "number"},
                "symptoms": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["toxin", "amount"],
        },
    },
    {
        "name": "find_nearest_er_clinics",
        "description": "Return the three nearest 24/7 veterinary ERs with live wait times and capabilities.",
        "parameters": {
            "type": "object",
            "properties": {
                "needs_dialysis": {"type": "boolean"},
                "needs_oxygen": {"type": "boolean"},
            },
        },
    },
    {
        "name": "create_or_update_triage_case",
        "description": "Open the triage case (Rev 1) holding an ER intake bay, or amend it with a new revision "
        "and field-by-field diff after the caller corrects information.",
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
        },
    },
    {
        "name": "send_sms_care_card",
        "description": "Text the caller a care card: case ID, exact mg/kg summary for the ER triage nurse, clinic "
        "address and what NOT to do en route.",
        "parameters": {"type": "object", "properties": {"to": {"type": "string"}}},
    },
    {
        "name": "escalate_er_vet_handoff",
        "description": "Warm-transfer the caller to the on-call ER veterinarian with a private whisper briefing. "
        "Use for CRITICAL_ER, seizures, collapse, tremors/shaking or any true-lily exposure in a cat.",
        "parameters": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
        },
    },
]


class ToolError(Exception):
    pass


def _mask(number: str | None) -> str | None:
    if not number:
        return None
    return f"•••• {number[-4:]}" if len(number) > 6 else "••••"


class ToolRunner:
    def __init__(
        self,
        session: CallSession,
        db: Database,
        settings: Settings,
        clock: Callable[[], float] = time.time,
        sms_sender: Callable[[str, str], str] | None = None,
    ):
        self.session = session
        self.db = db
        self.settings = settings
        self.clock = clock
        self.sms_sender = sms_sender
        self._impl: dict[str, Callable[[dict], dict]] = {
            "lookup_pet_record": self.lookup_pet_record,
            "calculate_toxin_risk": self.calculate_toxin_risk,
            "find_nearest_er_clinics": self.find_nearest_er_clinics,
            "create_or_update_triage_case": self.create_or_update_triage_case,
            "send_sms_care_card": self.send_sms_care_card,
            "escalate_er_vet_handoff": self.escalate_er_vet_handoff,
        }

    # ------------------------------------------------------------------ core
    def call(self, name: str, args: dict | None = None) -> dict:
        args = dict(args or {})
        if name not in self._impl:
            result: dict[str, Any] = {"ok": False, "error": f"unknown tool {name}"}
            ok = False
            latency = 0.0
        else:
            t0 = time.perf_counter()
            try:
                result = self._impl[name](args)
                ok = result.get("ok", True) is not False
            except (ToolError, ValueError, TypeError) as exc:
                result = {"ok": False, "error": str(exc)}
                ok = False
            latency = round((time.perf_counter() - t0) * 1000, 2)
        entry_id = self.db.log_tool_call(self.session.session_id, name, args, result, latency, ok)
        self.session.tools.append(
            {"id": entry_id, "name": name, "args": args, "result": result, "latencyMs": latency, "ok": ok,
             "at": self.clock()}
        )
        return result

    # ----------------------------------------------------- lookup_pet_record
    def lookup_pet_record(self, args: dict) -> dict:
        pin = str(args.get("pin", "")).strip()
        s = self.session
        now = self.clock()
        state = self.db.pin_state(s.pin_key)
        failures, locked_until = state["failures"], state["locked_until"]
        if locked_until and now < locked_until:
            s.pin_failures, s.pin_locked_until = failures, locked_until
            return {"ok": False, "found": False, "locked": True, "retryInSeconds": int(round(locked_until - now)),
                    "attemptsRemaining": 0}
        if locked_until and now >= locked_until:
            failures, locked_until = 0, 0.0
        if not (len(pin) == 4 and pin.isdigit()):
            raise ToolError("PIN must be exactly 4 digits")
        pet = self.db.pet_by_pin(pin)
        if pet is None:
            failures += 1
            if failures >= PIN_MAX_FAILURES:
                locked_until = now + PIN_LOCKOUT_SECONDS
            self.db.set_pin_state(s.pin_key, failures, locked_until)
            s.pin_failures, s.pin_locked_until = failures, locked_until
            return {
                "ok": False, "found": False, "locked": bool(locked_until), "attemptsRemaining": max(0, PIN_MAX_FAILURES - failures),
                "retryInSeconds": PIN_LOCKOUT_SECONDS if locked_until else 0,
            }
        self.db.set_pin_state(s.pin_key, 0, 0.0)
        s.pin_failures, s.pin_locked_until = 0, 0.0
        public = {
            "name": pet["name"], "species": pet["species"], "breed": pet["breed"], "sex": pet["sex"],
            "weightLb": pet["weight_lb"], "weightKg": pet["weight_kg"], "age": pet["age_label"],
            "owner": pet["owner_name"], "allergies": pet["allergies"], "chronic": pet["chronic"],
            "clinic": pet["clinic"],
        }
        if s.slots.toxin and s.slots.species and pet["species"] != s.slots.species:
            # The caller is describing another animal: this record must not rewrite that animal's case.
            return {"ok": False, "found": False, "speciesMismatch": True, "pet": public,
                    "error": f"record is a {pet['species']}; the exposure reported is a {s.slots.species}"}
        s.pet = public
        s.slots.species = pet["species"]
        s.slots.weight_kg = pet["weight_kg"]
        return {"ok": True, "found": True, "pet": public}

    # -------------------------------------------------- calculate_toxin_risk
    def calculate_toxin_risk(self, args: dict) -> dict:
        s = self.session
        toxin = args.get("toxin") or s.slots.toxin
        if not toxin:
            raise ToolError("toxin is required")
        species = args.get("species") or s.slots.species or (s.pet or {}).get("species")
        plants = self._plants_heard()
        toxin = self._plant_guard(toxin, species, plants)
        weight_kg = args.get("weight_kg")
        if weight_kg is None and args.get("weight_lb") is not None:
            weight_kg = tx.lb_to_kg(float(args["weight_lb"]))
        if weight_kg is None:
            weight_kg = s.slots.weight_kg or (s.pet or {}).get("weightKg")
        independent = tx.is_dose_independent(toxin, species)
        if species is None or (weight_kg is None and not independent):
            raise ToolError("species and weight are required (verify PIN or ask the caller)")
        amount = args.get("amount", s.slots.amount)
        if amount is None and not independent:
            amount = 1
        parts = args.get("exposure_parts")
        if parts is None:
            parts = s.slots.parts
        minutes = args.get("minutes_since_ingestion")
        if minutes is None:
            minutes = s.slots.minutes_since(self.clock())
        symptoms = args.get("symptoms")
        if symptoms is None:
            symptoms = sorted(s.slots.symptoms)
        result = tx.assess(
            toxin, species, None if weight_kg is None else float(weight_kg),
            None if amount is None else float(amount), args.get("unit") or s.slots.unit,
            minutes, symptoms, parts=parts, also=[k for k in (*plants, s.slots.other_toxin) if k],
        )
        # Keep session slots in sync with what was actually assessed.
        s.slots.toxin, s.slots.species, s.slots.weight_kg = toxin, result["species"], result["weightKg"]
        s.slots.amount, s.slots.unit = result["amount"], result["unit"]
        s.slots.symptoms = set(result["symptoms"])
        s.slots.parts = result["exposureParts"] or s.slots.parts
        if s.assessment is not None:
            s.assessment_history.append({**s.assessment, "revision": (s.case or {}).get("revision")})
        s.assessment = result
        return {"ok": True, **result}

    def _plants_heard(self) -> list[str]:
        """Plants in play: the parsed slots, plus the last thing the caller named (a model engine fills no slots)."""
        heard: list[str] = []
        for entry in reversed(self.session.transcript):
            if entry["role"] == "caller" and entry.get("kind") == "speech":
                plants, _, other = tx.find_toxins(entry["text"])
                if plants or other:  # a newer exposure replaces whatever another animal got into earlier
                    heard = plants
                    break
        return list(dict.fromkeys([*self.session.slots.plants, *heard]))

    @staticmethod
    def _plant_guard(toxin: str, species: str | None, plants: list[str]) -> str:
        """A model may confuse the "lilies": the caller's own words win where a mistake would miss an emergency."""
        if toxin in tx.PLANTS and tx.VALLEY_LILY in plants:
            return tx.VALLEY_LILY
        if toxin in tx.LOOKALIKE_LILIES and tx.TRUE_LILY in plants and tx.normalize_species(species) == "cat":
            return tx.TRUE_LILY
        return toxin

    # ----------------------------------------------- find_nearest_er_clinics
    def find_nearest_er_clinics(self, args: dict) -> dict:
        s = self.session
        needs_dialysis = bool(args.get("needs_dialysis", (s.assessment or {}).get("needsDialysis", False)))
        needs_oxygen = bool(args.get("needs_oxygen", False))
        clinics = self.db.clinics()[:3]
        rec = None
        for c in clinics:
            capable = (not needs_dialysis or c["dialysis"]) and (not needs_oxygen or c["oxygen"])
            c["capable"] = capable
            if capable and rec is None:
                rec = c
        rec = rec or clinics[0]
        for c in clinics:
            c["recommended"] = c["id"] == rec["id"]
        s.clinics = clinics
        s.recommended_clinic = rec
        return {"ok": True, "clinics": clinics, "recommendedId": rec["id"], "needsDialysis": needs_dialysis,
                "needsOxygen": needs_oxygen}

    # ------------------------------------------ create_or_update_triage_case
    def _case_fields(self, case_id: str, revision: int) -> dict:
        s = self.session
        a = s.assessment
        if a is None:
            raise ToolError("run calculate_toxin_risk first")
        clinic = s.recommended_clinic or (self.db.clinics()[0])
        tier = tx.Tier(a["tier"])
        priority = tx.TIER_PRIORITY[tier]
        num = int(case_id.split("-")[1])
        bay = f"{clinic['bay_prefix']}-R1" if priority == "P1" else f"{clinic['bay_prefix']}-B{num % 9 + 1}"
        pet = s.pet or {}
        # A second animal, or a true lily since renamed: the vet still needs to hear about the earlier report.
        earlier = next((r["data"] for r in s.revisions if r["data"]["species"] != a["species"]
                        or (r["data"]["toxin"] == tx.TRUE_LILY and a["toxin"] != tx.TRUE_LILY)), None)
        return {
            "caseId": case_id,
            "revision": revision,
            "tier": a["tier"],
            "band": a["band"],
            "doseMgKg": a["doseMgKg"],
            "totalMg": a["totalMg"],
            "toxin": a["toxin"],
            "toxinName": a["toxinName"],
            "compound": a["compound"],
            "amount": a["amountText"],
            "anyExposure": a["anyExposure"],
            "alsoReported": a["alsoReported"],
            "earlierExposure": (f"{earlier['species']}, {earlier['toxinName']}, {earlier['amount']}" if earlier else None),
            "species": a["species"],
            "petName": pet.get("name"),
            "breed": pet.get("breed"),
            "owner": pet.get("owner"),
            "allergies": pet.get("allergies"),
            "chronic": pet.get("chronic"),
            "weightKg": a["weightKg"],
            "weightLb": a["weightLb"],
            "minutesSinceIngestion": a["minutesSinceIngestion"],
            "minutesReported": s.slots.minutes_ago,
            "symptoms": ", ".join(a["symptoms"]) or "none reported",
            "erClinicId": clinic["id"],
            "erClinicName": clinic["name"],
            "erClinicAddress": clinic["address"],
            "erBayCode": bay,
            "erBayPriority": priority,
            "status": "HANDOFF_PENDING" if tier == tx.Tier.CRITICAL_ER else "HOLDING_BAY",
            "language": s.language,
            "verified": s.pet is not None,
        }

    def _note_owed_transfer(self, case: dict) -> None:
        """A cat's true lily, or lily of the valley, is owed a warm transfer whichever engine is driving.

        Once owed it stays owed, even if the plant is renamed: a vet confirms the identification.
        """
        s = self.session
        owed = case["toxin"] == tx.VALLEY_LILY or (case["toxin"] == tx.TRUE_LILY and case["species"] == "cat")
        s.transfer_pending = s.handoff is None and (owed or s.transfer_pending)

    def create_or_update_triage_case(self, args: dict) -> dict:
        s = self.session
        if s.case is None:
            case_id = self.db.next_case_id()
            data = self._case_fields(case_id, 1)
            reason = args.get("reason") or "Initial triage"
            self.db.save_case(case_id, s.session_id, 1, data, [], reason)
            s.case = data
            self._note_owed_transfer(data)
            s.revisions = [{"revision": 1, "data": data, "diff": [], "reason": reason, "at": self.clock()}]
            if s.assessment is not None:
                s.assessment["revision"] = 1
            return {"ok": True, "action": "created", "case": data, "diff": []}
        prev = s.case
        revision = prev["revision"] + 1
        data = self._case_fields(prev["caseId"], revision)
        diff = [
            {"field": f, "before": prev.get(f), "after": data.get(f)}
            for f in DIFF_FIELDS
            if prev.get(f) != data.get(f)
        ]
        if not diff:
            return {"ok": True, "action": "unchanged", "case": prev, "diff": []}
        reason = args.get("reason") or "Caller correction"
        self.db.save_case(prev["caseId"], s.session_id, revision, data, diff, reason)
        s.case = data
        self._note_owed_transfer(data)
        s.revisions.append({"revision": revision, "data": data, "diff": diff, "reason": reason, "at": self.clock()})
        if s.assessment is not None:
            s.assessment["revision"] = revision
        return {"ok": True, "action": "amended", "case": data, "diff": diff}

    # --------------------------------------------------- send_sms_care_card
    def care_card_body(self) -> str:
        s = self.session
        c = s.case
        a = s.assessment
        if c is None or a is None:
            raise ToolError("no triage case to send")
        es = s.is_spanish
        name = c.get("petName") or ("Your dog" if c["species"] == "dog" else "Your cat")
        minutes = a.get("minutesSinceIngestion")
        if minutes is None:
            when = "hora desconocida" if es else "time unknown"
        else:
            when = f"hace ~{minutes:.0f} min" if es else f"~{minutes:.0f} min ago"
        key = a["toxin"]
        plant = tx.is_plant(key)
        feline_lily = key == tx.TRUE_LILY and c["species"] == "cat"
        go = tx.TIER_RANK[tx.Tier(c["tier"])] >= tx.TIER_RANK[tx.Tier.URGENT_ER]
        weight = "" if c["weightKg"] is None else f" · {c['weightKg']} kg" + ("" if es else f" ({c['weightLb']} lb)")
        if key == "xylitol" and not a["anyExposure"]:
            dose = f"{a['formula']} = {a['doseMgKg']} mg/kg xylitol\n" + (
                "Manual Vet. Merck (perros): >100 mg/kg hipoglucemia; >500 mg/kg daño hepático." if es else
                "Merck Vet Manual (dogs): >100 mg/kg low blood sugar; >500 mg/kg liver injury.")
            if a["assumption"]:
                dose += "\n" + ("Se asume 1 g de xilitol por chicle; revise el paquete." if es else
                                "Assumes 1 g xylitol per piece; check the pack.")
        elif key == "xylitol":
            dose = ("Manual Vet. Merck: el xilitol solo intoxica a perros. Si un perro comió, vaya a urgencias." if es else
                    "Merck Vet Manual: xylitol poisons dogs, not cats. If a dog ate any, go to an ER.")
        elif not a["anyExposure"]:
            dose = f"{a['totalMg']:.0f} mg {a['compound']} = {a['doseMgKg']} mg/kg"
        elif feline_lily:
            dose = ("Cualquier contacto es una emergencia en gatos: no hay dosis segura." if es else
                    "Any exposure is an emergency for cats: there is no safe dose.")
        elif key == tx.TRUE_LILY:
            dose = ("En perros los lirios verdaderos causan malestar digestivo leve." if es else
                    "In dogs, true lilies cause only mild stomach upset.")
        elif key == tx.VALLEY_LILY:
            dose = ("Glucósidos cardíacos: pueden alterar el ritmo del corazón en perros y gatos." if es else
                    "Cardiac glycosides: can disturb the heart rhythm in dogs and cats.")
        elif key in tx.OXALATE_LILIES:
            dose = ("NO es un lirio verdadero: sin falla renal. Cristales de oxalato de calcio irritan la boca." if es
                    else "NOT a true lily: no kidney failure. Calcium oxalate crystals sting the mouth.")
        elif key == "peruvian_lily":
            dose = ("NO es un lirio verdadero: sin falla renal en gatos. Malestar digestivo leve (tulipalina A)." if es
                    else "NOT a true lily: no kidney failure in cats. Mild stomach upset (tulipalin A).")
        else:
            dose = ("Cualquier cantidad cuenta: no hay dosis segura conocida." if es else
                    "Any amount counts: no safe dose is established.")
        if es:
            lines = [
                f"PAWLINE {c['caseId']} Rev {c['revision']} · {c['tier']}",
                f"{name} · {c['species']}{weight}",
                f"{a['toxinNameEs']}: {c['amount']}",
                dose,
                f"{'Contacto' if plant else 'Ingerido'} {when}",
                f"{'Vaya a' if go else 'Urgencias más cercanas'}: {c['erClinicName']}, {c['erClinicAddress']} · "
                f"Bahía {c['erBayCode']} ({c['erBayPriority']})",
                "NO: inducir vómito sin indicación del vet; NO dar comida, leche ni medicinas.",
                "Lleve el envoltorio. Ayuda educativa, no diagnóstico veterinario.",
            ]
            if plant:
                lines[-2:] = [
                    "NO provoque el vómito en casa. NO dar comida, leche ni medicinas.",
                    "Lleve la planta o una foto. Ayuda educativa, no diagnóstico veterinario.",
                ]
            if key in tx.OXALATE_LILIES:
                lines.insert(-2, "Enjuague la boca con agua. A urgencias si se hincha la cara o la lengua o le cuesta respirar.")
            if key in tx.LOOKALIKE_LILIES and c["species"] == "cat":
                lines.insert(-2, "Si pudiera ser un lirio verdadero (Pascua, tigre, asiático, de día), vaya a urgencias ya.")
            if feline_lily:
                lines[-2:] = [
                    "En urgencias: descontaminación y suero IV de 48 a 72 h.",
                    "NO provoque el vómito en casa. NO dar comida, leche ni medicinas.",
                    "Lleve la planta o el florero. Ayuda educativa, no diagnóstico veterinario.",
                ]
        else:
            lines = [
                f"PAWLINE {c['caseId']} Rev {c['revision']} · {c['tier']}",
                f"{name} · {c['species']}{weight}",
                f"{a['toxinName']}: {c['amount']}",
                dose,
                f"{'Exposed' if plant else 'Ingested'} {when}" + (f" · signs: {c['symptoms']}" if a["symptoms"] else ""),
                f"{'Go to' if go else 'Nearest ER'}: {c['erClinicName']}, {c['erClinicAddress']} · Bay {c['erBayCode']} "
                f"({c['erBayPriority']})",
                "Do NOT induce vomiting unless a vet tells you to. No food, milk or human meds.",
                "Bring the wrapper. Educational triage aid, not a DVM diagnosis.",
            ]
            if plant:
                lines[-2:] = [
                    "Do NOT make your pet vomit at home. No food, milk or human meds.",
                    "Bring the plant or a photo. Educational triage aid, not a DVM diagnosis.",
                ]
            if key in tx.OXALATE_LILIES:
                lines.insert(-2, "Rinse the mouth with water. ER now if face or tongue swells or breathing is hard.")
            if key in tx.LOOKALIKE_LILIES and c["species"] == "cat":
                lines.insert(-2, "If it could be a true lily (Easter, tiger, Asiatic, day lily), go to an ER now.")
            if feline_lily:
                lines[-2:] = [
                    "ER plan: decontamination, then 48-72 h of IV fluids.",
                    "Do NOT make your cat vomit at home. No food, milk or meds.",
                    "Bring the plant or vase. Educational triage aid, not a DVM diagnosis.",
                ]
        return "\n".join(lines)

    def send_sms_care_card(self, args: dict) -> dict:
        s = self.session
        body = self.care_card_body()
        # Only a phone call sends real texts. A browser-simulator caller is anonymous, and a model could be talked
        # into passing any number as `to`, so that line only ever gets the preview.
        to = (args.get("to") or s.caller) if s.mode == "twilio" else None
        status, sid = "preview", None
        if to and self.settings.sms_configured:
            try:
                sid = self._send_twilio_sms(to, body)
                status = "sent"
            except Exception as exc:  # network/Twilio errors must never break the call
                log.warning("SMS send failed: %s", exc)
                status = "failed"
        c = s.case or {}
        self.db.log_sms(s.session_id, c.get("caseId"), c.get("revision"), to, body, status, sid)
        card = {
            "caseId": c.get("caseId"), "revision": c.get("revision"), "to": _mask(to), "status": status,
            "sid": sid, "body": body, "at": self.clock(),
        }
        s.sms.append(card)
        return {"ok": True, **card}

    def _send_twilio_sms(self, to: str, body: str) -> str:
        if self.sms_sender:
            return self.sms_sender(to, body)
        from twilio.rest import Client

        client = Client(self.settings.twilio_account_sid, self.settings.twilio_auth_token)
        msg = client.messages.create(to=to, from_=self.settings.twilio_from_number, body=body)
        return msg.sid

    # ---------------------------------------------- escalate_er_vet_handoff
    def whisper_script(self) -> str:
        return build_whisper(self.session.case, self.session.language)

    def escalate_er_vet_handoff(self, args: dict) -> dict:
        s = self.session
        reason = args.get("reason") or "critical exposure"
        c = s.case
        handoff_data = {
            "reason": "er_vet_handoff",
            "sessionId": s.session_id,
            "caseId": c["caseId"] if c else None,
            "revision": c["revision"] if c else None,
            "tier": c["tier"] if c else "CRITICAL_ER",
            "doseMgKg": c["doseMgKg"] if c else None,
            "language": s.language,
            "summary": reason,
        }
        if c is not None:
            c["status"] = "HANDOFF"
        handoff = {
            "reason": reason,
            "caseId": handoff_data["caseId"],
            "revision": handoff_data["revision"],
            "vetLine": _mask(self.settings.er_vet_number) or "simulated on-call DVM",
            "whisper": build_whisper(c, s.language, reason),
            "handoffData": handoff_data,
            "connectAction": "/twiml/handoff",
            "status": "bridging",
            "at": self.clock(),
        }
        s.handoff = handoff
        s.transfer_pending = False
        s.status = "handoff"
        return {"ok": True, **handoff}


def build_whisper(case: dict | None, language: str = "en-US", reason: str | None = None) -> str:
    """Private briefing played only to the on-call ER veterinarian before bridging."""
    if not case:
        return (
            "Pawline E R briefing. Unverified caller with a pet in active distress"
            + (f": {reason}." if reason else ".")
            + " No dose calculated yet. Connecting the owner now."
        )
    breed = f", {case['breed']}" if case.get("breed") else ""
    pet = case.get("petName")
    who = f"{pet}{breed}, {case['species']}" if pet else f"Unverified {case['species']}{breed}"
    minutes = case.get("minutesSinceIngestion")
    when = f"about {minutes:.0f} minutes ago" if minutes is not None else "time unknown"
    weight = "weight not reported" if case.get("weightKg") is None else f"{case['weightKg']} kilograms"
    parts = [
        f"Pawline E R briefing. Case {case['caseId'].replace('-', ' ')}, revision {case['revision']}, {case['tier'].replace('_', ' ')}.",
        f"{who}, {weight}.",
    ]
    toxin = case.get("toxin")
    if case.get("doseMgKg") is None:
        name = case["toxinName"][0].upper() + case["toxinName"][1:]
        label, clock = (f"{name} exposure", "first contact") if tx.is_plant(toxin) else (name, "ingested")
        parts.append(f"{label}: {case['amount']}, dose independent, {clock} {when}.")
    else:
        parts.append(
            f"{case['toxinName']}, {case['amount']}, {case['totalMg']:.0f} milligrams {case['compound']}, "
            f"{case['doseMgKg']} milligrams per kilogram, ingested {when}."
        )
    if toxin == "xylitol" and (case.get("doseMgKg") or 0) >= 100:
        liver = " and the 500 liver line" if case["doseMgKg"] >= 500 else ""
        parts.append(f"Above the Merck 100 milligram per kilogram hypoglycemia line{liver}: check glucose, give dextrose.")
    parts.append(f"Signs: {case['symptoms']}.")
    if toxin == "lilies" and case["species"] == "cat":
        parts.append("Plan: decontamination, then I V fluid diuresis for 48 to 72 hours with daily renal values.")
    elif toxin == tx.VALLEY_LILY:
        parts.append("Plan: decontaminate only if no signs, monitor rhythm and potassium, digoxin Fab if needed.")
    elif toxin in tx.OXALATE_LILIES:
        parts.append("Not a true lily, so no kidney protocol: rinse the mouth and watch the airway.")
    elif toxin == "peruvian_lily":
        parts.append("Not a true lily, so no kidney protocol: supportive care and confirm the plant.")
    if case.get("alsoReported"):
        parts.append("Caller also named: " + ", ".join(case["alsoReported"]) + ".")
    if case.get("earlierExposure"):
        parts.append(f"Earlier on this call: {case['earlierExposure']}.")
    if case.get("allergies"):
        parts.append(f"Allergy: {case['allergies']}.")
    if case.get("chronic"):
        parts.append(f"Chronic: {case['chronic']}.")
    parts.append(f"Bay {case['erBayCode']} held at {case['erClinicName']}.")
    if language.lower().startswith("es"):
        parts.append("Owner is speaking Spanish.")
    parts.append("Connecting the owner now.")
    return " ".join(parts)


def tool_schemas_anthropic() -> list[dict]:
    return [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOL_SCHEMAS]


def tool_schemas_openai() -> list[dict]:
    return [{"type": "function", "function": t} for t in TOOL_SCHEMAS]


def compact(result: dict) -> str:
    """Trim bulky fields before handing a tool result back to an LLM."""
    slim = {k: v for k, v in result.items() if k not in {"bands", "disclaimer", "formula", "checklist", "sources"}}
    return json.dumps(slim, default=str)[:3000]
