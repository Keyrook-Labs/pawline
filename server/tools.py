"""The six audited agent tools.

Every call is timed, persisted to ``tool_calls`` in SQLite and mirrored into the
live console feed. Tools are deterministic; the LLM only chooses arguments.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any, Callable

from . import directory as clinics_dir
from . import toxicology as tx
from .config import Settings
from .db import Database
from .session import CallSession
from .telemetry import TurnTiming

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
                "strength_mg": {"type": "number", "description": "Stated strength of EACH tablet in mg. Pass the number "
                                "of tablets as amount with unit 'tablet'; never multiply them yourself."},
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
        "description": "Return the veterinary ERs this caller may be told about, with their directory kind. Never say a "
        "bay or bed is reserved. 'demo' clinics are simulated; 'none' means send the caller to their nearest 24-hour ER.",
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
        "description": "Open the triage case (Rev 1), or amend it with a new revision and field-by-field diff after "
        "the caller corrects information. It does not reserve anything at a real clinic.",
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
        "description": "Transfer the caller to the on-call ER veterinarian, who hears a private briefing and presses 1 "
        "to accept. Use for CRITICAL_ER, seizures, collapse, tremors/shaking, breathing trouble, heavy bleeding, a "
        "swollen belly, blue gums or any true-lily exposure in a cat.",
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
        directory: list[dict] | None = None,
        timing: TurnTiming | None = None,
    ):
        self.session = session
        self.db = db
        self.settings = settings
        self.clock = clock
        self.sms_sender = sms_sender
        self.timing = timing
        self.directory = clinics_dir.load_directory(settings.clinic_directory) if directory is None else directory
        if not session.directory:
            session.directory = clinics_dir.kind_for(self.directory, session.mode, session.person, session.demo)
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
            timer = self.timing.clock if self.timing else time.perf_counter
            t0 = timer()
            try:
                result = self._impl[name](args)
                ok = result.get("ok", True) is not False
            except (ToolError, ValueError, TypeError) as exc:
                result = {"ok": False, "error": str(exc)}
                ok = False
            ended = timer()
            latency = round((ended - t0) * 1000, 2)
            if self.timing:
                self.timing.record_tool(t0, ended)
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
        unit = args.get("unit") or s.slots.unit
        if args.get("strength_mg"):
            size, size_unit = float(args["strength_mg"]), "mg"
        else:
            size, size_unit = args.get("size", s.slots.size), args.get("size_unit", s.slots.size_unit)
        if unit in ("mg", "g", "oz"):
            size = size_unit = None  # a total is already multiplied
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
            None if amount is None else float(amount), unit,
            minutes, symptoms, parts=parts,
            also=[k for k in (*plants, *s.slots.other_toxins, s.slots.other_toxin) if k],
            size=size, size_unit=size_unit,
        )
        # Keep session slots in sync with what was actually assessed.
        s.slots.toxin, s.slots.species, s.slots.weight_kg = toxin, result["species"], result["weightKg"]
        s.slots.amount, s.slots.unit = result["amount"], result["unit"]
        s.slots.size, s.slots.size_unit = (size, size_unit) if result["itemSize"] else (None, None)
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
    def _directory_clinics(self) -> list[dict]:
        kind = self.session.directory_kind
        if kind == clinics_dir.DEMO:
            return self.db.clinics()[:3]
        if kind == clinics_dir.VERIFIED:
            covered = clinics_dir.covering(self.directory, self.session.person)
            ranked = sorted(covered, key=lambda c: (c["distance_mi"] is None, c["distance_mi"] or 0))
            return [{**{k: v for k, v in c.items() if k != "coverage"}, "map_x": None, "map_y": None, "bay_prefix": ""}
                    for c in ranked[:3]]
        return []

    def find_nearest_er_clinics(self, args: dict) -> dict:
        s = self.session
        kind = s.directory_kind
        needs_dialysis = bool(args.get("needs_dialysis", (s.assessment or {}).get("needsDialysis", False)))
        needs_oxygen = bool(args.get("needs_oxygen", False))
        clinics = self._directory_clinics()
        rec = None
        for c in clinics:
            capable = (not needs_dialysis or c["dialysis"]) and (not needs_oxygen or c["oxygen"])
            c["capable"] = capable
            if capable and rec is None:
                rec = c
        rec = rec or (clinics[0] if clinics else None)
        for c in clinics:
            c["recommended"] = c["id"] == rec["id"]
        s.clinics = clinics
        s.recommended_clinic = rec
        result = {"ok": True, "directory": kind, "clinics": clinics, "recommendedId": rec["id"] if rec else None,
                  "needsDialysis": needs_dialysis, "needsOxygen": needs_oxygen}
        if kind == clinics_dir.DEMO:
            result["guidance"] = "Demo directory with invented 555 clinics. Say it is simulated; nothing is reserved."
        elif kind == clinics_dir.NONE:
            result["guidance"] = (f"No verified clinic covers this caller. Send them to {clinics_dir.NEAREST_ER} and give "
                                  f"ASPCA Animal Poison Control, {clinics_dir.APCC_PHONE}.")
        else:
            result["guidance"] = "Configured clinic. Nothing is reserved: ask the caller to phone ahead."
        return result

    # ------------------------------------------ create_or_update_triage_case
    def _case_fields(self, case_id: str, revision: int) -> dict:
        s = self.session
        a = s.assessment
        if a is None:
            raise ToolError("run calculate_toxin_risk first")
        tier = tx.Tier(a["tier"])
        priority = tx.TIER_PRIORITY[tier]
        kind = s.directory_kind
        if kind != clinics_dir.NONE and s.recommended_clinic is None:
            self.find_nearest_er_clinics({})
        clinic = s.recommended_clinic if kind != clinics_dir.NONE else None
        clinic = clinic or {"id": "none", "name": "Nearest 24-hour emergency vet", "address": "", "phone": ""}
        bay = ""
        if kind == clinics_dir.DEMO:  # only the invented demo directory has "bays", and they are labelled simulated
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
            "erDirectory": kind,
            "erClinicId": clinic["id"],
            "erClinicName": clinic["name"],
            "erClinicAddress": clinic["address"],
            "erClinicPhone": clinic.get("phone", "") if kind == clinics_dir.VERIFIED else "",
            "erBayCode": bay,
            "erBayPriority": priority,
            "status": ("HANDOFF_PENDING" if tier == tx.Tier.CRITICAL_ER else
                       "HOLDING_BAY" if kind == clinics_dir.DEMO else "OPEN"),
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
                _care_route(c, go, es=True),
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
                _care_route(c, go, es=False),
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
        return build_whisper(self.session.case, self.session.language, session=self.session)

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
        signs = sorted(s.slots.symptoms & tx.CRITICAL_SIGNS)
        if args.get("red_flag"):
            signs.append(str(args["red_flag"])[:40])
        if signs:
            toxin = tx.TOXINS.get(s.slots.toxin or "")
            s.red_flag = {
                "signs": signs, "species": s.slots.species, "weightKg": s.slots.weight_kg,
                "toxin": s.slots.toxin, "toxinName": toxin.name if toxin else None,
                "petName": (s.pet or {}).get("name"), "at": self.clock(),
            }
        if c is not None:
            c["status"] = "HANDOFF"
            if signs and c.get("tier") != "CRITICAL_ER":
                c["tier"] = "CRITICAL_ER"
                c["erBayPriority"] = "P1"
                handoff_data["tier"] = "CRITICAL_ER"
        now = self.clock()
        handoff = {
            "reason": reason,
            "caseId": handoff_data["caseId"],
            "revision": handoff_data["revision"],
            "vetLine": _mask(self.settings.er_vet_number)
            or ("simulated on-call DVM" if s.mode == "sim" else "no vet line configured"),
            "whisper": build_whisper(c, s.language, reason, session=s),
            "handoffData": handoff_data,
            "connectAction": "/twiml/handoff",
            "status": "bridging",
            "at": now,
            "events": [{"status": "bridging", "at": now}],
            "acceptedAt": None,
            "acceptedRevision": None,
            "revisionMatched": None,
        }
        s.handoff_token = secrets.token_urlsafe(16)
        s.handoff = handoff
        s.transfer_pending = False
        s.status = "handoff"
        return {"ok": True, **handoff}


def _care_route(c: dict, go: bool, es: bool) -> str:
    """Where the owner should go. Invented demo clinics are labelled; a real caller never gets a made-up address."""
    kind, priority = c.get("erDirectory", clinics_dir.DEMO), c["erBayPriority"]
    name, address = c["erClinicName"], c["erClinicAddress"]
    apcc = clinics_dir.APCC_PHONE
    if kind == clinics_dir.NONE:
        if es:
            start = "Vaya YA" if go else "Si empeora, vaya"
            return (f"{start} al hospital veterinario de urgencias 24 h más cercano ({priority}).\n"
                    f"ASPCA Control de Envenenamientos: {apcc} (puede tener costo).")
        start = "Go NOW" if go else "If anything changes, go"
        return (f"{start} to your nearest 24-hour emergency animal hospital ({priority}).\n"
                f"ASPCA Animal Poison Control: {apcc} (fee may apply).")
    if kind == clinics_dir.VERIFIED:
        phone = f", {c['erClinicPhone']}" if c.get("erClinicPhone") else ""
        if es:
            return (f"{'Vaya a' if go else 'Urgencias'}: {name}, {address}{phone} ({priority}). "
                    "No hay cama reservada: llame en camino.")
        return f"{'Go to' if go else 'Nearest ER'}: {name}, {address}{phone} ({priority}). No bay is reserved: call on the way."
    if es:
        return (f"DIRECTORIO DE DEMOSTRACIÓN · {'Vaya a' if go else 'Urgencias'}: {name}, {address}\n"
                f"Bahía simulada {c['erBayCode']} ({priority}): nada está reservado.")
    return (f"DEMO DIRECTORY · {'Go to' if go else 'Nearest ER'}: {name}, {address}\n"
            f"Simulated bay {c['erBayCode']} ({priority}): nothing is reserved.")


_TIER_WORDS = {"CRITICAL_ER": "critical", "URGENT_ER": "urgent", "VET_CALLBACK": "vet callback",
               "SAFE_MONITOR": "monitor at home"}
ACCEPT_PROMPT = "Press 1 to accept and join the pet owner now."


def build_whisper(case: dict | None, language: str = "en-US", reason: str | None = None,
                  session: CallSession | None = None) -> str:
    """The private briefing the on-call ER veterinarian hears before pressing 1 to join the owner.

    Short on purpose: the owner is waiting. It opens with revision, patient, dose and tier; the full SBAR is on screen.
    """
    spanish = ["Owner is speaking Spanish."] if language.lower().startswith("es") else []
    if not case:
        slots = session.slots if session else None
        pet = (session.pet or {}) if session else {}
        flagged = (session.red_flag or {}).get("signs") if session else None
        signs = flagged or (sorted(slots.symptoms & tx.CRITICAL_SIGNS) if slots else [])
        if signs and slots:
            weight = f"{slots.weight_kg:g} kilogram " if slots.weight_kg else ""
            species = slots.species or "pet"
            who = f"{pet['name']}, " if pet.get("name") else ""
            parts = [f"Pawline urgent triage handoff: {who}{weight}{species}{'' if weight else ', weight not reported'}.",
                     "Possible large overdose, quantity unknown." if signs == ["large overdose"] else
                     f"Active {', '.join(signs)}."]
            if slots.toxin:
                parts.append(f"Reported exposure: {tx.TOXINS[slots.toxin].name}, dose not calculated.")
            if not pet:
                parts.append("Unverified caller.")
        else:
            parts = ["Pawline urgent triage handoff. Unverified caller with a pet in active distress"
                     + (f": {reason}." if reason else "."), "No dose calculated yet."]
        if pet.get("allergies"):
            parts.append(f"Allergy: {pet['allergies']}.")
        return " ".join([*parts, *spanish, ACCEPT_PROMPT])

    toxin = case.get("toxin")
    weight = "weight not reported" if case.get("weightKg") is None else f"{case['weightKg']:g} kilogram"
    patient = f"{case['species']}, {weight}" if case.get("weightKg") is None else f"{weight} {case['species']}"
    live_signs = sorted(
        set((session.red_flag or {}).get("signs") or []) | (session.slots.symptoms & tx.CRITICAL_SIGNS)
    ) if session else []
    if live_signs and case.get("tier") != "CRITICAL_ER":
        tier = "critical red-flag escalation"
    else:
        tier = f"{_TIER_WORDS.get(case['tier'], case['tier'])} tier"
    dose = "" if case.get("doseMgKg") is None else f"{case['doseMgKg']:g} milligrams per kilogram {case['toxinName']}, "
    parts = [f"Pawline urgent triage handoff, revision {case['revision']}: {patient}, {dose}{tier}."]
    recorded_signs = (case.get("symptoms") or "").lower()
    unrecorded_signs = [sg for sg in live_signs if sg.lower() not in recorded_signs]
    if unrecorded_signs:
        parts.append(f"Active red-flag signs: {', '.join(unrecorded_signs)}.")
    if not dose:  # any exposure counts: name it instead of a number
        name = case["toxinName"]
        parts.append(f"{name[0].upper()}{name[1:]} exposure: {case['amount']}, dose independent.")
    pet = case.get("petName")
    parts.append(f"{pet}, {case['breed']}." if pet and case.get("breed") else f"{pet}." if pet else
                 "Unverified caller: weight is owner reported.")
    minutes = case.get("minutesSinceIngestion")
    when = "time unknown" if minutes is None else f"about {minutes:.0f} minutes ago"
    if case.get("doseMgKg") is None:
        parts.append(f"{'First contact' if tx.is_plant(toxin) else 'Ingested'} {when}.")
    else:
        parts.append(f"{case['amount']}, {case['totalMg']:.0f} milligrams, ingested {when}.")
    if case.get("symptoms") and case["symptoms"] != "none reported":
        parts.append(f"Signs: {case['symptoms']}.")
    if toxin == "xylitol" and (case.get("doseMgKg") or 0) >= 100:
        parts.append("Check glucose and give dextrose.")
    elif toxin == "lilies" and case["species"] == "cat":
        parts.append("Plan: decontaminate, then I V fluids 48 to 72 hours.")
    elif toxin == tx.VALLEY_LILY:
        parts.append("Plan: monitor rhythm and potassium, digoxin Fab if needed.")
    elif toxin in tx.OXALATE_LILIES:
        parts.append("Not a true lily: no kidney protocol, watch the airway.")
    elif toxin == "peruvian_lily":
        parts.append("Not a true lily: supportive care, confirm the plant.")
    if case.get("alsoReported"):
        parts.append("Caller also named: " + ", ".join(case["alsoReported"]) + ".")
    if case.get("earlierExposure"):
        parts.append(f"Earlier on this call: {case['earlierExposure']}.")
    if case.get("allergies"):
        parts.append(f"Allergy: {case['allergies']}.")
    if case.get("chronic"):
        parts.append(f"Chronic: {case['chronic']}.")
    return " ".join([*parts, *spanish, ACCEPT_PROMPT])


def tool_schemas_anthropic() -> list[dict]:
    return [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOL_SCHEMAS]


def tool_schemas_openai() -> list[dict]:
    return [{"type": "function", "function": t} for t in TOOL_SCHEMAS]


def model_tool_result(result: dict) -> dict:
    """Trim bulky fields before handing a tool result back to an LLM."""
    return {k: v for k, v in result.items() if k not in {"bands", "disclaimer", "formula", "checklist", "sources"}}


def compact(result: dict) -> str:
    return json.dumps(model_tool_result(result), default=str)[:3000]
