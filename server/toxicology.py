"""Deterministic veterinary toxicology engine.

Educational triage aid only. These thresholds summarise commonly published
veterinary toxicology reference values so that a voice agent never has to
"guess" a dose. Every result tells the caller that a licensed veterinarian
makes the clinical decision. Nothing here is a diagnosis.

All dose maths is ``total_mg / weight_kg``. No randomness, no model calls.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

KG_PER_LB = 0.45359237
LB_PER_KG = 1 / KG_PER_LB
EMESIS_WINDOW_MIN = 120
DISCLAIMER = "Educational triage aid. Not a diagnosis; a licensed veterinarian makes the clinical decision."


class Tier(str, Enum):
    SAFE_MONITOR = "SAFE_MONITOR"
    VET_CALLBACK = "VET_CALLBACK"
    URGENT_ER = "URGENT_ER"
    CRITICAL_ER = "CRITICAL_ER"


TIER_RANK = {Tier.SAFE_MONITOR: 0, Tier.VET_CALLBACK: 1, Tier.URGENT_ER: 2, Tier.CRITICAL_ER: 3}
TIER_PRIORITY = {Tier.CRITICAL_ER: "P1", Tier.URGENT_ER: "P2", Tier.VET_CALLBACK: "P3", Tier.SAFE_MONITOR: "P4"}


UNIT_LABEL = {"extra_strength": ("extra-strength tablet", "extra-strength tablets"), "leaf": ("leaf", "leaves"),
              "oz": ("oz", "oz"), "g": ("g", "g"), "mg": ("mg", "mg"), "tsp": ("tsp", "tsp"),
              "pollen": ("pollen dusting", "pollen dustings"), "box": ("box", "boxes")}


def format_amount(amount: float | None, unit: str | None) -> str:
    if amount is None:
        return "unknown"
    unit = unit or ""
    single, plural = UNIT_LABEL.get(unit, (unit, unit + "s"))
    return f"{amount:g} {single if amount <= 1 else plural}".strip()


def max_tier(*tiers: Tier) -> Tier:
    return max(tiers, key=lambda t: TIER_RANK[t])


def lb_to_kg(lb: float) -> float:
    return round(lb * KG_PER_LB, 2)


def kg_to_lb(kg: float) -> float:
    return round(kg * LB_PER_KG, 1)


@dataclass(frozen=True)
class Band:
    label: str
    start: float  # mg/kg (inclusive lower bound)
    tier: Tier
    signs: str


@dataclass(frozen=True)
class Toxin:
    key: str
    name: str
    name_es: str
    compound: str
    mg_per_unit: dict[str, float]
    default_unit: str
    bands: dict[str, tuple[Band, ...]]  # species -> ascending bands
    any_exposure: dict[str, bool]  # species -> dose-independent tier
    organ: str
    caustic: bool = False
    note: str = ""


def _chocolate(
    key: str, name: str, name_es: str, mg_oz: float, bar_oz: float, note: str, square_oz: float = 0.35
) -> Toxin:
    bands = (
        Band("SAFE", 0, Tier.SAFE_MONITOR, "none expected"),
        Band("MILD GI", 20, Tier.VET_CALLBACK, "vomiting, diarrhea, thirst, restlessness"),
        Band("CARDIAC", 40, Tier.URGENT_ER, "racing heart, arrhythmia, hyperactivity"),
        Band("SEIZURE / CRITICAL", 60, Tier.CRITICAL_ER, "tremors, seizures, collapse"),
    )
    return Toxin(
        key=key,
        name=name,
        name_es=name_es,
        compound="theobromine",
        mg_per_unit={"oz": mg_oz, "g": mg_oz / 28.3495, "bar": mg_oz * bar_oz, "square": mg_oz * square_oz},
        default_unit="bar",
        bands={"dog": bands, "cat": bands},
        any_exposure={"dog": False, "cat": False},
        organ="cardiac/neurologic",
        note=note,
    )


TOXINS: dict[str, Toxin] = {
    "dark_chocolate": _chocolate(
        "dark_chocolate", "70% dark chocolate", "chocolate amargo al 70%", 228, 1.5,
        "~228 mg theobromine per oz; a standard snack bar is 1.5 oz (42 g).",
    ),
    "milk_chocolate": _chocolate(
        "milk_chocolate", "milk chocolate", "chocolate con leche", 58, 1.55,
        "~58 mg theobromine per oz; a standard bar is 1.55 oz (44 g).",
    ),
    "baking_chocolate": _chocolate(
        "baking_chocolate", "unsweetened baking chocolate", "chocolate para hornear", 390, 4.0,
        "~390 mg theobromine per oz; one baking square is 1 oz.", square_oz=1.0,
    ),
    "xylitol": Toxin(
        key="xylitol",
        name="xylitol (sugar-free gum)",
        name_es="xilitol (chicle sin azúcar)",
        compound="xylitol",
        mg_per_unit={"piece": 300, "g": 1000, "tsp": 4000, "mg": 1},
        default_unit="piece",
        bands={
            sp: (
                Band("SUB-THRESHOLD", 0, Tier.VET_CALLBACK, "possible mild GI upset"),
                Band("HYPOGLYCEMIA", 75, Tier.URGENT_ER, "weakness, wobbling, low blood sugar within 30-60 min"),
                Band("HEPATIC FAILURE", 500, Tier.CRITICAL_ER, "acute liver failure, bleeding, collapse"),
            )
            for sp in ("dog", "cat")
        },
        any_exposure={"dog": False, "cat": False},
        organ="metabolic/hepatic",
        note="~300 mg xylitol per piece of sugar-free gum.",
    ),
    "ibuprofen": Toxin(
        key="ibuprofen",
        name="ibuprofen",
        name_es="ibuprofeno",
        compound="ibuprofen",
        mg_per_unit={"tablet": 200, "mg": 1},
        default_unit="tablet",
        bands={
            "dog": (
                Band("SUB-THRESHOLD", 0, Tier.VET_CALLBACK, "possible stomach upset"),
                Band("GI ULCER", 50, Tier.URGENT_ER, "vomiting, black stool, stomach ulcers"),
                Band("RENAL", 100, Tier.URGENT_ER, "acute kidney injury"),
                Band("CNS / CRITICAL", 175, Tier.CRITICAL_ER, "seizures, coma"),
            ),
            # Cats are roughly twice as sensitive to NSAIDs.
            "cat": (
                Band("SUB-THRESHOLD", 0, Tier.VET_CALLBACK, "possible stomach upset"),
                Band("GI ULCER", 25, Tier.URGENT_ER, "vomiting, stomach ulcers"),
                Band("RENAL", 50, Tier.URGENT_ER, "acute kidney injury"),
                Band("CNS / CRITICAL", 87.5, Tier.CRITICAL_ER, "seizures, coma"),
            ),
        },
        any_exposure={"dog": False, "cat": False},
        organ="GI/renal",
        note="200 mg per standard tablet.",
    ),
    "grapes_raisins": Toxin(
        key="grapes_raisins",
        name="grapes or raisins",
        name_es="uvas o pasas",
        compound="tartaric acid (suspected)",
        mg_per_unit={"grape": 5000, "raisin": 500, "handful": 30000, "oz": 28350, "box": 28000, "g": 1000},
        default_unit="grape",
        bands={
            "dog": (Band("ANY INGESTION · RENAL", 0, Tier.URGENT_ER, "vomiting, then kidney failure in 24-72 h"),),
            "cat": (Band("REPORTED RENAL RISK", 0, Tier.VET_CALLBACK, "vomiting; kidney injury reported"),),
        },
        any_exposure={"dog": True, "cat": True},
        organ="renal",
        note="Idiosyncratic: no safe dose is established in dogs.",
    ),
    "lilies": Toxin(
        key="lilies",
        name="true lily (Lilium/Hemerocallis)",
        name_es="lirio",
        compound="lily nephrotoxin",
        mg_per_unit={"leaf": 1000, "flower": 3000, "petal": 300, "pollen": 10},
        default_unit="leaf",
        bands={
            "cat": (Band("EMERGENCY · KIDNEY INJURY", 0, Tier.CRITICAL_ER,
                         "drooling, vomiting in 1-3 h; kidney failure in 24-72 h"),),
            "dog": (Band("MILD GI ONLY", 0, Tier.SAFE_MONITOR, "mild stomach upset"),),
        },
        any_exposure={"dog": True, "cat": True},
        organ="renal",
        note="Any leaf, petal, pollen or vase water is an emergency for cats.",
    ),
    "acetaminophen": Toxin(
        key="acetaminophen",
        name="acetaminophen (Tylenol)",
        name_es="acetaminofén (Tylenol)",
        compound="acetaminophen",
        mg_per_unit={"tablet": 325, "extra_strength": 500, "mg": 1},
        default_unit="tablet",
        bands={
            "dog": (
                Band("SUB-THRESHOLD", 0, Tier.VET_CALLBACK, "possible stomach upset"),
                Band("HEPATIC / MetHb", 75, Tier.CRITICAL_ER, "liver injury, methemoglobinemia"),
            ),
            "cat": (
                Band("ANY DOSE", 0, Tier.URGENT_ER, "cats cannot metabolise acetaminophen"),
                Band("METHEMOGLOBINEMIA", 10, Tier.CRITICAL_ER, "brown gums, facial swelling, breathing trouble"),
            ),
        },
        any_exposure={"dog": False, "cat": False},
        organ="hepatic/blood",
        note="325 mg regular, 500 mg extra-strength tablet.",
    ),
}

# ---------------------------------------------------------------- feline true lilies
LILY_ROUTES = ("petal", "leaf", "flower", "pollen", "vase water", "pollen or vase water")
# Merck lists only Lilium and Hemerocallis as true lilies and nephrotoxic to cats. Pollen, vase water and the
# 18-hour window come from the FDA: Merck's lily section does not mention them, so they are cited separately.
FELINE_LILY_SOURCES = (
    "Merck Veterinary Manual: Houseplants and Ornamentals Toxic to Animals; Principles of Toxicosis Treatment.",
    "U.S. FDA: Lovely Lilies and Curious Cats (pollen, vase water, 18-hour window).",
)
FELINE_LILY_PROTOCOL = (
    "Decontaminate: wash off pollen; if recent and neurologically appropriate, vet-induced emesis, antiemetic, "
    "one dose of activated charcoal with cathartic.",
    "IV fluid diuresis at 2–3× maintenance for 48–72 hours.",
    "Baseline CBC, chemistry, urinalysis; renal values every 24 h for 72 h; dialysis if anuric.",
)

# Plants sold as "lilies" that are not true lilies but are dangerous through other toxins (heart, multi-organ).
# They must never be scored by the true-lily rule, which calls a lily in a dog "safe to monitor".
LOOKALIKE_LILY_RE = re.compile(
    r"lil(?:y|ies)[\s-]+of[\s-]+the[\s-]+valley|lirios? de los valles|gloriosa(?:\s+lil(?:y|ies))?|"
    r"(?:flame|glory)\s+lil(?:y|ies)",
    re.IGNORECASE,
)

# Spoken/typed aliases, longest first so "dark chocolate" wins over "chocolate".
TOXIN_ALIASES: list[tuple[str, str]] = sorted(
    [
        ("dark chocolate", "dark_chocolate"), ("70%", "dark_chocolate"), ("chocolate amargo", "dark_chocolate"),
        ("chocolate negro", "dark_chocolate"), ("milk chocolate", "milk_chocolate"),
        ("chocolate con leche", "milk_chocolate"), ("baking chocolate", "baking_chocolate"),
        ("baker's chocolate", "baking_chocolate"), ("unsweetened chocolate", "baking_chocolate"),
        ("chocolate para hornear", "baking_chocolate"), ("chocolate", "dark_chocolate"),
        ("xylitol", "xylitol"), ("xilitol", "xylitol"), ("sugar-free gum", "xylitol"),
        ("sugar free gum", "xylitol"), ("gum", "xylitol"), ("chicle", "xylitol"),
        ("ibuprofen", "ibuprofen"), ("ibuprofeno", "ibuprofen"), ("advil", "ibuprofen"), ("motrin", "ibuprofen"),
        ("grape", "grapes_raisins"), ("raisin", "grapes_raisins"), ("uva", "grapes_raisins"), ("pasas", "grapes_raisins"),
        ("lily", "lilies"), ("lilies", "lilies"), ("lirio", "lilies"), ("azucena", "lilies"),
        ("acetaminophen", "acetaminophen"), ("tylenol", "acetaminophen"), ("paracetamol", "acetaminophen"),
        ("acetaminofén", "acetaminophen"), ("acetaminofen", "acetaminophen"),
    ],
    key=lambda pair: -len(pair[0]),
)

CRITICAL_SIGNS = {"tremors", "seizure", "collapse", "unconscious", "difficulty breathing", "pale gums"}
URGENT_SIGNS = {"racing heart", "vomiting blood", "wobbling", "lethargy", "facial swelling"}
MILD_SIGNS = {"vomiting", "diarrhea", "drooling", "restlessness"}
NO_EMESIS_SIGNS = {"seizure", "collapse", "unconscious", "difficulty breathing", "tremors", "lethargy"}


def resolve_toxin(text: str) -> str | None:
    low = LOOKALIKE_LILY_RE.sub(" ", text.lower())
    for alias, key in TOXIN_ALIASES:
        if alias in low:
            return key
    return None


def is_dose_independent(toxin_key: str | None, species: str | None) -> bool:
    """True when any exposure sets the tier, so a mg/kg figure would be meaningless."""
    tox, sp = TOXINS.get(toxin_key or ""), normalize_species(species)
    return bool(tox and sp and tox.any_exposure[sp])


def normalize_species(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if v in {"dog", "canine", "perro", "puppy", "perra"}:
        return "dog"
    if v in {"cat", "feline", "gato", "gata", "kitten"}:
        return "cat"
    return None


def _band_for(bands: Iterable[Band], dose: float) -> Band:
    chosen = None
    for band in bands:
        if dose >= band.start:
            chosen = band
    assert chosen is not None
    return chosen


def symptom_floor(symptoms: Iterable[str]) -> Tier:
    s = set(symptoms)
    if s & CRITICAL_SIGNS:
        return Tier.CRITICAL_ER
    if s & URGENT_SIGNS:
        return Tier.URGENT_ER
    if s & MILD_SIGNS:
        return Tier.VET_CALLBACK
    return Tier.SAFE_MONITOR


def emesis_guidance(
    species: str, minutes_since: float | None, symptoms: Iterable[str], caustic: bool
) -> dict:
    """Decontamination advice. The agent NEVER tells a caller to induce vomiting."""
    contraindications: list[str] = []
    s = set(symptoms)
    if minutes_since is not None and minutes_since > EMESIS_WINDOW_MIN:
        contraindications.append("More than 120 minutes since ingestion: inducing vomiting is unlikely to help.")
    if caustic:
        contraindications.append("Caustic or corrosive substance: vomiting burns the esophagus a second time.")
    if s & NO_EMESIS_SIGNS:
        contraindications.append("Pet is shaking, seizing, weak or not fully alert: high aspiration risk.")
    if species == "cat":
        contraindications.append("Hydrogen peroxide is unsafe for cats; never give it at home.")
    remaining = None
    if minutes_since is not None:
        remaining = max(0, EMESIS_WINDOW_MIN - round(minutes_since))
    return {
        "homeInduction": False,
        "instruction": (
            "Never try to make a cat vomit at home; only a veterinarian can do that safely."
            if species == "cat" else "Do not induce vomiting at home unless a veterinarian tells you to."
        ),
        "vetMayConsider": not contraindications or contraindications == [
            "Hydrogen peroxide is unsafe for cats; never give it at home."
        ],
        "contraindications": contraindications,
        "windowMinutes": EMESIS_WINDOW_MIN,
        "windowRemainingMin": remaining,
    }


DONT_EN_ROUTE = [
    "Do not induce vomiting unless a vet tells you to.",
    "No food, milk, oil or human medicine.",
    "Bring the wrapper or packaging.",
]
CAT_NO_EMESIS = "Do not make your cat vomit at home: no peroxide, salt or fingers down the throat."


def owner_checklist(toxin_key: str, species: str, tier: Tier, symptoms: Iterable[str]) -> dict[str, list[str]]:
    """The DO / DON'T advice the owner is given, printed on the ER intake sheet."""
    go_now = TIER_RANK[tier] >= TIER_RANK[Tier.URGENT_ER]
    no_emesis = CAT_NO_EMESIS if species == "cat" else DONT_EN_ROUTE[0]
    aspiration = ["Don't force water or anything into a weak or shaking pet."] if set(symptoms) & NO_EMESIS_SIGNS else []
    item = "the plant or a photo of it" if toxin_key == "lilies" else "the wrapper or packaging"
    if toxin_key == "lilies" and species == "cat":
        return {
            "do": [
                "Leave for the emergency vet now.",
                "Bring the lily, the vase or a photo of it.",
                "Wipe visible pollen off the fur without delaying.",
                "Tell the ER every contact and when.",
            ],
            "dont": [
                "Don't make your cat vomit: no peroxide or salt.",
                "Don't wait for symptoms: damage starts first.",
                "No food, milk, oil or any medicine.",
                *aspiration,
            ],
        }
    return {
        "do": [
            "Leave for the emergency vet now." if go_now else "Watch for vomiting, restlessness or weakness.",
            f"{'Bring' if go_now else 'Keep'} {item}.",
            "Note when it was eaten and any new signs.",
            "Put the rest of it out of reach.",
        ],
        "dont": [no_emesis, "No food, milk, oil or human medicine.", *aspiration],
    }


def assess(
    toxin_key: str,
    species: str,
    weight_kg: float | None,
    amount: float | None,
    unit: str | None = None,
    minutes_since: float | None = None,
    symptoms: Iterable[str] = (),
    caustic: bool = False,
    parts: Iterable[str] = (),
) -> dict:
    """Score one exposure. Dose-independent toxins need neither weight nor amount and report no mg/kg.

    ``parts`` are the routes of a lily exposure (petal, pollen, vase water...).
    """
    if toxin_key not in TOXINS:
        raise ValueError(f"unknown toxin '{toxin_key}'")
    sp = normalize_species(species)
    if sp is None:
        raise ValueError(f"unsupported species '{species}'")
    tox = TOXINS[toxin_key]
    independent = tox.any_exposure[sp]
    if weight_kg is None and not independent:
        raise ValueError("weight_kg must be between 0 and 120")
    if weight_kg is not None and (weight_kg <= 0 or weight_kg > 120):
        raise ValueError("weight_kg must be between 0 and 120")
    if (amount is None and not independent) or (amount is not None and amount < 0):
        raise ValueError("amount must be >= 0")
    unit = unit or tox.default_unit
    if unit not in tox.mg_per_unit:
        unit = tox.default_unit
    symptoms = sorted(set(symptoms))
    # A model may send one route as a bare string; anything that isn't a known route is dropped.
    parts = [parts] if isinstance(parts, str) else list(parts)
    parts = [p for p in dict.fromkeys(parts) if p in LILY_ROUTES] if toxin_key == "lilies" else []

    bands = tox.bands[sp]
    if independent:
        total_mg = dose = None
        counted = [format_amount(amount, unit)] if amount else []  # 0 means "nothing to count" (pollen, water)
        routes = counted + [p for p in parts if not (counted and p == unit)]
        amount_text = " + ".join(routes) or "amount not reported"
        formula = f"Any exposure: {amount_text} (dose-independent)"
        band = bands[0]
    else:
        total_mg = amount * tox.mg_per_unit[unit]
        dose = total_mg / weight_kg
        amount_text = format_amount(amount, unit)
        formula = f"{amount_text} × {tox.mg_per_unit[unit]:g} mg = {total_mg:.0f} mg ÷ {weight_kg:.2f} kg"
        band = _band_for(bands, dose)
    dose_tier = band.tier
    floor = symptom_floor(symptoms)
    tier = max_tier(dose_tier, floor)
    escalated_by_symptoms = TIER_RANK[floor] > TIER_RANK[dose_tier]

    next_threshold = None if dose is None else next((b.start for b in bands if b.start > dose), None)
    scale_max = max(b.start for b in bands) * 1.5 if len(bands) > 1 else 1.0
    feline_lily = toxin_key == "lilies" and sp == "cat"

    dont = list(DONT_EN_ROUTE)
    if sp == "cat":
        dont[0] = CAT_NO_EMESIS
    em = emesis_guidance(sp, minutes_since, symptoms, caustic or tox.caustic)
    for c in em["contraindications"]:
        if c not in dont:
            dont.append(c)

    return {
        "toxin": tox.key,
        "toxinName": tox.name,
        "toxinNameEs": tox.name_es,
        "compound": tox.compound,
        "species": sp,
        "weightKg": None if weight_kg is None else round(weight_kg, 2),
        "weightLb": None if weight_kg is None else kg_to_lb(weight_kg),
        "amount": amount,
        "unit": unit if amount is not None else None,
        "amountText": amount_text,
        "exposureParts": parts,
        "mgPerUnit": None if independent else round(tox.mg_per_unit[unit], 2),
        "totalMg": None if total_mg is None else round(total_mg, 1),
        "doseMgKg": None if dose is None else round(dose, 1),
        "formula": formula,
        "anyExposure": independent,
        "band": band.label,
        "expectedSigns": band.signs,
        "doseTier": dose_tier.value,
        "tier": tier.value,
        "tierRank": TIER_RANK[tier],
        "erRequired": TIER_RANK[tier] >= TIER_RANK[Tier.URGENT_ER],
        "escalatedBySymptoms": escalated_by_symptoms,
        "symptoms": symptoms,
        "nextThresholdMgKg": next_threshold,
        "bands": [{"label": b.label, "start": b.start, "tier": b.tier.value} for b in bands],
        "scaleMax": scale_max,
        "organ": tox.organ,
        "needsDialysis": tox.organ == "renal" and TIER_RANK[tier] >= TIER_RANK[Tier.URGENT_ER],
        "minutesSinceIngestion": minutes_since,
        "emesis": em,
        "doNot": dont,
        "checklist": owner_checklist(toxin_key, sp, tier, symptoms),
        "erProtocol": list(FELINE_LILY_PROTOCOL) if feline_lily else [],
        "sources": list(FELINE_LILY_SOURCES) if feline_lily else [],
        "note": tox.note,
        "disclaimer": DISCLAIMER,
    }
