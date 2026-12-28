"""Conversation engines.

``mock``      deterministic slot-filling triage engine (default; works fully offline)
``anthropic`` Claude (claude-haiku-4-5) with native tool use
``openai``    GPT (gpt-4.1-mini) with function calling

All engines call the same audited tools; dose maths is never delegated to a model.
Real-model engines fall back to the mock engine for a turn if the API fails.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

from . import toxicology as tx
from .config import Settings
from .session import CallSession
from .tools import ToolRunner, compact, tool_schemas_anthropic, tool_schemas_openai

log = logging.getLogger("pawline.llm")

# --------------------------------------------------------------------------- parsing

NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "whole": 1, "a couple": 2,
    "a couple of": 2, "a few": 3, "half": 0.5, "half a": 0.5, "half an": 0.5, "half of": 0.5,
    "half of a": 0.5, "a half": 0.5, "a quarter": 0.25, "quarter": 0.25, "a quarter of": 0.25,
    "a quarter of a": 0.25, "quarter of a": 0.25,
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
    "ocho": 8, "nueve": 9, "diez": 10, "media": 0.5, "medio": 0.5,
}
_QTY = (
    r"(?P<qty>\d+(?:\.\d+)?|half(?: of)?(?: an?)?|a half|(?:a )?quarter(?: of)?(?: a)?|a couple(?: of)?|a few|"
    r"an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|whole|media|medio|una|un|uno|dos|tres|"
    r"cuatro|cinco|seis|siete|ocho|nueve|diez)"
)
UNIT_WORDS = {
    "bar": r"bars?|barras?|barritas?|tabletas? de chocolate",
    "oz": r"oz|ounces?|onzas?",
    "g": r"g|grams?|gramos?",
    "square": r"squares?|cuadritos?|cuadrados?",
    "piece": r"pieces?|sticks?|chicles?|piezas?|chiclets?",
    "tablet": r"tablets?|pills?|pastillas?|capsules?|caplets?|c[aá]psulas?",
    "grape": r"grapes?|uvas?",
    "raisin": r"raisins?|pasas?",
    "handful": r"handfuls?|puñados?",
    "leaf": r"leaf|leaves|hojas?",
    "flower": r"flowers?|flor(?:es)?",
    "petal": r"petals?|p[eé]talos?",
    "pollen": r"pollen|polen",
    "mg": r"mg|milligrams?|miligramos?",
}
_UNIT_ALT = "|".join(f"(?P<u_{k}>{v})" for k, v in UNIT_WORDS.items())
_ADJ = (
    r"(?:(?:big|small|large|little|whole|full|regular|extra[- ]strength|sugar[- ]free|dark|milk|baking|"
    r"chocolate|gum|easter|lily|grandes?|pequeñas?|de chocolate)\s+)"
)
AMOUNT_RE = re.compile(
    rf"\b{_QTY}\s+(?:(?:of|de)\s+)?(?:(?:a|an|the|his|her|my|their|una|un|la|el|mi)\s+)?{_ADJ}{{0,2}}(?:{_UNIT_ALT})\b",
    re.IGNORECASE,
)
DIRECT_TOXIN_RE = re.compile(
    rf"\b{_QTY}\s+(?:extra[- ]strength\s+)?(?P<tox>advil|motrin|ibuprofens?|tylenols?|acetaminophens?|grapes?|raisins?|lilies|lily)\b",
    re.IGNORECASE,
)
WEIGHT_RE = re.compile(
    r"(?P<n>\d+(?:\.\d+)?)\s*-?\s*(?P<u>lbs?|pounds?|libras?|kgs?|kilos?|kilograms?|kilogramos?)\b", re.IGNORECASE
)
TIME_RE = re.compile(
    r"(?P<n>\d+|half an?|an?|one|two|three|four|five|six|ten|fifteen|twenty|thirty|diez|quince|veinte|treinta|"
    r"una|un|dos|tres|media)\s*-?\s*"
    r"(?P<u>min(?:ute)?s?|minutos?|hours?|hrs?|horas?)",
    re.IGNORECASE,
)
TIME_WORDS = {"fifteen": 15, "twenty": 20, "thirty": 30, "quince": 15, "veinte": 20, "treinta": 30, "half an": 0.5,
              "half a": 0.5, "media": 0.5}
JUST_RE = re.compile(
    r"\b(just (?:ate|chewed|licked|bit|nibbled|drank|swallowed)|just now|right now|just got into|acaba de|ahorita|"
    r"hace un momento)\b", re.I,
)
# Routes of a true-lily exposure. Each one counts on its own in a cat, so they accumulate across turns.
LILY_PART_PATTERNS = {
    "petal": r"petals?|p[eé]talos?",
    "leaf": r"\bleaf\b|leaves|\bhojas?\b",
    "flower": r"flowers?(?!\s+(?:vase|water))|\bflor(?:es)?\b",
    "pollen": r"pollen|polen",
    "vase water": (
        r"vase[\s-]*water|water (?:from|in|out of|of) (?:(?:the|a|that|her|his|our) )?(?:\w+ )?vase|"
        r"(?:lick|drank|drink|sipp?|lapp?)\w* (?:from |out of )?(?:(?:the|a|that|our) )?(?:lily |flower )?vase|"
        r"agua (?:de|del) (?:(?:el|la) )?(?:florero|jarr[oó]n)|agua del? lirios?"
    ),
}
UNSURE_RE = re.compile(r"\b(?:not sure|don'?t know|not certain|no s[eé])\b", re.IGNORECASE)
# Only meaningful as answers to "did she get pollen on the fur, or drink from the vase?"
THE_WATER_RE = re.compile(r"\b(?:the|that|el|esa) (?:water|agua)\b(?!\s+(?:bowl|dish|fountain))")
YES_RE = re.compile(r"^\W*(?:yes|yeah|yep|yup|s[ií])\b")
PIN_RE = re.compile(r"\b(?:pin|code|c[oó]digo)\b\D{0,20}((?:\d\D?){4})", re.IGNORECASE)

SYMPTOM_PATTERNS = {
    "tremors": r"shak(?:e|es|ing|y)|trembl\w*|tremor\w*|tembl\w*|tiembl\w*|twitch\w*",
    "seizure": r"seiz\w*|convuls\w*",
    "collapse": r"collaps\w*|colaps\w*|passed out|desmay\w*",
    "unconscious": r"unconscious|won'?t wake|unresponsive|not responding|inconsciente",
    "difficulty breathing": r"can'?t breathe|trouble breathing|difficulty breathing|struggling to breathe|no puede respirar",
    "pale gums": r"pale gums|blue gums|enc[ií]as p[aá]lidas",
    "racing heart": r"racing heart|heart (?:is )?racing|coraz[oó]n acelerado",
    "vomiting blood": r"vomiting blood|blood in (?:his |her |the )?vomit",
    "wobbling": r"wobbl\w*|stumbl\w*|tambale\w*",
    "lethargy": r"letharg\w*|\bweak\b|d[eé]bil|deca[ií]d\w*",
    "facial swelling": r"swollen face|facial swelling|face is swollen|cara hinchada",
    "vomiting": r"vomit\w*|threw up|throwing up|v[oó]mit\w*|vomit[oó]",
    "diarrhea": r"diarr\w*",
    "drooling": r"drool\w*|babe\w*",
    "restlessness": r"restless\w*|\bhyper\b|inquiet\w*|agitad\w*",
}
NEGATION_RE = re.compile(r"\b(not|no|isn'?t|isnt|wasn'?t|without|sin|never)\b|n't\b", re.IGNORECASE)
NO_SYMPTOMS_RE = re.compile(
    r"\b(no symptoms|acting normal|acting fine|seems fine|seems okay|(?:he|she|it)(?:'?s| is) fine|sin s[ií]ntomas|est[aá] bien)\b",
    re.IGNORECASE,
)
DOG_RE = re.compile(
    r"\b(dog|dogs|canine|puppy|puppies|pup|perr[oa]s?|perrit[oa]|cachorr[oa]|retriever|labrador|lab|poodle|shepherd|beagle|terrier|"
    r"husky|bulldog|chihuahua|dachshund|corgi|pug|boxer|collie|doodle|spaniel)\b",
    re.IGNORECASE,
)
CAT_RE = re.compile(
    r"\b(cat|cats|feline|kitten|kittens|kitty|gat[oa]s?|gatit[oa]|siamese|shorthair|longhair|tabby|maine coon|persian|ragdoll|"
    r"bengal)\b",
    re.IGNORECASE,
)
# The animals themselves, as opposed to the "cat food" or "cat bed" the dog got into.
PET_OBJECT_RE = re.compile(
    r"\b(?:cat|dog|kitty|puppy)[\s-]+(?:food|treats?|bed|bowl|dish|toys?|tree|litter|door|flap|carrier)\b|"
    # "the dog's chocolate" is a possession; "my cat's eaten" is the cat.
    r"\b(?:cat|dog|kitty|puppy)['’]s\s+(?!(?:ate|eaten|got|gotten|been|chewed|licked|swallowed|drunk|had|also|just)\b)\w+|"
    r"\b(?:comida|cama|plato|juguete|arena) (?:de|del) (?:mi |la |el )?(?:gat[oa]|perr[oa])\b",
    re.IGNORECASE,
)
SPANISH_REQ_RE = re.compile(r"\b(espa[nñ]ol|spanish)\b", re.IGNORECASE)
ENGLISH_REQ_RE = re.compile(r"\b(english|ingl[eé]s)\b", re.IGNORECASE)
SPANISH_WORDS = {
    "mi", "perro", "perra", "gato", "gata", "comió", "comio", "se", "hace", "minutos", "ayuda", "por", "favor",
    "tiene", "está", "esta", "una", "barra", "media", "dos", "uvas", "pasas", "lirio", "temblando", "qué", "que",
    "pastillas", "chocolate", "ahora", "libras", "kilos", "y", "de", "el", "la", "es",
}
ENGLISH_WORDS = {"my", "the", "he", "she", "ate", "just", "and", "is", "of", "a", "dog", "cat", "minutes", "ago", "wait"}
CORRECTION_RE = re.compile(r"\b(actually|wait|correction|i mean|not .{1,20}|en realidad|espera|perd[oó]n|no fue)\b", re.I)
THANKS_RE = re.compile(r"\b(thank you|thanks|bye|goodbye|gracias|adi[oó]s)\b", re.IGNORECASE)
EMERGENCY_RE = re.compile(r"\b(emergency|emergencia)\b", re.IGNORECASE)


def _qty(word: str) -> float | None:
    w = word.strip().lower()
    try:
        return float(w)
    except ValueError:
        return NUMBER_WORDS.get(w)


def _negated(text: str, start: int, window: int = 14) -> bool:
    before = text[max(0, start - window):start]
    before = re.split(r"[,.;!?—–]", before)[-1]
    return bool(NEGATION_RE.search(before))


@dataclass
class Parsed:
    species: str | None = None
    weight_kg: float | None = None
    toxin: str | None = None
    amount: float | None = None
    unit: str | None = None
    minutes_ago: float | None = None
    symptoms: set[str] = field(default_factory=set)
    parts: list[str] = field(default_factory=list)
    no_symptoms: bool = False
    pin: str | None = None
    correction: bool = False
    thanks: bool = False
    emergency: bool = False


def animals_mentioned(text: str) -> set[str]:
    """Species named as animals (words or breeds), ignoring negations and the other pet's belongings."""
    low = PET_OBJECT_RE.sub(" ", text.lower())
    return {sp for sp, rx in (("dog", DOG_RE), ("cat", CAT_RE))
            if any(not _negated(low, m.start()) for m in rx.finditer(low))}


def parse_utterance(text: str) -> Parsed:
    p = Parsed()
    low = text.lower()

    m = PIN_RE.search(text)
    if m:
        p.pin = re.sub(r"\D", "", m.group(1))[:4]

    if DOG_RE.search(low):
        p.species = "dog"
    elif CAT_RE.search(low):
        p.species = "cat"

    wm = WEIGHT_RE.search(low)
    if wm:
        n = float(wm.group("n"))
        unit = wm.group("u")
        p.weight_kg = tx.lb_to_kg(n) if unit.startswith(("lb", "pound", "libra")) else round(n, 2)

    p.toxin = tx.resolve_toxin(low)
    # "My dog ate a lily, and so did my cat": the cat decides.
    if p.toxin == "lilies" and "cat" in animals_mentioned(low):
        p.species = "cat"

    for am in AMOUNT_RE.finditer(low):
        if _negated(low, am.start()):
            continue
        unit = next(k[2:] for k, v in am.groupdict().items() if k.startswith("u_") and v)
        p.amount, p.unit = _qty(am.group("qty")), unit
        break
    if p.amount is None:
        for dm in DIRECT_TOXIN_RE.finditer(low):
            if _negated(low, dm.start()):
                continue
            tox_word = dm.group("tox")
            p.amount = _qty(dm.group("qty"))
            if tox_word.startswith(("grape",)):
                p.unit = "grape"
            elif tox_word.startswith("raisin"):
                p.unit = "raisin"
            elif tox_word.startswith("lil"):
                # "A lily" names the plant, not a part: don't invent "1 leaf" for the vet.
                p.amount = None
                continue
            else:
                p.unit = "tablet"
            break
    if "extra strength" in low or "extra-strength" in low:
        p.unit = "extra_strength"

    tm = TIME_RE.search(low)
    if tm:
        raw = tm.group("n")
        n = TIME_WORDS.get(raw) or _qty(raw) or 1
        p.minutes_ago = n * 60 if tm.group("u").startswith(("h", "hora")) else n
    elif JUST_RE.search(low):
        p.minutes_ago = 5

    for part, pattern in LILY_PART_PATTERNS.items():
        for pm in re.finditer(pattern, low):
            # "Not sure if she drank it" is still a possible exposure, not a denial.
            before = UNSURE_RE.sub(" ", low[:pm.start()])
            if not _negated(before, len(before), window=30):
                p.parts.append(part)
                break

    if NO_SYMPTOMS_RE.search(low):
        p.no_symptoms = True
    for name, pattern in SYMPTOM_PATTERNS.items():
        for sm in re.finditer(pattern, low):
            if not _negated(low, sm.start()):
                p.symptoms.add(name)
                break
    if "vomiting blood" in p.symptoms:
        p.symptoms.discard("vomiting")

    p.correction = bool(CORRECTION_RE.search(low))
    p.thanks = bool(THANKS_RE.search(low))
    p.emergency = bool(EMERGENCY_RE.search(low))
    return p


def detect_language_switch(text: str, current: str) -> str | None:
    low = text.lower()
    is_es = current.lower().startswith("es")
    if not is_es and SPANISH_REQ_RE.search(low):
        return "es-US"
    if is_es and ENGLISH_REQ_RE.search(low):
        return "en-US"
    words = re.findall(r"[a-záéíóúñü']+", low)
    if len(words) >= 4 and not is_es:
        es_hits = sum(w in SPANISH_WORDS for w in words)
        en_hits = sum(w in ENGLISH_WORDS for w in words)
        if es_hits >= 3 and es_hits > en_hits * 2:
            return "es-US"
    return None


def coerce_unit(toxin: str, unit: str | None) -> str | None:
    if unit is None:
        return None
    units = tx.TOXINS[toxin].mg_per_unit
    if unit in units:
        return unit
    if "square" in units and unit in {"piece", "tablet"}:
        return "square"
    if "tablet" in units and unit in {"piece"}:
        return "tablet"
    if "piece" in units and unit in {"tablet", "square"}:
        return "piece"
    return tx.TOXINS[toxin].default_unit


# --------------------------------------------------------------------------- turns

@dataclass
class AgentTurn:
    actions: list[dict] = field(default_factory=list)

    def say(self, text: str) -> None:
        self.actions.append({"type": "say", "text": text})

    def language(self, code: str) -> None:
        self.actions.append({"type": "language", "code": code})

    def end(self, handoff_data: dict | None) -> None:
        self.actions.append({"type": "end", "handoffData": handoff_data})

    @property
    def text(self) -> str:
        return " ".join(a["text"] for a in self.actions if a["type"] == "say")

    @property
    def ends(self) -> bool:
        return any(a["type"] == "end" for a in self.actions)


NUM_EN = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
NUM_ES = {1: "una", 2: "dos", 3: "tres", 4: "cuatro", 5: "cinco", 6: "seis", 7: "siete", 8: "ocho", 9: "nueve", 10: "diez"}
UNIT_EN = {
    "bar": ("bar", "bars"), "oz": ("ounce", "ounces"), "g": ("gram", "grams"), "square": ("square", "squares"),
    "piece": ("piece", "pieces"), "tablet": ("tablet", "tablets"), "extra_strength": ("extra-strength tablet", "extra-strength tablets"),
    "grape": ("grape", "grapes"), "raisin": ("raisin", "raisins"), "handful": ("handful", "handfuls"),
    "leaf": ("leaf", "leaves"), "flower": ("flower", "flowers"), "petal": ("petal", "petals"), "pollen": ("dusting of pollen", "dustings of pollen"),
    "mg": ("milligram", "milligrams"), "tsp": ("teaspoon", "teaspoons"), "box": ("box", "boxes"),
}
UNIT_ES = {
    "bar": ("barra", "barras"), "oz": ("onza", "onzas"), "g": ("gramo", "gramos"), "square": ("cuadrito", "cuadritos"),
    "piece": ("chicle", "chicles"), "tablet": ("pastilla", "pastillas"), "extra_strength": ("pastilla extra fuerte", "pastillas extra fuertes"),
    "grape": ("uva", "uvas"), "raisin": ("pasa", "pasas"), "handful": ("puñado", "puñados"), "leaf": ("hoja", "hojas"),
    "flower": ("flor", "flores"), "petal": ("pétalo", "pétalos"), "pollen": ("algo de polen", "algo de polen"),
    "mg": ("miligramo", "miligramos"), "tsp": ("cucharadita", "cucharaditas"), "box": ("caja", "cajas"),
}
BAND_EN = {
    "SAFE": "safe", "MILD GI": "mild stomach-upset", "CARDIAC": "cardiac", "SEIZURE / CRITICAL": "seizure-risk",
    "SUB-THRESHOLD": "sub-threshold", "HYPOGLYCEMIA": "low-blood-sugar", "HEPATIC FAILURE": "liver-failure",
    "GI ULCER": "stomach-ulcer", "RENAL": "kidney-injury", "CNS / CRITICAL": "neurologic, critical",
    "HEPATIC / MetHb": "liver and blood toxicity", "ANY DOSE": "dangerous-at-any-dose", "METHEMOGLOBINEMIA": "methemoglobinemia",
}
BAND_ES = {
    "SAFE": "seguro", "MILD GI": "de malestar digestivo leve", "CARDIAC": "cardíaco", "SEIZURE / CRITICAL": "de riesgo de convulsiones",
    "SUB-THRESHOLD": "bajo el umbral", "HYPOGLYCEMIA": "de hipoglucemia", "HEPATIC FAILURE": "de falla hepática",
    "GI ULCER": "de úlcera gástrica", "RENAL": "de daño renal", "CNS / CRITICAL": "neurológico crítico",
    "HEPATIC / MetHb": "de toxicidad hepática", "ANY DOSE": "peligroso a cualquier dosis", "METHEMOGLOBINEMIA": "de metahemoglobinemia",
}
SYMPTOM_EN = {"tremors": "shaking", "seizure": "a seizure", "collapse": "collapse", "difficulty breathing": "trouble breathing"}
SYMPTOM_ES = {"tremors": "los temblores", "seizure": "las convulsiones", "collapse": "el colapso", "difficulty breathing": "la dificultad para respirar"}


def amount_phrase(amount: float, unit: str, es: bool = False) -> str:
    names = (UNIT_ES if es else UNIT_EN).get(unit, (unit, unit + "s"))
    if amount == 0.5:
        return f"media {names[0]}" if es else f"half a {names[0]}"
    if amount == 0.25:
        return f"un cuarto de {names[0]}" if es else f"a quarter of a {names[0]}"
    if float(amount).is_integer():
        n = int(amount)
        word = (NUM_ES if es else NUM_EN).get(n, str(n))
        if n == 1:
            word = "una" if es else "one"
        return f"{word} {names[0] if n == 1 else names[1]}"
    return f"{amount:g} {names[1]}"


def spoken_case(case_id: str) -> str:
    return case_id.replace("-", " ")


class BaseEngine:
    name = "base"

    # --- DTMF is always deterministic (a PIN never goes through a model) ---
    def on_dtmf(self, s: CallSession, digit: str, tools: ToolRunner) -> AgentTurn | None:
        if digit == "*":
            s.pin_buffer = ""
            return None
        if not digit.isdigit():
            return None
        if s.pet is not None:
            return None
        s.pin_buffer += digit
        if len(s.pin_buffer) < 4:
            return None
        pin, s.pin_buffer = s.pin_buffer, ""
        return self.pin_turn(s, pin, tools)

    def pin_turn(self, s: CallSession, pin: str, tools: ToolRunner) -> AgentTurn:
        turn = AgentTurn()
        res = tools.call("lookup_pet_record", {"pin": pin})
        es = s.is_spanish
        if res.get("found"):
            pet = res["pet"]
            first = pet["owner"].split()[0]
            he = {"male": "he", "female": "she"}.get(pet["sex"], "they")
            extra = ""
            if pet.get("allergies"):
                extra = (f", con alergia a {pet['allergies'].lower()} en su expediente" if es
                         else f", and I see a {pet['allergies'].lower().rstrip('s')} allergy on file")
            elif pet.get("chronic"):
                extra = (f", con {pet['chronic'].lower()} en su expediente" if es
                         else f", with {pet['chronic'].lower()} on file")
            if es:
                turn.say(
                    f"Gracias, {first}. Tengo a {pet['name']}, {pet['breed']} de {pet['weightLb']:g} libras, "
                    f"{pet['age']}{extra}. ¿Qué comió, cuánto, y hace cuánto tiempo?"
                )
            else:
                turn.say(
                    f"Thanks, {first}. I have {pet['name']}, your {pet['weightLb']:g}-pound {pet['breed'].lower()}, "
                    f"{pet['age']} old{extra}. What did {he} eat, how much, and about when?"
                )
            if self.ready(s):
                follow = self.assess_turn(s, tools, correction=False)
                turn.actions.extend(follow.actions)
        elif res.get("speciesMismatch"):
            pet, mine = res["pet"], s.slots.species
            es_name = {"dog": "perro", "cat": "gato"}
            turn.say(
                f"Ese PIN es de {pet['name']}, un {es_name[pet['species']]}. Dejo ese expediente aparte y sigo con su "
                f"{es_name[mine]}." if es else
                f"That PIN is for {pet['name']}, a {pet['species']}. I'm leaving that record aside and staying with "
                f"your {mine}."
            )
            if s.transfer_pending:
                turn.actions.extend(self.complete_transfer(s, tools).actions)
        elif res.get("locked"):
            n = res.get("retryInSeconds", 60)
            turn.say(
                f"Demasiados intentos. El PIN queda bloqueado por {n} segundos. No lo necesita: dígame la especie, "
                "el peso y qué comió su mascota."
                if es else
                f"That's too many attempts, so PIN entry is locked for {n} seconds. You don't need it: just tell me "
                "your pet's species, weight, and what they ate."
            )
        else:
            n = res.get("attemptsRemaining", 0)
            turn.say(
                f"Ese PIN no coincide. Le quedan {n} intentos. También puede decirme la especie y el peso."
                if es else
                f"That PIN didn't match. You have {n} {'try' if n == 1 else 'tries'} left. "
                "You can also just tell me your pet's species and weight."
            )
        return turn

    def ready(self, s: CallSession) -> bool:
        sl = s.slots
        if not (sl.species and sl.toxin):
            return False
        # A cat's lily (or a dog's grapes) is scored on contact alone: never hold it up for weight or amount.
        if tx.is_dose_independent(sl.toxin, sl.species):
            return True
        return bool(sl.weight_kg) and sl.amount is not None

    def complete_transfer(self, s: CallSession, tools: ToolRunner) -> AgentTurn:
        """Warm-transfer a case that was held for one exposure-history question."""
        turn = AgentTurn()
        res = tools.call("escalate_er_vet_handoff", {"reason": "CRITICAL_ER feline true-lily exposure"})
        clinic = (s.case or {}).get("erClinicName")
        if s.is_spanish:
            go = f"Vaya a {clinic} ahora" if clinic else "Vaya a urgencias veterinarias ahora"
            turn.say(f"De acuerdo. {go} y no le provoque el vómito. Le estoy conectando ahora con el veterinario de "
                     "urgencias de guardia. No cuelgue.")
        else:
            go = f"Head to {clinic} now" if clinic else "Head to an emergency vet now"
            turn.say(f"Okay. {go}, and don't make your cat vomit on the way. I'm connecting you to the on-call "
                     "emergency vet right now. Please stay on the line.")
        turn.end(res.get("handoffData"))
        return turn

    def greeting(self, s: CallSession) -> str:
        return (
            "Pawline pet emergency line. I'm an educational triage aid, and a licensed vet makes the final call. "
            "Enter your 4-digit clinic PIN, or tell me what your pet ate. Para español, diga español."
        )

    def handle_prompt(self, s: CallSession, text: str, tools: ToolRunner) -> AgentTurn:
        turn = AgentTurn()
        switched = detect_language_switch(text, s.language)
        if switched:
            s.language = switched
            turn.language(switched)
        self.guard_species(s, text)
        inner = self.respond(s, text, tools, switched=bool(switched))
        turn.actions.extend(inner.actions)
        return turn

    def guard_species(self, s: CallSession, text: str) -> None:
        """A record describes one animal: never score a cat with a dog's weight and thresholds, or the reverse.

        A lily only ever moves towards the cat rules (missing a cat can kill it; over-triaging a dog costs a visit).
        For anything else the caller must name an exposure and only the other species, not the pet on file.
        """
        current = s.slots.species
        other = {"dog": "cat", "cat": "dog"}.get(current or "")
        mentioned = animals_mentioned(text)
        if other not in mentioned:
            return
        toxin = tx.resolve_toxin(text)
        if (toxin or s.slots.toxin) == "lilies":
            if other != "cat":
                return
        elif not toxin or current in mentioned or (s.pet and s.pet["name"].lower() in text.lower()):
            return
        s.pet = None
        sl = s.slots
        sl.species, sl.weight_kg, sl.amount, sl.unit, sl.parts, sl.symptoms = other, None, None, None, [], set()
        s.add_system(f"Different animal: the record on file does not apply to this {other}")

    def respond(self, s: CallSession, text: str, tools: ToolRunner, switched: bool = False) -> AgentTurn:
        raise NotImplementedError

    def assess_turn(self, s: CallSession, tools: ToolRunner, correction: bool) -> AgentTurn:
        raise NotImplementedError


class MockTriageEngine(BaseEngine):
    """Deterministic, offline triage engine that drives the same six tools."""

    name = "mock"

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock

    def respond(self, s: CallSession, text: str, tools: ToolRunner, switched: bool = False) -> AgentTurn:
        p = parse_utterance(text)
        es = s.is_spanish
        turn = AgentTurn()

        if p.pin and s.pet is None:
            return self.pin_turn(s, p.pin, tools)

        low = text.lower()
        if any(not _negated(low, m.start()) for m in tx.LOOKALIKE_LILY_RE.finditer(low)):
            return self.lookalike_lily_turn(s, tools)

        sl = s.slots
        before = (sl.toxin, sl.amount, sl.unit, sl.species, sl.weight_kg, tuple(sorted(sl.symptoms)), tuple(sl.parts))
        if s.pet is None:
            # A second, unaffected animal never turns a cat's lily case into a dog's.
            if p.species and not (sl.species == "cat" and p.species == "dog" and (p.toxin or sl.toxin) == "lilies"):
                sl.species = p.species
            if p.weight_kg:
                sl.weight_kg = p.weight_kg
        if p.toxin:
            # "chocolate" alone should not overwrite a more specific chocolate already captured.
            if not (p.toxin == "dark_chocolate" and sl.toxin in {"milk_chocolate", "baking_chocolate"}
                    and "dark" not in text.lower() and "70" not in text):
                sl.toxin = p.toxin
        if p.amount is not None:
            sl.amount = p.amount
            sl.unit = coerce_unit(sl.toxin, p.unit) if sl.toxin else p.unit
        elif sl.toxin and sl.unit:
            sl.unit = coerce_unit(sl.toxin, sl.unit)
        new_parts = [x for x in p.parts if x not in sl.parts]
        if p.minutes_ago is not None:
            earlier = sl.minutes_since(self.clock())
            # A second lily contact doesn't restart the clock: the treatment window runs from the first one.
            if not (sl.toxin == "lilies" and new_parts and earlier is not None and earlier > p.minutes_ago):
                sl.minutes_ago, sl.reported_at = p.minutes_ago, self.clock()
        if p.no_symptoms:
            sl.symptoms = set()
        sl.symptoms |= p.symptoms
        if s.transfer_pending:
            new_parts += self.exposure_answer(s, low, sl.parts + new_parts)
        sl.parts += new_parts
        after = (sl.toxin, sl.amount, sl.unit, sl.species, sl.weight_kg, tuple(sorted(sl.symptoms)), tuple(sl.parts))
        # The species guard runs before this turn, so also compare against the animal the case was opened for.
        changed = before != after or (s.case is not None and s.case["species"] != sl.species)

        # Whatever the caller says next, the owed transfer happens now, with anything new added first.
        if s.transfer_pending and (not changed or self.ready(s)):
            return self.assess_turn(s, tools, correction=True) if changed else self.complete_transfer(s, tools)

        if switched and not changed and not p.pin:
            turn.say(
                "Claro, seguimos en español. Marque su PIN de cuatro dígitos, o dígame qué comió su mascota, "
                "cuánto, y hace cuánto tiempo." if es else
                "Sure, we'll continue in English. Enter your 4-digit PIN, or tell me what your pet ate."
            )
            return turn

        critical_now = bool(sl.symptoms & tx.CRITICAL_SIGNS)
        if critical_now and not sl.toxin:
            res = tools.call("escalate_er_vet_handoff", {"reason": "critical signs: " + ", ".join(sorted(sl.symptoms))})
            turn.say(
                "Esto es una emergencia. Le estoy conectando ahora con el veterinario de urgencias de guardia. "
                "Si puede, dígale qué pudo haber comido. No cuelgue." if es else
                "This is an emergency. I'm connecting you to the on-call emergency vet right now. If you can, tell "
                "them what your pet may have eaten. Please stay on the line."
            )
            turn.end(res.get("handoffData"))
            return turn

        if s.case is not None and not changed:
            if p.thanks:
                clinic = s.case["erClinicName"]
                turn.say(
                    f"De nada. Su tarjeta de cuidados tiene todo. Si algo cambia, vaya a {clinic} o vuelva a llamar. Cuídense."
                    if es else
                    f"You're welcome. Your care card has everything. If anything changes, head to {clinic} or call back. Take care."
                )
                turn.end(None)
                return turn
            turn.say(self.recap(s))
            return turn

        if not sl.species:
            if sl.toxin == "lilies":
                turn.say("Los lirios pueden ser mortales para los gatos. ¿Es un gato o un perro?" if es else
                         "Lilies can be deadly to cats. Is this a cat or a dog?")
                return turn
            turn.say("¿Es perro o gato, y cuánto pesa más o menos?" if es else
                     "I can help. Is this a dog or a cat, and roughly how much does your pet weigh?")
            return turn
        if not sl.weight_kg and not tx.is_dose_independent(sl.toxin, sl.species):
            turn.say("¿Cuánto pesa, en libras o kilos, más o menos?" if es else
                     "About how much does your pet weigh, in pounds or kilos?")
            return turn
        if not sl.toxin:
            if p.thanks:
                turn.say("De nada. Llame cuando quiera." if es else "You're welcome. Call back any time.")
                turn.end(None)
                return turn
            turn.say("¿Qué comió, y hace cuánto tiempo?" if es else
                     "What did your pet eat or get into, and about how long ago?")
            return turn
        if not self.ready(s):
            unit = (UNIT_ES if es else UNIT_EN).get(tx.TOXINS[sl.toxin].default_unit, ("unidad", "unidades"))[1]
            turn.say(f"¿Cuánto comió, más o menos? Por ejemplo, cuántas {unit}." if es else
                     f"Roughly how much did your pet eat? For example, how many {unit}?")
            return turn

        return self.assess_turn(s, tools, correction=s.case is not None)

    @staticmethod
    def exposure_answer(s: CallSession, low: str, known: list[str]) -> list[str]:
        """Routes implied by the answer to the exposure question: "the water" after "the vase", or a bare "yes"."""
        if "vase water" in known:
            return []
        if any(not _negated(low, m.start(), window=30) for m in THE_WATER_RE.finditer(low)):
            return ["vase water"]
        asked = next((t for t in reversed(s.transcript) if t["role"] == "agent"), None)
        # A "yes" only answers the question if the caller heard it: a barge-in rolls the question back.
        heard = asked is not None and not asked.get("rolledBack")
        if heard and YES_RE.search(low) and not set(known) & {"pollen", "pollen or vase water"}:
            return ["pollen or vase water"]
        return []

    def lookalike_lily_turn(self, s: CallSession, tools: ToolRunner) -> AgentTurn:
        """Lily of the valley and flame lilies poison the heart and organs; the true-lily rule must not score them."""
        turn = AgentTurn()
        res = tools.call("escalate_er_vet_handoff", {
            "reason": "lily of the valley or flame lily: dangerous, not a true lily, not in the calculator",
        })
        turn.say(
            "Esa planta no es un lirio verdadero y puede ser muy peligrosa por otra razón, así que no voy a adivinar. "
            "No le provoque el vómito. Le estoy conectando ahora con el veterinario de urgencias de guardia. No cuelgue."
            if s.is_spanish else
            "That plant isn't a true lily, and it can be very dangerous in its own way, so I won't guess. Don't make "
            "your pet vomit. I'm connecting you to the on-call emergency vet right now. Please stay on the line."
        )
        turn.end(res.get("handoffData"))
        return turn

    # -------------------------------------------------------------- pipeline
    def assess_turn(self, s: CallSession, tools: ToolRunner, correction: bool) -> AgentTurn:
        sl = s.slots
        turn = AgentTurn()
        es = s.is_spanish
        prev = s.case
        amount = sl.amount
        if amount is None and not tx.is_dose_independent(sl.toxin, sl.species):
            amount = 1
        risk = tools.call("calculate_toxin_risk", {
            "toxin": sl.toxin, "amount": amount,
            "unit": sl.unit or tx.TOXINS[sl.toxin].default_unit,
            "minutes_since_ingestion": sl.minutes_since(self.clock()), "symptoms": sorted(sl.symptoms),
        })
        if not risk.get("ok"):
            turn.say("No pude calcular la dosis. Dígame otra vez qué comió y cuánto." if es else
                     "I couldn't calculate that dose. Tell me again what your pet ate and how much.")
            return turn
        tier = tx.Tier(risk["tier"])
        tools.call("find_nearest_er_clinics", {
            "needs_dialysis": risk["needsDialysis"], "needs_oxygen": tier == tx.Tier.CRITICAL_ER,
        })
        reason = None
        if prev is not None and not correction:
            reason = "Clinic record added by PIN"
        elif prev is not None:
            bits = []
            if prev["species"] != risk["species"]:
                bits.append(f"species {prev['species']} → {risk['species']}")
            if prev.get("toxinName") and prev["toxinName"] != risk["toxinName"]:
                bits.append(f"substance {prev['toxinName']} → {risk['toxinName']}")
            if prev["amount"] != risk["amountText"]:
                noun = "exposure" if risk["anyExposure"] else "amount"
                bits.append(f"{noun} {prev['amount']} → {risk['amountText']}")
            new_signs = sorted(set(risk["symptoms"]) - set(prev["symptoms"].split(", ")))
            if risk["symptoms"] and new_signs:
                bits.append("new signs: " + ", ".join(new_signs))
            reason = "Caller correction (barge-in): " + ("; ".join(bits) or "details updated")
        case_res = tools.call("create_or_update_triage_case", {"reason": reason or "Initial triage"})
        tools.call("send_sms_care_card", {})
        critical = tier == tx.Tier.CRITICAL_ER
        # A cat's first lily report: ask once about pollen and vase water (the vet needs the full history),
        # then transfer on the caller's next words or after a short silence.
        ask_history = (prev is None and risk["toxin"] == "lilies" and risk["species"] == "cat"
                       and "vase water" not in risk["exposureParts"] and not risk["symptoms"])
        handoff = None
        if critical and not ask_history:
            why = "CRITICAL_ER " + (f"{risk['doseMgKg']} mg/kg" if not risk["anyExposure"] else risk["band"])
            if risk["symptoms"]:
                why += "; signs: " + ", ".join(risk["symptoms"])
            handoff = tools.call("escalate_er_vet_handoff", {"reason": why})
        # A different animal is a fresh warning, not an amendment of the last one.
        amended = correction and prev is not None and prev["species"] == risk["species"]
        turn.say(self.compose(s, risk, case_res.get("case") or s.case, amended=amended, ask_history=ask_history))
        if handoff is not None:
            turn.end(handoff.get("handoffData"))
        return turn

    def compose(self, s: CallSession, a: dict, case: dict, amended: bool, ask_history: bool = False) -> str:
        if a["toxin"] == "lilies" and a["species"] == "cat":
            return self.compose_feline_lily(s, a, case, amended, ask_history)
        es = s.is_spanish
        pet = s.pet or {}
        species = a["species"]
        name = pet.get("name") or (("su perro" if species == "dog" else "su gato") if es else
                                   ("your dog" if species == "dog" else "your cat"))
        sex = pet.get("sex")
        him = {"male": "him", "female": "her"}.get(sex, "them")
        tier = tx.Tier(a["tier"])
        clinic = s.recommended_clinic or {}
        cname, dist, wait = clinic.get("name", "the nearest ER"), clinic.get("distance_mi"), clinic.get("wait_min")
        case_sp = spoken_case(case["caseId"])
        bay = case["erBayCode"].replace("-", " ")
        amt = "" if a["amount"] is None else amount_phrase(a["amount"], a["unit"], es)
        band = (BAND_ES if es else BAND_EN).get(a["band"], a["band"].lower())
        toxin_name = a["toxinNameEs"] if es else a["toxinName"]

        if es:
            if a["anyExposure"] and tier != tx.Tier.SAFE_MONITOR:
                dose = f"Con {toxin_name} no hay una cantidad segura para {'gatos' if species == 'cat' else 'perros'}, así que la dosis no importa aquí."
            elif a["anyExposure"]:
                dose = f"En perros, {toxin_name} solo causa malestar digestivo leve."
            else:
                dose = (f"{amt.capitalize()} de {toxin_name} son unos {a['totalMg']:.0f} miligramos de {a['compound']}, "
                        f"o sea {a['doseMgKg']} miligramos por kilo para {name}, que pesa {a['weightKg']} kilos.")
            signs = [SYMPTOM_ES[x] for x in a["symptoms"] if x in SYMPTOM_ES]
            sign_clause = f", y {signs[0]} son una señal de alarma" if signs else ""
            if tier == tx.Tier.CRITICAL_ER:
                if amended:
                    lead_in = (f"Entendido, eso cambia las cosas. {dose} " if a["anyExposure"] else
                               f"Entendido, {amt} de {toxin_name} lo cambia todo. Son {a['totalMg']:.0f} miligramos, "
                               f"{a['doseMgKg']} miligramos por kilo, ")
                    return (f"{lead_in}"
                            f"{'Está ' if a['anyExposure'] else ''}en el rango {band}{sign_clause}. Actualicé el caso {case_sp} a la revisión {case['revision']}, "
                            f"prioridad uno, bahía {bay} en {cname}, y le envié la actualización por mensaje. No le provoque el vómito. "
                            "Le estoy conectando ahora con el veterinario de urgencias de guardia. No cuelgue.")
                return (f"{dose} Está en el rango {band}{sign_clause}. Esto es una emergencia. Abrí el caso {case_sp} con prioridad uno, "
                        f"bahía {bay} en {cname}, a {dist} millas, y le envié los detalles. No le provoque el vómito. "
                        "Le estoy conectando ahora con el veterinario de urgencias de guardia. No cuelgue.")
            lead = "Gracias por la corrección. " if amended else ""
            opened = f"Actualicé el caso {case_sp} a la revisión {case['revision']}" if amended else f"Abrí el caso {case_sp}"
            if tier == tx.Tier.URGENT_ER:
                return (f"{lead}{dose} Está en el rango {band}, así que {name} necesita ver a un veterinario de urgencias ahora. "
                        f"{cname} está a {dist} millas, con unos {wait} minutos de espera, y le reservé la bahía {bay}. "
                        f"No le provoque el vómito ni le dé nada por la boca. {opened} y le envié la dirección y la dosis exacta.")
            if tier == tx.Tier.VET_CALLBACK:
                return (f"{lead}{dose} Está en el rango {band}. No necesita urgencias en este minuto, pero un veterinario de guardia "
                        f"le llamará en 30 minutos. No le dé comida, leche ni medicinas, y no le provoque el vómito. "
                        f"{opened} y le envié una tarjeta de cuidados; {cname} está a {dist} millas si empeora.")
            nxt = a.get("nextThresholdMgKg")
            below = f"Está por debajo de la línea de {nxt:g} miligramos por kilo, así que por ahora " if nxt else "Por ahora "
            return (f"{lead}{dose} {below}es un caso para vigilar en casa. Observe si hay vómito, inquietud o corazón acelerado "
                    f"en las próximas 6 a 12 horas. Por favor no le provoque el vómito en casa. {opened} y le envié una tarjeta "
                    f"de cuidados con la sala de urgencias 24 horas más cercana, {cname}, a {dist} millas, por si algo cambia.")

        if a["anyExposure"] and tier != tx.Tier.SAFE_MONITOR:
            dose = f"With {toxin_name}, there is no safe amount for {'cats' if species == 'cat' else 'dogs'}, so the dose doesn't matter here."
        elif a["anyExposure"]:
            dose = f"In dogs, {toxin_name} only causes a mild stomach upset."
        else:
            dose = (f"{amt[0].upper() + amt[1:]} of {toxin_name} is about {a['totalMg']:.0f} milligrams of {a['compound']}, "
                    f"which works out to {a['doseMgKg']} milligrams per kilogram for {name} at {a['weightKg']} kilos.")
        signs = [SYMPTOM_EN[x] for x in a["symptoms"] if x in SYMPTOM_EN]
        sign_clause = f", and {signs[0]} is a red-flag sign" if signs else ""
        if tier == tx.Tier.CRITICAL_ER:
            if amended:
                lead_in = (f"Understood, that changes things. {dose} That's " if a["anyExposure"] else
                           f"Understood, {amt} of {toxin_name} changes everything. That's {a['totalMg']:.0f} milligrams of "
                           f"{a['compound']}, {a['doseMgKg']} milligrams per kilogram, ")
                return (f"{lead_in}in the {band} range{sign_clause}. I've upgraded case {case_sp} "
                        f"to revision {case['revision']}, priority one, bay {bay} at {cname}, and texted you the update. "
                        "Do not induce vomiting. I'm connecting you to the on-call emergency vet right now. Please stay on the line.")
            return (f"{dose} That's in the {band} range{sign_clause}. This is an emergency. I've opened case {case_sp} at priority one, "
                    f"holding bay {bay} at {cname}, {dist} miles away, and texted you the details. Do not induce vomiting. "
                    "I'm connecting you to the on-call emergency vet right now. Please stay on the line.")
        lead = "Thanks for the correction. " if amended else ""
        opened = f"I've updated case {case_sp} to revision {case['revision']}" if amended else f"I've opened case {case_sp}"
        if tier == tx.Tier.URGENT_ER:
            return (f"{lead}{dose} That's in the {band} range, so {name} needs to be seen at an emergency vet now. {cname} is "
                    f"{dist} miles away with a wait of about {wait} minutes, and I'm holding intake bay {bay} for you. Don't induce "
                    f"vomiting or give anything by mouth on the way. {opened} and texted the address and the exact dose for the triage nurse.")
        if tier == tx.Tier.VET_CALLBACK:
            return (f"{lead}{dose} That's in the {band} range. {name[0].upper() + name[1:]} doesn't need the ER this minute, but an "
                    f"on-call vet should call you back within 30 minutes. Don't give food, milk, or any human medicine, and don't make "
                    f"{him} vomit unless the vet says so. {opened} and texted a care card; {cname} is {dist} miles away if things get worse.")
        nxt = a.get("nextThresholdMgKg")
        below = (f"That's below the {nxt:g} milligram per kilogram line where mild signs start, so this is a monitor-at-home case for now."
                 if nxt else "This is a monitor-at-home case for now.")
        return (f"{lead}Okay. {dose} {below} Watch for vomiting, restlessness, or a racing heart over the next 6 to 12 hours. "
                f"Please don't try to make {him} vomit at home. {opened} and texted you a care card with the nearest 24-hour ER, "
                f"{cname}, {dist} miles away, in case anything changes.")

    def compose_feline_lily(self, s: CallSession, a: dict, case: dict, amended: bool, ask_history: bool) -> str:
        es = s.is_spanish
        pet = s.pet or {}
        amended = amended and case["revision"] > 1  # a turn that changed nothing on file isn't an update
        clinic = s.recommended_clinic or {}
        cname, dist = clinic.get("name", "the nearest ER"), clinic.get("distance_mi")
        case_sp = spoken_case(case["caseId"])
        bay = case["erBayCode"].replace("-", " ")
        minutes = a.get("minutesSinceIngestion")
        vase = "vase water" in a["exposureParts"]
        pollen = "pollen" in a["exposureParts"]
        if es:
            name = pet.get("name") or "su gato"
            cap = name[0].upper() + name[1:]
            if amended:
                what = "El agua del florero también es exposición al lirio" if vase else "Eso se suma a la exposición al lirio"
                when = "" if minutes is None else f", y el primer contacto fue hace unos {minutes:.0f} minutos"
                return (f"Entendido. {what}{when}. {cap} necesita descontaminación en urgencias ahora y al menos 48 horas "
                        "de suero intravenoso para proteger los riñones. No le provoque el vómito en casa. Actualicé el "
                        f"caso {case_sp} a la revisión {case['revision']} y le envié la actualización. Le estoy conectando "
                        "ahora con el veterinario de urgencias de guardia. No cuelgue.")
            opening = (f"{cap} tuvo contacto con un lirio. En los gatos cualquier parte de un lirio verdadero, incluso "
                       "el polen o el agua del florero, puede causar falla de los riñones: es una emergencia roja, "
                       "crítica. No le provoque el vómito en casa. ")
            where = "" if ask_history else f" en {cname}"  # the clinic was just named in "vaya a"
            opened = f"Abrí el caso {case_sp} con prioridad uno, bahía {bay}{where}, y le envié los detalles. "
            if ask_history:
                asks = "¿bebió agua del florero?" if pollen else "¿tiene polen encima o bebió agua del florero?"
                return f"{opening}Vaya a {cname} ahora, a {dist} millas. {opened}Una pregunta mientras se prepara: {asks}"
            return (f"{opening}Necesita descontaminación en urgencias ahora y al menos 48 horas de suero intravenoso. "
                    f"{opened}Le estoy conectando ahora con el veterinario de urgencias de guardia. No cuelgue.")
        name = pet.get("name") or "your cat"
        cap = name[0].upper() + name[1:]
        her = {"male": "him", "female": "her"}.get(pet.get("sex"), "your cat")
        she = {"male": "he", "female": "she"}.get(pet.get("sex"), "your cat")
        if amended:
            what = "Vase water counts as a lily exposure too" if vase else "That adds to the lily exposure"
            when = "" if minutes is None else f", and the first contact was about {minutes:.0f} minutes ago"
            return (f"Understood. {what}{when}. {cap} needs decontamination at the ER now, then at least 48 hours of IV "
                    f"fluids to protect the kidneys. Do not make {her} vomit at home. I've updated case {case_sp} to "
                    f"revision {case['revision']} and texted you the update. I'm connecting you to the on-call emergency "
                    "vet right now. Please stay on the line.")
        opening = (f"{cap} has had a lily exposure. In cats any part of a true lily, even pollen or vase water, can "
                   f"cause kidney failure, so this is a red, critical emergency. Do not make {her} vomit at home. ")
        where = "there" if ask_history else f"at {cname}"  # the clinic was just named in "head to"
        opened = f"I've opened case {case_sp} at priority one, holding bay {bay} {where}, and texted you the details. "
        if ask_history:
            asks = "drink from the vase?" if pollen else "get pollen on the fur, or drink from the vase?"
            return (f"{opening}Head to {cname} now, {dist} miles away. {opened}One question while you get ready: did "
                    f"{she} also {asks}")
        return (f"{opening}{cap} needs decontamination at the ER now, then at least 48 hours of IV fluids. {opened}"
                "I'm connecting you to the on-call emergency vet right now. Please stay on the line.")

    def recap(self, s: CallSession) -> str:
        c = s.case
        es = s.is_spanish
        if c.get("doseMgKg") is None:
            tier = c["tier"].replace("_", " ")
            return (f"El caso {spoken_case(c['caseId'])} sigue en {tier}. La sala es {c['erClinicName']}, en "
                    f"{c['erClinicAddress']}. Dígame si algo cambia, como vómito o decaimiento." if es else
                    f"Case {spoken_case(c['caseId'])} is still {tier.lower()}. The ER is {c['erClinicName']} at "
                    f"{c['erClinicAddress']}. Tell me right away if anything changes, like vomiting or hiding.")
        if es:
            return (f"El caso {spoken_case(c['caseId'])} sigue en {c['tier'].replace('_', ' ')}, {c['doseMgKg']} miligramos por kilo. "
                    f"La sala más cercana es {c['erClinicName']}, en {c['erClinicAddress']}. Dígame si algo cambia, como vómito o temblores.")
        return (f"Case {spoken_case(c['caseId'])} is still {c['tier'].replace('_', ' ').lower()}, at {c['doseMgKg']} milligrams per kilogram. "
                f"The nearest ER is {c['erClinicName']} at {c['erClinicAddress']}. Tell me right away if anything changes, like vomiting or shaking.")


# --------------------------------------------------------------------------- real LLMs

SYSTEM_PROMPT = """You are Pawline, a calm after-hours pet poison triage voice agent on a phone call.
Rules:
- You are an educational triage aid, not a veterinarian. Say so if asked for a diagnosis.
- NEVER estimate a dose yourself. Always call calculate_toxin_risk and quote its doseMgKg and tier. A null doseMgKg
  means the toxin is dose-independent: say any exposure counts and never invent a number.
- NEVER tell the caller to induce vomiting. Repeat contraindications from the tool result when relevant.
- After calculating: call find_nearest_er_clinics, create_or_update_triage_case, then send_sms_care_card.
- If the caller corrects anything (amount, symptoms), recalculate and call create_or_update_triage_case again.
- For CRITICAL_ER, tremors/shaking, seizures, collapse, or any lily exposure in a cat, call escalate_er_vet_handoff
  and tell the caller you are connecting them to the on-call emergency vet.
- Speak in short plain sentences for text-to-speech. No markdown, lists, or emoji. Under 90 words.
- Reply in {language_name}.
- "[caller interrupted]" marks where the caller cut you off; they did not hear the rest.
Current call state (JSON): {state}
"""


def _state_for_llm(s: CallSession) -> str:
    a = s.assessment or {}
    return json.dumps({
        "language": s.language,
        "pet": s.pet,
        "slots": {"species": s.slots.species, "weightKg": s.slots.weight_kg, "toxin": s.slots.toxin,
                  "amount": s.slots.amount, "unit": s.slots.unit, "symptoms": sorted(s.slots.symptoms),
                  "lilyExposure": s.slots.parts},
        "transferOwed": s.transfer_pending,
        "assessment": {k: a.get(k) for k in ("doseMgKg", "tier", "band", "totalMg")} if a else None,
        "case": {k: (s.case or {}).get(k) for k in ("caseId", "revision", "tier", "erBayCode")} if s.case else None,
        "pinLocked": s.pin_locked_until > time.time(),
    }, default=str)


class _ModelEngine(MockTriageEngine):
    max_rounds = 6

    def __init__(self, settings: Settings, clock: Callable[[], float] = time.time, client: httpx.Client | None = None):
        super().__init__(clock)
        self.settings = settings
        self.client = client or httpx.Client(timeout=20)

    def system(self, s: CallSession) -> str:
        return SYSTEM_PROMPT.format(
            language_name="Spanish" if s.is_spanish else "English", state=_state_for_llm(s)
        )

    def respond(self, s: CallSession, text: str, tools: ToolRunner, switched: bool = False) -> AgentTurn:
        handoff_before, owed = s.handoff, s.transfer_pending
        try:
            reply = self._run(s, tools)
        except Exception as exc:  # degrade gracefully, never drop the caller
            log.warning("%s engine failed, using deterministic fallback: %s", self.name, exc)
            return super().respond(s, text, tools, switched)
        turn = AgentTurn()
        turn.say(reply.strip() or ("Un momento, por favor." if s.is_spanish else "One moment, please."))
        if owed and s.transfer_pending and s.handoff is handoff_before:
            # The model didn't transfer a feline lily case on the caller's second turn: the code does.
            turn.actions.extend(self.complete_transfer(s, tools).actions)
            return turn
        if s.handoff is not None and s.handoff is not handoff_before:
            turn.end(s.handoff["handoffData"])
        return turn

    def _history(self, s: CallSession) -> list[dict]:
        return [m for m in s.history[-16:] if m["content"]]

    def _run(self, s: CallSession, tools: ToolRunner) -> str:
        raise NotImplementedError


class AnthropicEngine(_ModelEngine):
    name = "anthropic"

    def _run(self, s: CallSession, tools: ToolRunner) -> str:
        messages: list[dict] = [{"role": m["role"], "content": m["content"]} for m in self._history(s)]
        while messages and messages[0]["role"] != "user":
            messages.pop(0)
        for _ in range(self.max_rounds):
            r = self.client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.settings.anthropic_api_key or "", "anthropic-version": "2023-06-01"},
                json={"model": self.settings.anthropic_model, "max_tokens": 600, "system": self.system(s),
                      "tools": tool_schemas_anthropic(), "messages": messages},
            )
            r.raise_for_status()
            data = r.json()
            blocks = data.get("content", [])
            uses = [b for b in blocks if b.get("type") == "tool_use"]
            if not uses:
                return " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            messages.append({"role": "assistant", "content": blocks})
            results = []
            for b in uses:
                res = tools.call(b["name"], b.get("input") or {})
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": compact(res)})
            messages.append({"role": "user", "content": results})
        raise RuntimeError("tool loop did not converge")


class OpenAIEngine(_ModelEngine):
    name = "openai"

    def _run(self, s: CallSession, tools: ToolRunner) -> str:
        messages: list[dict] = [{"role": "system", "content": self.system(s)}] + [
            {"role": m["role"], "content": m["content"]} for m in self._history(s)
        ]
        for _ in range(self.max_rounds):
            r = self.client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key or ''}"},
                json={"model": self.settings.openai_model, "messages": messages, "tools": tool_schemas_openai(),
                      "temperature": 0.2},
            )
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return msg.get("content") or ""
            messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
            for c in calls:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                res = tools.call(c["function"]["name"], args)
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": compact(res)})
        raise RuntimeError("tool loop did not converge")


def make_engine(settings: Settings, clock: Callable[[], float] = time.time) -> BaseEngine:
    provider = settings.llm_provider
    if provider == "anthropic" and settings.anthropic_api_key:
        return AnthropicEngine(settings, clock)
    if provider == "openai" and settings.openai_api_key:
        return OpenAIEngine(settings, clock)
    if provider not in {"mock", ""}:
        log.warning("LLM_PROVIDER=%s without an API key; using the deterministic mock engine", provider)
    return MockTriageEngine(clock)
