# Pawline · Devpost submission

**Track:** 1, The Voice AI Agent
**Tagline:** After-hours pet poison triage by phone: exact mg/kg math, safe advice, and a warm handoff to a real ER vet.

## Inspiration

Pet poisonings peak in the evening and on holidays, when family vets are closed. Owners call whatever line answers,
and the person on it can't turn "half a bar of 70% dark chocolate" and "22 pounds" into a theobromine dose. Chatbots
guess. Wrong guesses either send a healthy dog to a $1,500 ER visit or keep a seizing dog at home. Cats have a harsher
version of the same problem: a few grains of lily pollen can destroy their kidneys while they still look fine.

## What it does

Pawline answers a phone number through Twilio ConversationRelay. It verifies the pet with a keypad PIN (even while it
is still talking), asks only for missing facts, and runs a deterministic toxicology engine for 12 modeled household toxins
in dogs and cats (including chocolate, dog xylitol/birch sugar, ibuprofen, acetaminophen, grapes/raisins, and explicit
separation of true nephrotoxic *Lilium/Hemerocallis* lilies from calcium-oxalate Peace/Calla lilies, mild-GI Peruvian
lilies, and cardiac-glycoside Lily of the Valley). It tells the owner the dose, the tier (`SAFE_MONITOR`, `VET_CALLBACK`, `URGENT_ER`, `CRITICAL_ER`) and
what not to do, opens a triage case holding an ER intake bay, and texts a care card the ER nurse can read at the door.

When the panicked owner interrupts with a correction, Pawline rolls back the speech the caller never heard, recalculates,
amends the case to a new revision with a field-by-field diff, and resends the SMS. Critical cases end the relay with
`handoffData`; Twilio dials the on-call ER veterinarian, who hears a private whisper briefing before the owner is bridged.
Callers can switch between English and Spanish mid-call.

For a cat and a true lily there is no dose to compute. Pawline marks it critical on the first report, at any weight,
says never to induce vomiting, asks once about pollen and vase water, and transfers to the ER vet on the next words (or
after 45 seconds of silence) with a decontamination and IV fluid plan.

For the ER team, the console writes the case as a **1-page Veterinary ER SBAR intake sheet**, previewed on screen and
printed from the same layout: a RED or AMBER acuity banner, species and weight, the exact toxin math or the feline lily
contraindication with its sources, the Rev 1 → Rev 2 trail, an owner Do / Don't checklist and the incoming ETA. A 4-step
journey bar shows where the call stands: Species & Intake → Toxin / Dose Eval → Barge-in Re-check → ER SBAR Handoff.

Nobody has to take the voice agent's word for a dose. **Toxin Guide** in the console header runs a live what-if check on
the same deterministic engine for any of the 12 toxins, with the arithmetic, `GREEN` / `AMBER` / `RED` urgency,
mechanism, emesis contraindications and linked Merck Veterinary Manual / FDA sources. The same data is served by
`GET /api/toxicology/catalog` and `POST /api/toxicology/check`, with no model in the loop.

The handoff also leaves the console: **Export SBAR (.md)** saves the case as Markdown for an EHR note or a Slack thread,
with phone numbers, tokens, PIN digits and the owner's name removed and record text escaped. **Export Audit Log (.json)**
in the protocol inspector downloads the relay frames, tool latencies and case revisions, redacted on the server. Both
exports strip invisible Unicode characters first, so a zero-width space or soft hyphen can't split a phone number or a
key past redaction, and Spanish text stays as written. And the public browser
simulator is fenced off from real calls: it can only name `SIM-…` sessions (anything else is closed with `1008`), never
takes over the operator's live feed from a phone call, and never sends a real text.

## Try it in 25 seconds

- `?demo=1` · **Biscuit** (dog, 18 kg) ate three bars of 70% dark chocolate: 57.0 mg/kg, urgent. Mid-answer the owner cuts
  in (“¡Espera! Wait, it was baking chocolate”) and says he's shaking. The dose becomes 86.7 mg/kg, critical.
- `?demo=2` · **Mochi** (cat, 4.2 kg) chewed an Easter lily petal: critical at once. The owner cuts in: she also licked
  the vase water 30 minutes ago. Decontamination, 48–72 h of IV fluids, and the vet handoff opens.

Then open **Toxin Guide**: it starts on the case you just watched and shows the same figure.

Or pick the case in the header and click **Demo Call ▶**. The replays drive the live `/ws/relay` socket on a fresh,
unsaved session, so they never touch real cases.

## How we built it

- **Twilio:** ConversationRelay (`interruptible`, `reportInputDuringAgentSpeech="any"`, DTMF, `<Language>` for en-US and
  es-US with Google Neural2), `language` and `end` messages, `<Connect action>` handoff, `<Dial><Number url>` whisper,
  Programmable SMS, Voice JS SDK for WebRTC, REST outbound calls, signature validation on HTTP and WebSocket.
- **Backend:** Python, FastAPI, SQLite in WAL mode; six audited tools; pluggable engines (deterministic offline engine,
  Claude Haiku 4.5, GPT-4.1 mini) that never compute doses themselves.
- **Console:** React 19 + TypeScript + Vite. A bespoke SVG threshold meter with the Rev 1 → Rev 2 jump, an ER bay map,
  triage chart with revision diff, SMS, SBAR and whisper cards, a bilingual transcript with struck-through rolled-back
  speech, a protocol inspector showing every relay frame, and quiet WebAudio line tones (never OS speech).
- **Tests:** 254 pytest tests (dose maths, true vs false lily separation, dog xylitol/birch sugar, species guard,
  no-home-emesis rule, the toxicology reference API and its input validation, simulator isolation, server-redacted audit
  JSON export and its invisible-character bypasses, TwiML, HMAC, PIN lockout, barge-in, handoff, silence fallback, Spanish,
  both replays) and 209 Vitest tests (replay parity, SBAR and intake sheet, SBAR Markdown redaction and escaping, Toxin
  Guide, audit export client, journey steps, tone gating, DTMF, speech slicing, meter projection, diff parsing, CSS
  hygiene) — **463 tests total**. The web
  tests format fixtures that backend tests check against the live engine and API.

## Challenges

- Aligning `utteranceUntilInterrupt` with what we sent when TTS changes punctuation and case.
- Parsing corrections like "baking chocolate, not the dark bars" or "TWO bars, not half a bar" without picking up the
  negated substance or amount.
- Keeping the doctor in charge: the agent never recommends inducing vomiting and lists the contraindications instead.
- Saying nothing that isn't true. A lily has no dose, so every `mg/kg` figure had to disappear from speech, SMS, whisper
  and sheet for it, and "lily of the valley" had to stop matching the true-lily rule.
- Knowing which animal the caller means when the record on file is a dog and the cat chewed the lily.
- Redacting around characters nobody can see. A zero-width space inside a phone number defeats the pattern, so it has
  to be removed first. But removing one that sat between "Call" and the number glues the two into one word, which defeats
  the pattern a different way. Text that carried a hidden character is now matched without word boundaries.

## What we're proud of

The barge-in moment: the caller cuts in, the needle jumps from 57.0 to 86.7 mg/kg, the case becomes Rev 2, and a vet's
phone rings with a briefing, in about two seconds.

## What's next

Clinic-specific ER rosters and live wait times, ASPCA/Pet Poison Helpline referral integration, more toxins
(rodenticides, permethrin in cats, cannabis edibles) and a reviewed threshold table signed off by a DVM.

## Disclaimer

Pawline is an educational triage aid built for a hackathon. Thresholds summarise commonly published veterinary
reference values and must be reviewed by a licensed veterinarian before clinical use.

## Links

- Demo video: *(YouTube link)*
- Repository: https://github.com/Keyrook-Labs/pawline
- Screenshots: `docs/screenshot-console.png`, `docs/screenshot-sbar.png`, `docs/screenshot-toxin-guide.png`
