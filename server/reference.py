"""Read-only clinical reference over the deterministic engine: the toxin catalog and a what-if dose check.

No model, no case, no session. ``check`` calls the same ``toxicology.assess`` a live call does, so the figure it
returns is the figure the voice agent would say. Signs are not an input here; on a call they can only raise the tier.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from . import toxicology as tx
from .audit import ACUITY

MIN_WEIGHT_KG, MAX_WEIGHT_KG = 0.05, 120
MAX_AMOUNT = 1_000_000
MAX_MINUTES = 525_600  # one year
SCOPE_NOTE = "Dose only: signs are not considered here. On a live call, signs can raise the urgency."
URGENCY_LEGEND = {"RED": "Critical ER", "AMBER": "Urgent ER or vet callback", "GREEN": "Safe to monitor"}

# ---------------------------------------------------------------- citations
_MERCK = "https://www.merckvetmanual.com/toxicology"
_FDA = "https://www.fda.gov"
# Matched against a citation's text, so the engine's citations and the ones below link the same way.
CITATION_URLS = (
    ("Chocolate Toxicosis", f"{_MERCK}/food-hazards/chocolate-toxicosis-in-animals"),
    ("Human Analgesics", f"{_MERCK}/toxicoses-from-human-analgesics/toxicoses-from-human-analgesics-in-animals"),
    ("Grape, Raisin", f"{_MERCK}/food-hazards/raisin-and-grape-toxicosis-in-dogs"),
    ("Xylitol Toxicosis", f"{_MERCK}/food-hazards/xylitol-toxicosis-in-dogs"),
    ("Houseplants and Ornamentals", f"{_MERCK}/poisonous-plants/houseplants-and-ornamentals-toxic-to-animals"),
    ("Lovely Lilies",
     f"{_FDA}/animal-veterinary/animal-health-literacy/lovely-lilies-and-curious-cats-dangerous-combination"),
    ("Paws Off Xylitol", f"{_FDA}/consumers/consumer-updates/paws-xylitol-its-dangerous-dogs"),
    ("PubMed 36446113", "https://pubmed.ncbi.nlm.nih.gov/36446113/"),
)
# Used only where the engine attaches no source of its own (see ``tx.er_sources``).
_CHOCOLATE_SOURCES = ("Merck Veterinary Manual: Chocolate Toxicosis in Animals.",)
_ANALGESIC_SOURCES = ("Merck Veterinary Manual: Toxicoses From Human Analgesics in Animals.",)
_GRAPE_SOURCE = "Merck Veterinary Manual: Grape, Raisin, and Tamarind Toxicosis in Dogs"
REFERENCE_SOURCES: dict[tuple[str, str], tuple[str, ...]] = {
    **{(key, sp): _CHOCOLATE_SOURCES
       for key in ("dark_chocolate", "milk_chocolate", "baking_chocolate") for sp in ("dog", "cat")},
    **{(key, sp): _ANALGESIC_SOURCES for key in ("ibuprofen", "acetaminophen") for sp in ("dog", "cat")},
    ("grapes_raisins", "dog"): (f"{_GRAPE_SOURCE}.",),
    ("grapes_raisins", "cat"): (f"{_GRAPE_SOURCE} (reports in cats are anecdotal).",),
    (tx.TRUE_LILY, "dog"): (
        "Merck Veterinary Manual: Houseplants and Ornamentals Toxic to Animals (cats are the sensitive species).",
        "U.S. FDA: Lovely Lilies and Curious Cats (dogs may have minor stomach upset; no kidney failure).",
    ),
}

# Where each compound's thresholds stand against Merck. Same wording as THRESHOLD_SOURCE in web/src/lib/sbar.ts.
THRESHOLD_NOTES = {
    "theobromine": "Thresholds: Merck Veterinary Manual, chocolate toxicosis.",
    "xylitol": "Thresholds: Merck Veterinary Manual, xylitol toxicosis (dogs: >100 mg/kg hypoglycemia, "
               ">500 mg/kg liver failure).",
    "ibuprofen": "Conservative triage cut-offs; Merck Veterinary Manual figures for dogs are higher (GI 100–125, "
                 "renal 175–300, CNS >400 mg/kg).",
    "acetaminophen": "Conservative triage cut-offs; Merck Veterinary Manual: dogs show signs above 100 mg/kg, cats "
                     "usually 40–50 (some at 10).",
}

# ---------------------------------------------------------------- mechanisms and warnings
_METHYLXANTHINE = (
    "Theobromine and caffeine block adenosine receptors and raise calcium inside heart and muscle cells: agitation, "
    "a fast heart rate, arrhythmias and, at high doses, seizures."
)
_OXALATE = (
    "Needle-like insoluble calcium oxalate crystals injure the mouth and throat when the plant is chewed. They do not "
    "harm the kidneys."
)
MECHANISMS = {
    "dark_chocolate": _METHYLXANTHINE,
    "milk_chocolate": _METHYLXANTHINE,
    "baking_chocolate": _METHYLXANTHINE,
    "xylitol": "In dogs it triggers a rapid, dose-dependent insulin release, so blood sugar crashes. High doses can "
               "also cause liver failure, by a mechanism that is not yet clear.",
    "ibuprofen": "Blocks the COX enzymes that make protective prostaglandins, injuring the stomach lining and "
                 "kidneys. Very high doses also affect the brain.",
    "grapes_raisins": "Not proven; tartaric acid is the proposed toxin. Dogs clear it poorly, so it can build up in "
                      "kidney tubule cells and cause acute kidney failure.",
    tx.TRUE_LILY: "An unidentified toxin damages the kidney tubules of cats, leading to acute kidney failure. Dogs "
                  "get only mild stomach upset.",
    "peace_lily": _OXALATE,
    "calla_lily": _OXALATE,
    "peruvian_lily": "Tulipalin A, a mild irritant: stomach upset after large amounts, with no kidney failure.",
    tx.VALLEY_LILY: "Cardiac glycosides block the sodium–potassium pump in heart muscle, causing arrhythmias and high "
                    "blood potassium.",
    "acetaminophen": "Once the liver's safe pathways are saturated a toxic metabolite builds up: damaged red cells "
                     "(methemoglobinemia), mainly in cats, and liver injury, mainly in dogs.",
}

_CAFFEINE = (
    "The math counts theobromine only. Caffeine also contributes to chocolate toxicosis (Merck), so the true "
    "methylxanthine dose is higher than shown."
)
_OXALATE_AIRWAY = "Breathing trouble from a swollen mouth or airway is uncommon but possible (FDA)."
WARNINGS: dict[str, tuple[str, ...]] = {
    "dark_chocolate": (_CAFFEINE,),
    "milk_chocolate": (_CAFFEINE,),
    "baking_chocolate": (_CAFFEINE,),
    "xylitol": (
        "Low blood sugar can start within 30 minutes, or be delayed 12–18 hours with some gums (Merck).",
        "Activated charcoal does not bind xylitol (Merck).",
    ),
    "ibuprofen": ("Cats are poisoned at about half the dog dose (Merck).",),
    "grapes_raisins": (
        "Triaged conservatively: any amount is urgent for a dog. Merck's rough risk figure is more than one grape or "
        "raisin per 4.5 kg (10 lb).",
    ),
    tx.TRUE_LILY: (
        "Cats: petals, leaves, pollen and vase water are all toxic, and a delay of 18 hours or more usually means "
        "irreversible kidney failure (FDA).",
    ),
    "peace_lily": (_OXALATE_AIRWAY,),
    "calla_lily": (_OXALATE_AIRWAY,),
    "peruvian_lily": ("Confirm the plant: an Easter, tiger, Asiatic or day lily is an emergency for cats.",),
    tx.VALLEY_LILY: ("Signs are expected within 2 hours and can last for days (Merck).",),
    "acetaminophen": ("Some cats show signs at 10 mg/kg (Merck). There is no safe home dose.",),
}


def urgency(tier: str | tx.Tier) -> str:
    return ACUITY[tx.Tier(tier).value]


def citations(toxin_key: str, species: str) -> list[dict]:
    texts = tx.er_sources(toxin_key, species) or REFERENCE_SOURCES[(toxin_key, species)]
    return [{"text": t, "url": next((url for name, url in CITATION_URLS if name in t), None)} for t in texts]


# ---------------------------------------------------------------- catalog
def _species_entry(tox: tx.Toxin, species: str) -> dict:
    independent = tox.any_exposure[species]
    er_from = next((b.start for b in tox.bands[species] if tx.TIER_RANK[b.tier] >= tx.TIER_RANK[tx.Tier.URGENT_ER]),
                   None)
    return {
        "doseIndependent": independent,
        # Lowest mg/kg that means "go to an ER"; null when no dose does, or when dose plays no part.
        "erFromMgKg": None if independent else er_from,
        "bands": [{"label": b.label, "start": b.start, "tier": b.tier.value, "urgency": urgency(b.tier),
                   "signs": b.signs} for b in tox.bands[species]],
        "citations": citations(tox.key, species),
    }


def _units(tox: tx.Toxin) -> list[dict]:
    dosed = not all(tox.any_exposure.values())
    return [{"unit": unit, "label": tx.UNIT_LABEL.get(unit, (unit, unit + "s"))[1],
             "mgPerUnit": round(mg, 2) if dosed else None} for unit, mg in tox.mg_per_unit.items()]


def catalog() -> dict:
    return {
        "count": len(tx.TOXINS),
        "urgency": URGENCY_LEGEND,
        "disclaimer": tx.DISCLAIMER,
        "toxins": [
            {
                "key": tox.key,
                "name": tox.name,
                "nameEs": tox.name_es,
                "compound": tox.compound,
                "organ": tox.organ,
                "mechanism": MECHANISMS[tox.key],
                "note": tox.note,
                # A check states this only when pieces are counted; the catalog always does.
                "warnings": [*WARNINGS[tox.key], *([tx.XYLITOL_ASSUMPTION] if tox.key == "xylitol" else [])],
                "thresholdNote": THRESHOLD_NOTES.get(tox.compound),
                "defaultUnit": tox.default_unit,
                "units": _units(tox),
                "species": {sp: _species_entry(tox, sp) for sp in ("dog", "cat")},
            }
            for tox in tx.TOXINS.values()
        ],
    }


# ---------------------------------------------------------------- what-if check
class CheckRequest(BaseModel):
    """Numbers must be real JSON numbers: no strings, booleans, NaN or Infinity in a dose calculation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    species: str = Field(max_length=20, description="dog or cat")
    toxin: str = Field(max_length=40, description="A key from /api/toxicology/catalog")
    weight_kg: float | None = Field(None, ge=MIN_WEIGHT_KG, le=MAX_WEIGHT_KG, strict=True, allow_inf_nan=False)
    amount: float | None = Field(None, ge=0, le=MAX_AMOUNT, strict=True, allow_inf_nan=False)
    unit: str | None = Field(None, max_length=20, description="Defaults to the toxin's default unit")
    minutes_since_ingestion: float | None = Field(None, ge=0, le=MAX_MINUTES, strict=True, allow_inf_nan=False)


class CheckError(ValueError):
    """A request that is well-formed but cannot be scored. ``field`` names the input at fault."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def check(req: CheckRequest) -> dict:
    species = tx.normalize_species(req.species)
    if species is None:
        raise CheckError("species", "species must be 'dog' or 'cat'")
    tox = tx.TOXINS.get(req.toxin)
    if tox is None:
        raise CheckError("toxin", f"toxin must be one of: {', '.join(tx.TOXINS)}")
    unit = req.unit or tox.default_unit
    # The engine falls back to the default unit for a model's sake; a reference check must never guess a unit.
    if unit not in tox.mg_per_unit:
        raise CheckError("unit", f"unit for {tox.key} must be one of: {', '.join(tox.mg_per_unit)}")
    if not tox.any_exposure[species]:
        for field in ("weight_kg", "amount"):
            if getattr(req, field) is None:
                raise CheckError(field, f"{field} is required: {tox.key} is scored by mg/kg")
    a = tx.assess(tox.key, species, req.weight_kg, req.amount, unit, req.minutes_since_ingestion)
    copied = (
        "toxin", "toxinName", "compound", "species", "weightKg", "weightLb", "amount", "unit", "minutesSinceIngestion",
        "anyExposure", "mgPerUnit", "totalMg", "doseMgKg", "formula", "assumption", "tier", "erRequired", "band",
        "expectedSigns", "nextThresholdMgKg", "emesis", "doNot", "erProtocol", "disclaimer",
    )
    return {
        **{key: a[key] for key in copied},
        "urgency": urgency(a["tier"]),
        "mechanism": MECHANISMS[tox.key],
        "warnings": list(WARNINGS[tox.key]),
        "thresholdNote": THRESHOLD_NOTES.get(tox.compound),
        "citations": citations(tox.key, species),
        "scope": SCOPE_NOTE,
    }
