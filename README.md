# PAWLINE

**24/7 multilingual pet poison & after-hours vet emergency voice triage on Twilio ConversationRelay.**
Twilio Voice AI Hackathon · Track 1: The Voice AI Agent.

![Pawline triage console after Biscuit's barge-in: the 4-step journey bar, Rev 2 critical escalation, the held ER bay and what changed since Rev 1](docs/screenshot-console.png)

It is 11:30 PM. A caller says *"Biscuit just ate three bars of 70% dark chocolate!"*
A receptionist can't do `mg/kg` toxicology in their head, and a generic chatbot will guess. Pawline:

1. answers the call on Twilio ConversationRelay (Google Neural2, `en-US` and `es-US`),
2. verifies the pet by a 4-digit clinic PIN on the keypad (DTMF, accepted even while the agent is talking),
3. computes the exact dose with a deterministic toxicology engine: `1026 mg ÷ 18.00 kg = 57.0 mg/kg → URGENT_ER`,
4. opens case **PAW-4091 Rev 1**, holds an ER intake bay and texts a care card,
5. when the owner **cuts in** (*"¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's
   shaking!"*), rolls back the TTS the caller never heard, recalculates to `86.7 mg/kg → CRITICAL_ER`, amends the case to
   **Rev 2** with a field-by-field diff and re-sends the SMS,
6. ends the relay with `handoffData`, and Twilio's `<Connect action>` dials the on-call ER veterinarian, who hears a
   **private whisper briefing** before the owner is bridged,
7. writes the same case up as an **SBAR brief** the ER team can copy, and a **1-page intake sheet** they can print.

> Pawline is an educational triage aid. It never diagnoses, never tells a caller to induce vomiting, and always routes
> the decision to a licensed veterinarian.

## What's new in v2.5

- **Invisible characters can no longer split a secret past redaction.** Zero-width spaces, soft hyphens, byte-order
  marks, bidi marks and every other Unicode format or default-ignorable character are removed before phone numbers,
  Twilio SIDs and model keys are matched, in both `Export Audit Log (.json)` (server) and `Export SBAR (.md)` (browser).
- **Removing one can't hide a secret either.** `Call` + zero-width space + `206-555-0123` would otherwise become
  `Call206-555-0123`, which no longer looks like a number on its own, so text that carried a hidden character is matched
  without word-boundary guards.
- **English and Spanish text stays as written:** accents, `¿`, `¡`, `º` and `½` are untouched.
- The [demo script](docs/DEMO_SCRIPT.md) now walks through the Toxin Guide and both exports.

## What's new in v2.4

- **Toxin Guide (header button): check the engine in one click.** A live what-if dose check over the same deterministic
  engine the voice agent uses, plus all 12 modeled toxins side by side for dogs and cats. It opens on the case on screen,
  so Biscuit's `86.7 mg/kg · RED` can be re-derived. Each answer shows the arithmetic, `GREEN` / `AMBER` / `RED`
  urgency, mechanism, emesis contraindications and linked Merck Veterinary Manual / FDA sources. No language model.
- **Two reference endpoints:** `GET /api/toxicology/catalog` and `POST /api/toxicology/check`.
- **Redacted SBAR Markdown (`Export SBAR (.md)` in the intake sheet preview)** for an EHR note or a Slack thread. Phone
  numbers, tokens, PIN digits and the owner's name are removed, and record text is escaped.
- **The browser simulator is fenced off from phone calls.** `/ws/relay?sim=1` accepts only `SIM-…` session IDs (or none,
  and names one) and closes anything else, such as a Twilio `CA…` CallSid, with code `1008`. Browser calls also never
  replace a phone call on the operator's `live` feed, are evicted from memory first and never send a real SMS.
- **Audit export fix:** `Export Audit Log (.json)` now masks phone numbers a caller says or types with spaces, dashes or
  brackets (`206-555-0123`), not only `+E.164` ones. Clinic numbers are masked too.

## What's new in v2.3

- **False-lily clinical separation (Merck Vet Manual & U.S. FDA):** Only true *Lilium* / *Hemerocallis* lilies trigger
  feline acute kidney injury (`CRITICAL_ER`). **Peace lily (*Spathiphyllum*)** and **Calla lily (*Zantedeschia*)** now
  route as insoluble calcium oxalate oral irritants (`VET_CALLBACK`, no home emesis), **Peruvian lily (*Alstroemeria*)**
  routes as mild GI (`SAFE_MONITOR`), and **Lily of the valley (*Convallaria majalis*)** is a first-class `CRITICAL_ER`
  cardiac-glycoside emergency for both dogs and cats.
- **Weight-adjusted dog xylitol (*birch sugar* / sugar-free gum):** Aligned with Merck Veterinary Manual thresholds in
  dogs (`1.0 g` per piece high-end estimate; `≥100 mg/kg` acute hypoglycemia `CRITICAL_ER`, `≥500 mg/kg` hepatic necrosis
  `CRITICAL_ER`, and cat species guard noting toxicosis is reported in dogs only).
- **Redacted Wire & Audit Log export (`Export Audit Log (.json)`):** Download the live ConversationRelay frame log,
  tool latencies, revision history, and SBAR metadata directly from the Protocol Inspector (`GET /api/sessions/{id}/audit`).
  Redaction runs server-side (`server/audit.py`), masking DTMF digits, spoken PINs, phone numbers, and account tokens.

## What's in v2.2

- **A second real case: Mochi, cat, Easter lily (`?demo=2`).** Any true-lily contact in a cat is `CRITICAL_ER` on the
  first report: petal, leaf, pollen or vase water, at any weight, with no `mg/kg` shown because there is no safe dose.
  Pawline says to leave now, never to induce vomiting, and asks once about pollen and vase water. When the owner cuts in
  (*"¡Espera! Wait — she also licked the water in the lily vase, about thirty minutes ago!"*) the case becomes Rev 2,
  the plan is decontamination plus 48–72 h of IV fluids, and the call is transferred to the ER vet.
- **1-page Veterinary ER SBAR intake sheet**, previewed in the console as a white-paper document and printed from the
  same layout: acuity banner, species and weight, exact toxin math or the feline lily contraindication with citations,
  Rev 1 → Rev 2 trail, owner Do / Don't checklist and incoming ETA.
- **4-step journey bar**: Species & Intake → Toxin / Dose Eval → Barge-in Re-check → ER SBAR Handoff, driven only by
  what the engine has actually done. Step 4 opens the sheet.
- **Safety fixes found while adding Mochi:** dose-independent toxins (lily, grapes) no longer print invented `mg/kg`
  figures, a cat-lily caller is never asked for a weight first, lily of the valley or flame lily go straight to a vet
  instead of being scored as a true lily, and a cat mentioned on a dog's record (or the reverse) is never scored with the
  other animal's weight and thresholds.

![Mochi's 1-page Veterinary ER SBAR intake sheet: RED acuity banner, ETA, feline lily contraindication with Merck and FDA citations, IV fluid plan, Rev 1 to Rev 2 trail and owner checklist](docs/screenshot-sbar.png)

## Quick start (offline, no keys needed)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
(cd web && npm ci && npm run build)
.venv/bin/uvicorn server.main:app --port 8000 --workers 1
open http://localhost:8000            # or ?demo=1 (Biscuit) / ?demo=2 (Mochi) to run a guided replay
```

Pick **Biscuit** or **Mochi** in the header, click **Answer Line**, then follow the three triage cues under the keypad
(key the PIN, report the exposure, cut in). The browser line speaks the exact ConversationRelay wire protocol against
`/ws/relay?sim=1`, so it exercises the same server code as a phone call. The OS voice is **off by default**
(`OS Voice: Off` in the header): the simulator tracks speech timing for barge-in without playing robotic system TTS.
Real calls are voiced by Neural2.

For development with hot reload: `cd web && npm run dev` (proxies `/api`, `/ws` and `/twiml` to port 8000).

## Guided replays (`?demo=1`, `?demo=2`)

| | `?demo=1` | `?demo=2` |
|---|---|---|
| Patient | Biscuit · dog · 18.0 kg · PIN `2409` | Mochi · cat · 4.2 kg · PIN `6280` |
| First report | three bars of 70% dark chocolate | chewed a petal off an Easter lily |
| Rev 1 | 57.0 mg/kg, urgent | any exposure, critical |
| Barge-in | it was baking chocolate, and he's shaking | she also licked the lily vase water 30 minutes ago |
| Rev 2 | 86.7 mg/kg, critical, Lake Union | critical, IV fluid plan, Metro (dialysis-capable) |

Open the URL, or pick the case in the header and click **Demo Call ▶**. Each takes about 25 seconds and lands on the vet
handoff. Switching case while a replay is on screen plays the other one.

- It is not a recording. The browser sends real ConversationRelay frames to `/ws/relay?sim=1&demo=1` (or `demo=2`), and
  the tests check that the backend replays the same frame sequence.
- Each replay gets a fresh `SIM-DEMO-…` session with an in-memory database. It writes no case, audit row, SMS or PIN
  counter to the real database, uses no case number and never appears on the operator's `live` feed. Real calls ignore
  `demo=`.
- The replays are written for, and tested with, the default `mock` engine. A real model engine words and times its own
  turns.
- Line tones (ring, keypad, handoff chime) are WebAudio oscillators and stay silent until you click or press a key.
  Switch them off in the Protocol Inspector. **OS Voice** is off unless you turn it on.

## Vet ER handoff (SBAR)

Once a case is open, the **SMS & Vet Handoff** tab shows a Situation · Background · Assessment · Recommendation brief:
safety flags (no home emesis, contraindications, allergies), the engine's own dose arithmetic (or why no dose applies),
the Rev 1 → Rev 2 change, the held bay and an estimated drive time. **Copy SBAR Brief** puts it on the clipboard as plain
text.

**Open 1-page ER sheet** (or journey step 4) previews the intake sheet as a white page, and **Print Intake Sheet** prints
that same page on Letter or A4. A long call shrinks the type, and condenses a long revision trail, to stay on one page.

**Export SBAR (.md)**, in the same preview, saves `pawline-sbar-<case>.md`: signalment, species and weight, the dose math,
thresholds and their source, safety flags, a timeline in UTC with the estimated exposure time, the ER bay, ETA and the
owner checklist. It is built in the browser from the brief on screen. Before anything is written it removes phone numbers
(including spaced, dashed, fullwidth and invisible-character-split forms), Twilio SIDs, API keys, JWTs, simulator session
IDs, PIN digits and the owner's name, then escapes the text so a pet name or clinic record can't add a link, image,
heading or `@mention`.

Sources, as cited on the sheet:

- Chocolate and dog xylitol thresholds match the Merck Veterinary Manual. Pawline's ibuprofen and acetaminophen cut-offs are
  more conservative than Merck's figures, and the brief says so.
- Chocolate math counts theobromine only. Merck counts caffeine too, so the true methylxanthine dose is somewhat higher;
  the Toxin Guide says so on every chocolate check.
- Feline true lilies: the Merck Veterinary Manual covers nephrotoxicity of *Lilium* and *Hemerocallis*, decontamination
  and IV fluids at 2–3× maintenance for 48–72 hours
  ([Houseplants and Ornamentals Toxic to Animals](https://www.merckvetmanual.com/toxicology/poisonous-plants/houseplants-and-ornamentals-toxic-to-animals),
  [Principles of Toxicosis Treatment](https://www.merckvetmanual.com/toxicology/toxicology-introduction/principles-of-toxicosis-treatment-in-animals)).
  Its lily section does not mention pollen or vase water. Those, and the 18-hour treatment window, come from the FDA
  ([Lovely Lilies and Curious Cats](https://www.fda.gov/animal-veterinary/animal-health-literacy/lovely-lilies-and-curious-cats-dangerous-combination)).

For a cat's first lily report Pawline holds the warm transfer for one question about pollen and vase water. The caller's
next words transfer the call, whatever they are, and so does 45 seconds without a word from them. A first report that
already includes vase water or any sign transfers at once.

## Toxin Guide and reference API

![Toxin Guide over Biscuit's case: RED, 86.7 mg/kg, the dose arithmetic, mechanism, emesis advice and the Merck citation](docs/screenshot-toxin-guide.png)

**Toxin Guide** in the header recalculates as you type. The table lists, per species, the dose that means "go to an ER";
click a toxin to load it. The check is dose-only: on a live call, signs can raise the urgency, and when the case on screen
has signs the drawer names them as left out.

```bash
curl -s localhost:8000/api/toxicology/check -H 'Content-Type: application/json' \
  -d '{"species":"dog","weight_kg":10,"toxin":"xylitol","amount":1,"unit":"g","minutes_since_ingestion":20}'
# → "doseMgKg": 100.0, "urgency": "RED", "band": "HYPOGLYCEMIA", "citations": [...], "emesis": {...}
```

`species` and `toxin` are required (`toxin` is a key from the catalog). `weight_kg` (0.05–120) and `amount` are required
for mg/kg toxins and optional for any-exposure ones. `unit` defaults to the toxin's usual unit; a unit the toxin does not
have is a `422`, never a silent substitution. Numbers must be JSON numbers, unknown fields are refused, and a body that
is not JSON is a `400`. Both endpoints are public, read-only and never call a model.

## Real phone calls

See [docs/DEPLOY_TWILIO.md](docs/DEPLOY_TWILIO.md). In short: deploy (Fly, Render or ngrok), set `PUBLIC_BASE_URL`
and Twilio credentials, point your number's voice webhook at `POST {PUBLIC_BASE_URL}/twiml/voice`.

## What's inside

| Piece | Where | Notes |
|---|---|---|
| Toxicology engine | `server/toxicology.py` | 12 toxins × dog/cat, `total_mg / weight_kg`, 4 tiers, symptom floors, emesis contraindications, true vs false lily split, dog xylitol, and owner checklist |
| Reference API | `server/reference.py` | Toxin catalog and what-if dose check over the same engine, with mechanisms and linked sources |
| Audit export | `server/audit.py` | Server-side redacted `pawline.audit/v1` JSON export (`GET /api/sessions/{id}/audit`) masking PINs, phones & tokens |
| Tools | `server/tools.py` | 6 audited tools, SQLite audit rows with latency, Rev diffs, SMS, whisper script |
| Engines | `server/llm.py` | `mock` (default, offline), `anthropic` (`claude-haiku-4-5`), `openai` (`gpt-4.1-mini`), per-turn fallback |
| Relay + API | `server/main.py` | TwiML, `/ws/relay`, `/ws/console/{id}` + `live`, token, outbound, sessions, isolated replays |
| Security | `server/security.py` | HMAC-SHA1 signatures (HTTP + WS), 10/hr token limit, same-origin check |
| Console | `web/src` | React 19 + TS + Vite, journey bar, case switcher, dose meter, ER bay map, chart + diff, SMS + SBAR + whisper cards, ER intake sheet, Toxin Guide, transcript |
| Replay, SBAR, journey, tones | `web/src/lib` | `demo.ts` two guided replays, `sbar.ts` pure formatter, `sbarExport.ts` redacted Markdown, `toxGuide.ts` reference client, `journey.ts` step logic, `foley.ts` WebAudio cues |

### The 12 modeled toxins

| Key | Content | Dog thresholds | Cat |
|---|---|---|---|
| `dark_chocolate` | 228 mg/oz theobromine, 1.5 oz bar | mild ≥20, cardiac ≥40, seizure ≥60 mg/kg | same |
| `milk_chocolate` | 58 mg/oz | same bands | same |
| `baking_chocolate` | 390 mg/oz | same bands | same |
| `xylitol` | 1000 mg/piece gum (`birch sugar`) | hypoglycemia ≥100, hepatic ≥500 mg/kg (`CRITICAL_ER`) | reported in dogs only → `SAFE_MONITOR` |
| `ibuprofen` | 200 mg/tablet | GI ≥50, renal ≥100, CNS ≥175 mg/kg | half the thresholds |
| `grapes_raisins` | dose-independent | any ingestion → `URGENT_ER`, dialysis center | `VET_CALLBACK` |
| `lilies` (true *Lilium* / *Hemerocallis*) | dose-independent | mild GI only → `SAFE_MONITOR` | any petal, leaf, pollen or vase water → `CRITICAL_ER`, no weight needed |
| `peace_lily` (*Spathiphyllum*) | insoluble calcium oxalates | oral irritation → `VET_CALLBACK` (not kidney toxic) | same |
| `calla_lily` (*Zantedeschia*) | insoluble calcium oxalates | oral irritation → `VET_CALLBACK` (not kidney toxic) | same |
| `peruvian_lily` (*Alstroemeria*) | tulipalin A | mild GI → `SAFE_MONITOR` (not a true lily) | same |
| `lily_of_the_valley` (*Convallaria*) | cardiac glycosides | `CRITICAL_ER` cardiac risk | `CRITICAL_ER` cardiac risk |
| `acetaminophen` | 325 / 500 mg tablet | ≥75 mg/kg → `CRITICAL_ER` | any dose `URGENT_ER`, ≥10 mg/kg `CRITICAL_ER` |

Tremors, seizures, collapse or breathing trouble raise the tier to `CRITICAL_ER` regardless of dose.

### Demo pet records

| PIN | Pet | Owner |
|---|---|---|
| `2409` | Biscuit, Golden Retriever, dog, 39.7 lb / 18.0 kg, 11 months, sulfa allergy | Maya Chen |
| `6280` | Mochi, Domestic Shorthair, cat, 9.3 lb / 4.2 kg, 4 years, mild asthma | Carlos Mendez |

Five wrong PINs lock entry for 60 s (per caller number on real calls). Unverified callers can just state species and weight.

## Tests

```bash
.venv/bin/pytest -q                                        # 254 backend tests
cd web && npm run typecheck && npm test && npm run build   # 209 Vitest tests
.venv/bin/python scripts/capture_screenshots.py            # 1280×800 headless Chrome: replays, ER sheets, guide, exports
```

The capture script also runs live Toxin Guide checks and downloads the SBAR Markdown and audit JSON through the real
buttons, then reads both files back. It fails on clipping, overlap, a wrong figure, a PIN or phone number in a download,
any console error or warning, any HTTP 4xx/5xx, or an ER sheet that prints on more than one page. It has only been run
on macOS with Google Chrome.

## Docs

- [Architecture](docs/ARCHITECTURE.md) · [diagram](docs/architecture.svg)
- [Deploy & Twilio setup](docs/DEPLOY_TWILIO.md)
- [Demo script (< 3 min)](docs/DEMO_SCRIPT.md)
- [Devpost submission](docs/DEVPOST_SUBMISSION.md)

MIT licensed.
