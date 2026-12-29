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


# Only Lilium and Hemerocallis are true lilies. Every other "lily" is scored as its own plant.
TRUE_LILY = "lilies"
VALLEY_LILY = "lily_of_the_valley"
OXALATE_LILIES = ("peace_lily", "calla_lily")
LOOKALIKE_LILIES = (*OXALATE_LILIES, "peruvian_lily")  # never kidney toxic
PLANTS = (TRUE_LILY, VALLEY_LILY, *LOOKALIKE_LILIES)
PLANT_UNITS = ("leaf", "flower", "petal", "pollen")


def is_plant(toxin_key: str | None) -> bool:
    return toxin_key in PLANTS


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


def _plant(key: str, name: str, name_es: str, compound: str, band: Band, organ: str, note: str) -> Toxin:
    """A dose-independent plant: contact sets the tier, so only the unit names matter."""
    return Toxin(
        key=key, name=name, name_es=name_es, compound=compound, mg_per_unit=dict.fromkeys(PLANT_UNITS, 0),
        default_unit="leaf", bands={sp: (band,) for sp in ("dog", "cat")}, any_exposure={"dog": True, "cat": True},
        organ=organ, note=note,
    )


_OXALATE_BAND = Band("CALCIUM OXALATE · VET REVIEW", 0, Tier.VET_CALLBACK,
                     "drooling, pawing at the mouth, vomiting; swelling is uncommon")
_OXALATE_NOTE = "Not a true lily: insoluble calcium oxalates irritate the mouth and do not injure the kidneys."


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
        # Gum runs about 0.22-1.0 g per piece. Counting the high end errs towards the ER.
        mg_per_unit={"piece": 1000, "g": 1000, "tsp": 4000, "mg": 1},
        default_unit="piece",
        bands={
            "dog": (
                Band("SUB-THRESHOLD", 0, Tier.VET_CALLBACK, "may be none; watch for weakness or wobbling"),
                Band("HYPOGLYCEMIA", 100, Tier.CRITICAL_ER, "weakness, wobbling, seizures as soon as 30 min"),
                Band("HEPATIC NECROSIS", 500, Tier.CRITICAL_ER, "low blood sugar, then liver failure in 24-48 h"),
            ),
            # Merck: the toxicosis is reported in dogs only, so a cat needs neither weight nor dose.
            "cat": (Band("NOT A KNOWN CAT RISK", 0, Tier.SAFE_MONITOR, "none from xylitol itself"),),
        },
        any_exposure={"dog": False, "cat": True},
        organ="metabolic/hepatic",
        note="Dogs only: Merck links more than 100 mg/kg to hypoglycemia and more than 500 mg/kg to liver failure.",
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
    "peace_lily": _plant(
        "peace_lily", "peace lily (Spathiphyllum)", "lirio de la paz (Spathiphyllum)",
        "insoluble calcium oxalate crystals", _OXALATE_BAND, "oral/airway", _OXALATE_NOTE,
    ),
    "calla_lily": _plant(
        "calla_lily", "calla lily (Zantedeschia)", "cala (Zantedeschia)",
        "insoluble calcium oxalate crystals", _OXALATE_BAND, "oral/airway", _OXALATE_NOTE,
    ),
    "peruvian_lily": _plant(
        "peruvian_lily", "Peruvian lily (Alstroemeria)", "lirio del Perú (Alstroemeria)", "tulipalin A",
        Band("MILD GI ONLY", 0, Tier.SAFE_MONITOR, "mild vomiting or diarrhea after a large amount"),
        "GI", "Not a true lily: no kidney failure in cats.",
    ),
    "lily_of_the_valley": _plant(
        "lily_of_the_valley", "lily of the valley (Convallaria majalis)", "lirio de los valles (Convallaria)",
        "cardiac glycosides",
        Band("EMERGENCY · CARDIAC GLYCOSIDES", 0, Tier.CRITICAL_ER, "vomiting, weakness, abnormal heart rhythm"),
        "cardiac", "Dangerous to dogs and cats: signs are expected within 2 hours.",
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

# ---------------------------------------------------------------- look-alike lilies and xylitol
_MERCK_PLANTS = "Merck Veterinary Manual: Houseplants and Ornamentals Toxic to Animals"
_FDA_LILIES = "U.S. FDA: Lovely Lilies and Curious Cats"
_OXALATE_SOURCES = (
    f"{_MERCK_PLANTS} (insoluble calcium oxalates; no renal injury).",
    f"{_FDA_LILIES} (peace and calla lilies are not true lilies).",
)
_PLANT_SOURCES: dict[str, tuple[str, ...]] = {
    "peace_lily": _OXALATE_SOURCES,
    "calla_lily": _OXALATE_SOURCES,
    # Neither Merck nor the FDA names tulipalin A, so it carries its own reference.
    "peruvian_lily": (
        f"{_FDA_LILIES} (mild stomach upset after large amounts; no kidney failure).",
        f"{_MERCK_PLANTS} (Alstroemeria is not a true lily).",
        "Tulipalin A in Peruvian lily: PubMed 36446113 (a human dermatology review).",
    ),
    "lily_of_the_valley": (
        f"{_MERCK_PLANTS} (Convallaria majalis, cardiac glycosides).",
        f"{_FDA_LILIES} (very dangerous to cats and dogs).",
    ),
}
_MERCK_XYLITOL = "Merck Veterinary Manual: Xylitol Toxicosis in Dogs"
XYLITOL_SOURCES = (
    f"{_MERCK_XYLITOL} (>100 mg/kg hypoglycemia, >500 mg/kg liver injury).",
    "U.S. FDA: Paws Off Xylitol (also sold as birch sugar).",
)
XYLITOL_CAT_SOURCES = (f"{_MERCK_XYLITOL} (reported in dogs only; cats are not at risk).",)
XYLITOL_ASSUMPTION = "Assumes 1 g xylitol per piece, the high end of 0.22–1.0 g. Check the pack."

OXALATE_PROTOCOL = (
    "Remove plant pieces; rinse or wipe out the mouth (calcium-containing dairy helps clear crystals).",
    "Watch the airway: oxygen and airway support if the larynx swells.",
    "Supportive care. No renal protocol: insoluble oxalates do not injure the kidneys.",
)
PERUVIAN_PROTOCOL = (
    "Supportive care only: antiemetic and a bland diet if vomiting persists.",
    "No kidney protocol: not a true lily. Confirm the plant.",
)
CARDIAC_PROTOCOL = (
    "If no signs yet: vet-induced emesis and activated charcoal with cathartic; charcoal alone every 6–8 h, 3 doses.",
    "Monitor heart rhythm and potassium closely; IV fluids for circulation.",
    "Digoxin-specific Fab is the antidote; atropine for bradycardia, lidocaine for arrhythmias.",
)
XYLITOL_PROTOCOL = (
    "Hospitalize: blood glucose now, then every 1–2 h for at least 12 h; IV dextrose as needed.",
    "Vet-induced emesis only while clinically normal; activated charcoal does not bind xylitol.",
    "Liver enzymes every 24 h for at least 72 h.",
)
XYLITOL_HEPATIC_PROTOCOL = (
    "500 mg/kg or more: IV dextrose even if normoglycemic; baseline liver enzymes; consider hepatoprotectants.",
)


def er_protocol(toxin_key: str, species: str, dose: float | None) -> tuple[str, ...]:
    if toxin_key == TRUE_LILY:
        return FELINE_LILY_PROTOCOL if species == "cat" else ()
    if toxin_key == VALLEY_LILY:
        return CARDIAC_PROTOCOL
    if toxin_key in OXALATE_LILIES:
        return OXALATE_PROTOCOL
    if toxin_key == "peruvian_lily":
        return PERUVIAN_PROTOCOL
    if toxin_key == "xylitol" and dose is not None and dose >= 100:
        return XYLITOL_PROTOCOL + (XYLITOL_HEPATIC_PROTOCOL if dose >= 500 else ())
    return ()


def er_sources(toxin_key: str, species: str) -> tuple[str, ...]:
    if toxin_key == TRUE_LILY:
        return FELINE_LILY_SOURCES if species == "cat" else ()
    if toxin_key == "xylitol":
        return XYLITOL_SOURCES if species == "dog" else XYLITOL_CAT_SOURCES
    return _PLANT_SOURCES.get(toxin_key, ())


# ---------------------------------------------------------------- what did the caller name?
# Plants that get called "lily", most specific first. Each match is consumed, so "peace lily" is never also a true lily.
PLANT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern)) for key, pattern in (
        (VALLEY_LILY, r"lil(?:y|ies)[\s-]+of[\s-]+the[\s-]+valley|convallaria|lirios? de los valles|muguetes?"),
        ("peace_lily", r"peace[\s-]*lil(?:y|ies)|spathiphyllum|lirios? de (?:la )?paz|espatifil[oa]s?|cuna de mois[eé]s"),
        ("calla_lily", r"(?:calla|arum)[\s-]*lil(?:y|ies)|zantedeschia|\bcallas?\b|lirios? (?:cala|de agua)|\bcalas?\b|"
                       r"\balcatraz(?:es)?\b"),
        ("peruvian_lily", r"peruvian[\s-]*lil(?:y|ies)|al?stro?e?m[ae]rias?|inca[\s-]*lil(?:y|ies)|lil(?:y|ies) of the incas|"
                          r"(?:lirios?|azucenas?) (?:peruan[oa]s?|del per[uú])|astromelias?"),
        (TRUE_LILY, r"(?:(?:easter|tiger|asiatic|oriental|stargazer)[\s-]+)?(?:day[\s-]*)?(?:lily|lilies)|"
                    r"\bstargazers?\b|lilium|hemerocallis|lirios?|azucenas?"),
    )
)

# Gloriosa and flame lilies poison many organs and aren't in the calculator: they go straight to a vet.
FLAME_LILY_RE = re.compile(r"gloriosa(?:\s+lil(?:y|ies))?|(?:flame|glory)\s+lil(?:y|ies)", re.IGNORECASE)

# "My dog Lily" is a name, not a plant ("...on my cat lily pollen" still is one).
PET_NAMED_LILY_RE = re.compile(
    r"\b(my|our|mi) (dog|cat|puppy|kitten|kitty|perr[oa]|gat[oa]|perrit[oa]|gatit[oa]) lily\b"
    r"(?![\s-]*(?:of|pollen|petals?|lea(?:f|ves)|flowers?|vase|plants?|bouquet))"
)

# Only a denial of the plant itself ("not a peace lily") removes it. "She didn't eat the lily, just licked the
# pollen" is still a lily exposure.
DENIED_RE = re.compile(
    r"(?:\bnot|\bisn'?t|\bwasn'?t|\baren'?t|\b(?:there(?:'s| is| was| are)|we have|have|has) no|"
    r"\b(?:don'?t|doesn'?t|do not) have|\bno (?:es|era|son|tenemos))\s+"
    r"(?:(?:a|an|the|true|real|actual|actually|really|any|un|una|el|la|los|las)\s+)*$"
)

# Whole word only: "pale gums" and "her gum line" are anatomy, not chewing gum.
GUM_RE = re.compile(r"\b(?:chewing |bubble[\s-]?)?gum\b(?![\s-]*line)")

# Spoken/typed aliases of everything that isn't a plant, longest first so "dark chocolate" wins over "chocolate".
TOXIN_ALIASES: list[tuple[str, str]] = sorted(
    [
        ("dark chocolate", "dark_chocolate"), ("70%", "dark_chocolate"), ("chocolate amargo", "dark_chocolate"),
        ("chocolate negro", "dark_chocolate"), ("milk chocolate", "milk_chocolate"),
        ("chocolate con leche", "milk_chocolate"), ("baking chocolate", "baking_chocolate"),
        ("baker's chocolate", "baking_chocolate"), ("unsweetened chocolate", "baking_chocolate"),
        ("chocolate para hornear", "baking_chocolate"), ("chocolate", "dark_chocolate"),
        ("xylitol", "xylitol"), ("xilitol", "xylitol"), ("sugar-free gum", "xylitol"),
        ("sugar free gum", "xylitol"), ("sugarless gum", "xylitol"), ("gum", "xylitol"), ("chicle", "xylitol"),
        ("birch sugar", "xylitol"), ("wood sugar", "xylitol"), ("azúcar de abedul", "xylitol"),
        ("ibuprofen", "ibuprofen"), ("ibuprofeno", "ibuprofen"), ("advil", "ibuprofen"), ("motrin", "ibuprofen"),
        ("grape", "grapes_raisins"), ("raisin", "grapes_raisins"), ("uva", "grapes_raisins"), ("pasas", "grapes_raisins"),
        ("acetaminophen", "acetaminophen"), ("tylenol", "acetaminophen"), ("paracetamol", "acetaminophen"),
        ("acetaminofén", "acetaminophen"), ("acetaminofen", "acetaminophen"),
    ],
    key=lambda pair: -len(pair[0]),
)

# Which named exposure sets the case, most dangerous first. ``None`` stands for the non-plant toxin.
SEVERITY: dict[str, tuple[str | None, ...]] = {
    "cat": (VALLEY_LILY, TRUE_LILY, None, *LOOKALIKE_LILIES),
    "dog": (VALLEY_LILY, None, *OXALATE_LILIES, TRUE_LILY, "peruvian_lily"),
}

# Life-threatening red flags: an active one sends the call to a vet at once, whatever is known about toxin or weight.
CRITICAL_SIGNS = {"tremors", "seizure", "collapse", "unconscious", "difficulty breathing", "pale gums", "cyanosis",
                  "severe bleeding", "bloated abdomen"}
URGENT_SIGNS = {"racing heart", "vomiting blood", "wobbling", "lethargy", "facial swelling"}
MILD_SIGNS = {"vomiting", "diarrhea", "drooling", "restlessness", "mouth pain"}
NO_EMESIS_SIGNS = {"seizure", "collapse", "unconscious", "difficulty breathing", "tremors", "lethargy", "wobbling",
                   "cyanosis", "bloated abdomen"}


# Non-plant toxin priority when a caller reports a mixed ingestion (highest clinical risk first).
_NON_PLANT_PRIORITY: tuple[str, ...] = (
    "xylitol",
    "acetaminophen",
    "ibuprofen",
    "grapes_raisins",
    "baking_chocolate",
    "dark_chocolate",
    "milk_chocolate",
)


def find_all_other_toxins(text: str) -> list[str]:
    """Return all non-plant toxins named in ``text`` (skipping denied aliases), ordered highest clinical risk first."""
    low = PET_NAMED_LILY_RE.sub(r"\1 \2", text.lower())
    low = FLAME_LILY_RE.sub(" ", low)
    for _, pattern in PLANT_PATTERNS:
        low = pattern.sub(lambda m: " " * len(m.group()), low)
    matched: list[str] = []
    for alias, key in TOXIN_ALIASES:
        if alias == "gum":
            for m in GUM_RE.finditer(low):
                if not DENIED_RE.search(low[: m.start()]):
                    matched.append(key)
            low = GUM_RE.sub(lambda m: " " * len(m.group()), low)
        else:
            start = 0
            found_any = False
            while True:
                idx = low.find(alias, start)
                if idx == -1:
                    break
                found_any = True
                if not DENIED_RE.search(low[:idx]):
                    matched.append(key)
                start = idx + len(alias)
            if found_any:
                low = low.replace(alias, " " * len(alias))
    unique = list(dict.fromkeys(matched))
    order = {k: i for i, k in enumerate(_NON_PLANT_PRIORITY)}
    return sorted(unique, key=lambda k: order.get(k, len(order)))


def find_toxins(text: str) -> tuple[list[str], list[str], str | None]:
    """(plants named, plants denied, highest-risk non-plant toxin named)."""
    low = PET_NAMED_LILY_RE.sub(r"\1 \2", text.lower())
    low = FLAME_LILY_RE.sub(" ", low)
    named: list[str] = []
    denied: list[str] = []
    for key, pattern in PLANT_PATTERNS:
        for m in pattern.finditer(low):
            (denied if DENIED_RE.search(low[: m.start()]) else named).append(key)
        low = pattern.sub(lambda m: " " * len(m.group()), low)
    others = find_all_other_toxins(text)
    other = others[0] if others else None
    return list(dict.fromkeys(named)), list(dict.fromkeys(denied)), other


def primary_toxin(plants: Iterable[str], other: str | None, species: str | None) -> str | None:
    """The exposure to score. An unknown species is treated as a cat until the caller says otherwise."""
    named = set(plants)
    for key in SEVERITY[normalize_species(species) or "cat"]:
        if key is None:
            if other:
                return other
        elif key in named:
            return key
    return None


def resolve_toxin(text: str, species: str | None = None) -> str | None:
    plants, _, other = find_toxins(text)
    return primary_toxin(plants, other, species)


def is_dose_independent(toxin_key: str | None, species: str | None) -> bool:
    """True when any exposure sets the tier, so a mg/kg figure would be meaningless."""
    tox, sp = TOXINS.get(toxin_key or ""), normalize_species(species)
    return bool(tox and sp and tox.any_exposure[sp])


_GRAMS = {"mg": 0.001, "g": 1.0, "oz": 28.3495}


def mass_to_unit(tox: Toxin, amount: float, unit: str) -> tuple[float, str]:
    """A weighed amount in a unit this toxin is scored in: "1 g" of a drug is 1000 mg, never one tablet."""
    if unit in _GRAMS and unit not in tox.mg_per_unit:
        grams = amount * _GRAMS[unit]
        if "g" in tox.mg_per_unit:
            return grams, "g"
        if "mg" in tox.mg_per_unit:
            return grams * 1000, "mg"
    return amount, unit


def per_item_mg(tox: Toxin, size: float, size_unit: str) -> float:
    """mg of the compound in one item of a stated size.

    For a food ("100 g bar") the size is the weight of the food. For a drug ("800 mg tablet") it is the drug itself.
    """
    grams = size * _GRAMS[size_unit]
    return grams * tox.mg_per_unit["g"] if "g" in tox.mg_per_unit else grams * 1000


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
    species: str, minutes_since: float | None, symptoms: Iterable[str], caustic: bool, extra: Iterable[str] = ()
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
    contraindications.extend(extra)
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


def _plant_contraindications(toxin_key: str, species: str, symptoms: list[str]) -> list[str]:
    if toxin_key in OXALATE_LILIES:
        return ["Calcium oxalate crystals: vomiting drags them over the mouth and throat again."]
    if symptoms and (toxin_key == VALLEY_LILY or (toxin_key == "xylitol" and species == "dog")):
        return ["Signs already present: vomiting is only induced in a pet that is still clinically normal."]
    return []


DONT_EN_ROUTE = [
    "Do not induce vomiting unless a vet tells you to.",
    "No food, milk, oil or human medicine.",
    "Bring the wrapper or packaging.",
]
CAT_NO_EMESIS = "Do not make your cat vomit at home: no peroxide, salt or fingers down the throat."
LEAVE_NOW = "Leave for the emergency vet now."
NO_HOME_REMEDY = "No food, milk, oil or human medicine."


def owner_checklist(toxin_key: str, species: str, tier: Tier, symptoms: Iterable[str]) -> dict[str, list[str]]:
    """The DO / DON'T advice the owner is given, printed on the ER intake sheet."""
    go_now = TIER_RANK[tier] >= TIER_RANK[Tier.URGENT_ER]
    no_emesis = CAT_NO_EMESIS if species == "cat" else DONT_EN_ROUTE[0]
    aspiration = ["Don't force water or anything into a weak or shaking pet."] if set(symptoms) & NO_EMESIS_SIGNS else []
    if toxin_key == TRUE_LILY and species == "cat":
        return {
            "do": [
                LEAVE_NOW,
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
    if toxin_key == VALLEY_LILY:
        return {
            "do": [
                LEAVE_NOW,
                "Bring the plant, the vase or a photo of it.",
                "Tell the ER when it was chewed and any new signs.",
                "Keep your pet quiet on the way.",
            ],
            "dont": [
                f"Don't make your {species} vomit at home.",
                "Don't wait for symptoms: heart rhythm can change fast.",
                "No food, milk, oil or any medicine.",
                *aspiration,
            ],
        }
    if toxin_key in OXALATE_LILIES:
        return {
            "do": [
                LEAVE_NOW if go_now else "Get an urgent vet review today.",
                "Gently rinse or wipe the mouth with water, if your pet lets you.",
                "Go to the ER at once if the face or tongue swells or breathing is hard.",
                "Keep the plant tag and put the plant out of reach.",
            ],
            "dont": [
                f"Don't make your {species} vomit: the crystals would sting again.",
                "Don't squirt water down the throat.",
                NO_HOME_REMEDY,
                *aspiration,
            ],
        }
    if toxin_key == "peruvian_lily":
        return {
            "do": [
                LEAVE_NOW if go_now else "Watch for vomiting or diarrhea for 24 hours.",
                "Call a vet if vomiting keeps up.",
                "Check the tag: an Easter, tiger, Asiatic or day lily is an emergency for cats.",
                "Put the plant out of reach.",
            ],
            "dont": [no_emesis, NO_HOME_REMEDY, *aspiration],
        }
    if toxin_key == "xylitol" and species == "cat":
        return {
            "do": [
                LEAVE_NOW if go_now else "Watch for vomiting or tiredness.",
                "If a dog could have had any, get the dog to an ER now.",
                "Keep the pack and put the rest out of reach.",
            ],
            "dont": [no_emesis, NO_HOME_REMEDY, *aspiration],
        }
    if toxin_key == "xylitol":
        return {
            "do": [
                LEAVE_NOW if go_now else "Have a vet check blood sugar today.",
                "Bring the gum pack or product label." if go_now else "Watch for weakness or wobbling for 18 hours.",
                "Tell the vet it is xylitol (birch sugar), how much and when.",
                "Put the rest out of reach.",
            ],
            "dont": [
                no_emesis,
                "Don't wait for symptoms: blood sugar can drop fast.",
                "No food, syrup or medicine unless a vet tells you to.",
                *aspiration,
            ],
        }
    item = "the plant or a photo of it" if toxin_key == TRUE_LILY else "the wrapper or packaging"
    return {
        "do": [
            LEAVE_NOW if go_now else "Watch for vomiting, restlessness or weakness.",
            f"{'Bring' if go_now else 'Keep'} {item}.",
            "Note when it was eaten and any new signs.",
            "Put the rest of it out of reach.",
        ],
        "dont": [no_emesis, NO_HOME_REMEDY, *aspiration],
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
    also: Iterable[str] = (),
    size: float | None = None,
    size_unit: str | None = None,
) -> dict:
    """Score one exposure. Dose-independent toxins need neither weight nor amount and report no mg/kg.

    ``parts`` are the routes of a plant exposure (petal, pollen, vase water...). ``also`` are other exposures the
    caller named: they are flagged for the vet, and a second plant can only raise the tier.

    ``size`` is the stated strength or weight of each item ("800 mg" tablets, "100 g" bars). ``amount`` then counts
    items, and the total is count × size before it is divided by body weight.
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
    size = size if size and size > 0 and size_unit in _GRAMS and not independent else None
    if size is None and amount is not None:
        amount, unit = mass_to_unit(tox, amount, unit)
    if unit not in tox.mg_per_unit:
        unit = tox.default_unit
    symptoms = sorted(set(symptoms))
    # A model may send one route as a bare string; anything that isn't a known route is dropped.
    parts = [parts] if isinstance(parts, str) else list(parts)
    parts = [p for p in dict.fromkeys(parts) if p in LILY_ROUTES] if is_plant(toxin_key) else []
    also = [k for k in dict.fromkeys(also) if k in TOXINS and k != toxin_key]

    bands = tox.bands[sp]
    if independent:
        total_mg = dose = None
        counted = [format_amount(amount, unit)] if amount else []  # 0 means "nothing to count" (pollen, water)
        routes = counted + [p for p in parts if not (counted and p == unit)]
        amount_text = " + ".join(routes) or "amount not reported"
        formula = f"Any exposure: {amount_text} (dose-independent)"
        band = bands[0]
    else:
        per_mg = tox.mg_per_unit[unit] if size is None else per_item_mg(tox, size, size_unit)
        total_mg = amount * per_mg
        dose = total_mg / weight_kg
        if size is None:
            amount_text = format_amount(amount, unit)
            formula = f"{amount_text} × {per_mg:g} mg = {total_mg:.0f} mg ÷ {weight_kg:.2f} kg"
        else:
            single, plural = UNIT_LABEL.get(unit, (unit, unit + "s"))
            amount_text = f"{amount:g} × {size:g} {size_unit} {single if amount <= 1 else plural}"
            formula = f"{amount_text} = {total_mg:.0f} mg ÷ {weight_kg:.2f} kg"
        band = _band_for(bands, round(dose, 1))  # the tier always matches the figure that is shown
    dose_tier = band.tier
    floor = symptom_floor(symptoms)
    also_tier = max_tier(Tier.SAFE_MONITOR, *(TOXINS[k].bands[sp][0].tier for k in also if is_plant(k)))
    # Mixed non-plant exposures (e.g. ibuprofen + milk chocolate) can never safely reassure "monitor at home".
    mixed_floor = Tier.URGENT_ER if any(not is_plant(k) for k in also) else Tier.SAFE_MONITOR
    tier = max_tier(dose_tier, floor, also_tier, mixed_floor)
    escalated_by_symptoms = TIER_RANK[floor] > TIER_RANK[dose_tier]

    next_threshold = None if dose is None else next((b.start for b in bands if b.start > round(dose, 1)), None)
    scale_max = max(b.start for b in bands) * 1.5 if len(bands) > 1 else 1.0

    # A cat that also touched a true lily gets the kidney protocol, whatever else set the case.
    also_lily = sp == "cat" and TRUE_LILY in also
    protocol = er_protocol(toxin_key, sp, None if dose is None else round(dose, 1))
    sources = er_sources(toxin_key, sp)
    if also_lily:
        protocol += FELINE_LILY_PROTOCOL
        sources += tuple(s for s in FELINE_LILY_SOURCES if s not in sources)

    # Sweetener from a spoon or a lab label isn't gum.
    loose_xylitol = toxin_key == "xylitol" and unit != "piece"

    dont = list(DONT_EN_ROUTE)
    if sp == "cat":
        dont[0] = CAT_NO_EMESIS
    if is_plant(toxin_key):
        dont[2] = "Bring the plant or a photo of it."
    em = emesis_guidance(sp, minutes_since, symptoms, caustic or tox.caustic,
                         _plant_contraindications(toxin_key, sp, symptoms))
    for c in em["contraindications"]:
        if c not in dont:
            dont.append(c)

    return {
        "toxin": tox.key,
        "toxinName": "xylitol (birch sugar)" if loose_xylitol else tox.name,
        "toxinNameEs": "xilitol (azúcar de abedul)" if loose_xylitol else tox.name_es,
        "compound": tox.compound,
        "species": sp,
        "weightKg": None if weight_kg is None else round(weight_kg, 2),
        "weightLb": None if weight_kg is None else kg_to_lb(weight_kg),
        "amount": amount,
        "unit": unit if amount is not None else None,
        "amountText": amount_text,
        "exposureParts": parts,
        "alsoReported": [TOXINS[k].name for k in also],
        "mgPerUnit": None if independent else round(per_mg, 2),
        "itemSize": None if size is None else f"{size:g} {size_unit}",
        "totalMg": None if total_mg is None else round(total_mg, 1),
        "doseMgKg": None if dose is None else round(dose, 1),
        "formula": formula,
        "assumption": (XYLITOL_ASSUMPTION if toxin_key == "xylitol" and unit == "piece" and dose is not None
                       and size is None else ""),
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
        "needsDialysis": (tox.organ == "renal" or also_lily) and TIER_RANK[tier] >= TIER_RANK[Tier.URGENT_ER],
        "minutesSinceIngestion": minutes_since,
        "emesis": em,
        "doNot": dont,
        "checklist": owner_checklist(toxin_key, sp, tier, symptoms),
        "erProtocol": list(protocol),
        "sources": list(sources),
        "note": tox.note,
        "disclaimer": DISCLAIMER,
    }
