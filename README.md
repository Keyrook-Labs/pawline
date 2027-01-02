# PAWLINE

**24/7 multilingual pet poison & after-hours vet emergency voice triage on Twilio ConversationRelay.**
**v2.15.1** · Twilio Voice AI Hackathon · Track 1 (`771/771` automated tests PASS: `504` pytest + `267` Vitest).

[Open the 30-second judge walkthrough](JUDGE.md).

## Visual Showcase

| Calibrated Toxicology Workbench & ER Map | 4-Stage ER Vet Whisper Bridge & SMS Care Card |
| :---: | :---: |
| ![Pawline v2.11 triage workbench: calibrated theobromine dose severity gauge, live voice latency waterfall, interactive ER map, and 3-tile case card](docs/screenshot-graphic-overhaul-v211.png) | ![Pawline v2.11 4-stage ER vet warm whisper bridge pipeline and SMS care card](docs/screenshot-handoff-stepper-v211.png) |
| Deterministic `mg/kg` dose gauge, live voice latency waterfall, interactive ER bay map, and bilingual EN/ES DTMF keypad. | 4-stage warm vet transfer (`Relay → Dial ER → Whisper SBAR → Press-1 Bridge`), printable 1-page SBAR sheet, and SMS care card. |

| Protocol Inspector · Preflight & WebCrypto `SHA-256` Verifier | Twilio ConversationRelay Architecture |
| :---: | :---: |
| ![Pawline Protocol Inspector: live Twilio Preflight readiness card, Export audit JSON and offline WebCrypto SHA-256 Verify seal](docs/screenshot-audit-seal-v213.png) | ![Pawline Twilio ConversationRelay architecture diagram](docs/architecture-diagram.png) |
| Live `/api/preflight` checks, 1-click Glitch/Silence/Caption drills, redacted audit export, and **offline WebCrypto `Verify seal (.json)`** tamper detector. | PSTN / Voice SDK WebRTC ↔ bidirectional `/ws/relay` loop ↔ deterministic toxicology + SQLite WAL redaction. |

![Pawline Protocol Inspector after clicking Test Line Glitch: inbound Twilio ConversationRelay error frame 64101 redacted, bilingual EN/ES recovery spoken with DTMF clinic PIN fallback, and telemetry recovery counter updated](docs/screenshot-glitch-recovery.png)

It is 11:30 PM. A caller says *"Biscuit just ate three bars of 70% dark chocolate!"*
A receptionist can't do `mg/kg` toxicology in their head, and a generic chatbot will guess. Pawline:

1. answers the call on Twilio ConversationRelay (Google Neural2, `en-US` and `es-US`),
2. verifies the pet by a 4-digit clinic PIN on the keypad (DTMF, accepted even while the agent is talking),
3. computes the exact dose with a deterministic toxicology engine: `1026 mg ÷ 18.00 kg = 57.0 mg/kg → URGENT_ER`
   (and `three 800 mg ibuprofen tablets` is `2400 mg`, never `800 mg`),
4. opens case **PAW-4091 Rev 1**, texts a care card and sends the owner to a clinic it can honestly name,
5. when the owner **cuts in** (*"¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's
   shaking!"*), rolls back the TTS the caller never heard, recalculates to `86.7 mg/kg → CRITICAL_ER`, amends the case to
   **Rev 2** with a field-by-field diff and re-sends the SMS,
6. dials the on-call ER veterinarian, who hears the **Rev 2 briefing as a private whisper and presses 1 to accept**.
   Only then is the owner bridged in. If nobody presses 1, the owner is told so and where to go,
7. writes the same case up as an **SBAR brief** the ER team can copy, and a **1-page intake sheet** they can print.

Any seizure, collapse, breathing distress, heavy bleeding, swollen belly or blue gums goes to the vet **immediately**,
before any question about weight or amount.

> Pawline is an educational triage aid. It never diagnoses, never tells a caller to induce vomiting, and always routes
> the decision to a licensed veterinarian.

## What's new in v2.15.0

- **Live Voice Production Hardening (Wave 38).** Runtime spoken-text markdown sanitization (`clean_spoken_text`) strips `**bold**`, `*italic*`, `` `code` ``, and `#` headings from remote LLM responses before TTS while preserving `mg/kg` units, phone numbers, and Spanish accents. `/twiml/voice` supports 1-env-var `TTS_PROVIDER` / `TRANSCRIPTION_PROVIDER` / `SPEECH_MODEL` / `TTS_VOICE_EN` / `TTS_VOICE_ES` (e.g., `ElevenLabs` + `Deepgram nova-3-general`) while safely pinning fallback `<Say>` and ER vet whispers to Google Neural2 (`771/771` tests PASS).
- **Always-on Twilio ConversationRelay `events="speaker-events"` + `partialPromptOnHangup="false"` & ER Handoff Playback Sync.** `/twiml/voice` now always subscribes to Twilio speaker events (`agentSpeaking` / `clientSpeaking`) even when automatic silence nudges are disabled, and suppresses stale partial captions on hangup. On live Twilio calls, an outgoing ER transfer `{"type": "end", "handoffData": ...}` waits cleanly for `agentSpeaking="off"` (with a bounded safety grace timeout) so closing emergency instructions are never truncated mid-sentence, while simulator replays stay instant. Error-frame diagnostics also scrub Gemini keys (`AIza...`), `Bearer` tokens, `sk-...` keys, URLs, phones, and Twilio SIDs before 120-character truncation.
- **Offline WebCrypto `SHA-256` Audit Seal (`Verify seal (.json)`).** Every `pawline.audit/v1` export carries a canonical `SHA-256` seal verified client-side via `crypto.subtle.digest("SHA-256")`, with an offline `Verify seal (.json)` file checker right inside the Protocol Inspector.

## What's new in v2.12.0

- **Native Gemini function calling.** Set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY` to use Gemini with Pawline's six audited clinical tools. Dose calculations stay deterministic, and a provider failure falls back to the offline engine for that turn.
- **Automatic provider selection.** With `LLM_PROVIDER=auto` or unset, Pawline uses the first configured key in this order: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`. With no keys it runs the deterministic demo. Set `LLM_PROVIDER=mock` to keep calls offline even when keys are present.
- **Preflight reports the requested provider, the active engine, and its configuration status.** An explicit provider with a missing key reports `fallback` and runs `mock`. Auto mode without keys reports `demo`. Preflight checks local configuration without calling the model or exposing credentials. [Provider setup](docs/DEPLOY_TWILIO.md#7-optional-real-llm)

## What's new in v2.10.0

- **Live Twilio Preflight Card (`#preflight-card`) in Protocol Inspector.** Opening **Inspector** fetches [`GET /api/preflight`](http://localhost:8000/api/preflight) live with a 1-click **Re-check** button (`#preflight-refresh`), displaying `LIVE READY` / `DEMO MODE`, Twilio HMAC enforcement, `/ws/relay` WSS registration, SQLite WAL writeability, LLM mode, Voice SDK, SMS, and ER transfer readiness — with zero secrets exposed.
- **1-Click `Test Live Caption` Redaction Drill (`#sim-partial-caption`).** Inside **Inspector**, trigger an authentic ConversationRelay interim speech frame (`{"type":"prompt","last":false}`) containing synthetic clinic PIN and callback phone digits without needing a microphone: Live Transcript renders the `Caller speaking…` live caption with every sensitive digit scrubbed before broadcast or memory storage.

![Pawline v2.10.0 Protocol Inspector with live Twilio Preflight readiness card and 1-click Test Live Caption redaction drill in Live Transcript](docs/screenshot-preflight-caption-v210.png)

## What's new in v2.9.0

- **Live caller captions.** Interim ConversationRelay speech appears in Live Transcript with PIN digits, phones, emails, URLs and keys scrubbed before the caption enters memory. The caption clears when the caller finishes speaking, presses a key, interrupts or hangs up. Final speech still drives the triage turn.
- **Bilingual silence check-ins.** Pawline checks in after 14 seconds of caller silence and adapts its wording to PIN entry, intake or the current assessment. It gives at most two consecutive check-ins and pauses them during ER handoff. Set `PAWLINE_SILENCE_REPROMPT_SEC=0` to disable the timer. Use **Inspector → Test Silence Nudge** on an active simulated call to trigger the same check-in and see the count in voice telemetry.

![Pawline v2.9.0 Protocol Inspector after clicking Test Silence Nudge: context-aware clinic-PIN silence check-in spoken in Live Transcript with Silence nudge drill frame and clean 1280×800 layout](docs/screenshot-silence-nudge.png)

## What's new in v2.8.0

- **Graceful ConversationRelay Error-Frame Recovery & 1-Click Glitch Drill.** Inbound Twilio ConversationRelay `{"type": "error"}` frames (such as STT/TTS mid-call dropouts) no longer leave a panicked pet owner in dead air: the server scrubs URLs/phones/Twilio SIDs from the error description, speaks an immediate bilingual recovery prompt in the active call language (`en-US` or `es-US`) with a keypad clinic-PIN fallback, enforces a 3-second anti-storm cooldown (capped at 3 consecutive recoveries before next speech/DTMF turn), records `errorRecoveryCount` in `voiceTelemetry` and audit exports, and exposes a 1-click **Test Line Glitch** drill (`#sim-line-glitch`) inside the Protocol Inspector.

## What's new in v2.7.0

- **Voice Latency & Barge-In Telemetry.** Live calls and guided replays show speech TTFT, tool execution, total turn time,
  and the latest barge-in cutover alongside the heard-only rollback count. Audit JSON includes each turn, each cutover,
  and session p50/p95. Printed intake sheets and SBAR exports show the same percentiles.
- **Live-call preflight.** [`GET /api/preflight`](http://localhost:8000/api/preflight) reports webhook signature mode, relay
  route registration, browser Voice SDK, LLM, SQLite writes, SMS, and ER transfer using fixed status values.

The server measures TTFT from receipt of the final caller prompt to its first outbound text frame, and total turn time
through the last outbound action. The tool lane shows where each tool ran within that turn. Barge-in cutover starts at
receipt of the interrupt event, which follows playback cancellation, and ends when the transcript and model history
retain only the heard prefix. These are application-side timings. Twilio Voice Insights separately tracks telephony
timing, including speech and TTS milestones. [ConversationRelay events](https://www.twilio.com/docs/voice/voice-insights/api/call/details-conversation-relay-events)

## What's new in v2.6

- **The vet accepts the call (press 1).** `<Dial action="/twilio/dial-status">` wraps
  `<Number url="/twilio/vet-whisper">`: the on-call vet hears the current revision's SBAR inside
  `<Gather numDigits="1">`. **1** bridges the owner; anything else, silence or a voicemail box does not. A connected owner
  is thanked, and only an unconnected one hears that no vet picked up. The console shows
  `Bridging (Whispering Rev 2 to Vet)` → `Vet Pressed 1 · Bridging to Owner` → `Transfer completed · bridge confirmed`,
  and the journey's handoff step checks off only after bridge confirmation (`DialBridged=true`).
- **Red flags never wait for a dose.** *"My dog ate dark chocolate and is having a seizure"* transfers at once instead of
  asking for a weight. Negated and hypothetical mentions (*"can chocolate cause seizures?"*) don't trigger it.
- **Count × strength.** *"Three 800 mg ibuprofen tablets"* for a 10 kg dog is `240 mg/kg` (critical), not `80 mg/kg`.
  *"2 500mg pills"*, *"half a 100g bar"* and a strength given one turn after the count all multiply.
- **No invented clinic for a real caller.** The seeded Seattle clinics are a labelled demo directory: phone callers never
  hear them. They hear a clinic you configure, or "your nearest 24-hour emergency animal hospital" and ASPCA Poison
  Control. Pawline never claims a bed is reserved.
- **Watch Live Calls.** One button follows incoming phone calls (never simulator calls), with no WebRTC or DevTools.
- **Exports hold no owner name or CallSid.** Audit JSON, Markdown, the copied brief and the printed sheet mask owner
  names, `CA…` CallSids, emails and caller addresses, on top of phones, PINs and keys.

![The handoff tab while the vet's phone rings: Bridging (Whispering Rev 2 to Vet), the press-1 flow, and journey step 4 still unchecked](docs/screenshot-handoff.png)

![Watch Live Calls on a Twilio phone call: 240 mg/kg ibuprofen, the vet pressed 1, and no demo clinic for a live caller](docs/screenshot-live.png)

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

Pick **Biscuit** or **Mochi** in the header, click **Answer Line (Demo)**, then follow the three triage cues under the keypad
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
| Rev 2 | 86.7 mg/kg, critical, Lake Union (demo) | critical, IV fluid plan, Metro (demo, dialysis-capable) |
| Ending | the simulated vet hears the Rev 2 whisper and presses 1 | the same |

Open the URL, or pick the case in the header and click **Demo Call ▶**. Each takes about 25 seconds and ends with the
vet accepting. Switching case while a replay is on screen plays the other one. On your own simulator calls, **Vet presses
1**, **Vet declines** and **No answer** play the vet through the same server state machine Twilio drives.

- It is not a recording. The browser sends real ConversationRelay frames to `/ws/relay?sim=1&demo=1` (or `demo=2`), and
  the tests check that the backend replays the same frame sequence.
- Each replay gets a fresh `SIM-DEMO-…` session with an in-memory database. It writes no case, audit row, SMS or PIN
  counter to the real database, uses no case number and never appears on the operator's `live` feed. Real calls ignore
  `demo=`.
- The replays are written for, and tested with, the deterministic `mock` engine. Auto mode selects it when no model
  keys are present. A real model engine words and times its own turns.
- Line tones (ring, keypad, handoff chime) are WebAudio oscillators and stay silent until you click or press a key.
  Switch them off in the Protocol Inspector. **OS Voice** is off unless you turn it on.

## Vet-accepted warm transfer

```
caller ─ ConversationRelay end(handoffData) ─▶ /twiml/handoff
  <Dial action="/twilio/dial-status" timeout="25">
    <Number url="/twilio/vet-whisper">ER_VET_NUMBER</Number>      vet hears the SBAR, then:
      <Gather numDigits="1" action="/twilio/vet-whisper-response" timeout="8">
        1        → <Response/>              bridged: vet_accepted
        other    → <Hangup/>                vet_declined
        silence  → <Hangup/>                no_answer (a voicemail box never gets the owner)
  /twilio/dial-status  accepted + completed → thank the owner; anything else → honest fallback
```

The whisper is short and leads with revision, patient, dose and tier: *"Pawline urgent triage handoff, revision 2: 10
kilogram dog, 240 milligrams per kilogram ibuprofen, critical tier. … Press 1 to accept and join the pet owner now."*
The block above is TwiML shorthand; `server/handoff.py` holds the state machine. Set `ER_VET_NUMBER` to use it.

## Honest clinic routing

| Caller | Told | Never told |
|---|---|---|
| Browser simulator, guided replays | the seeded clinics as a **demo directory** with a **simulated** bay | that anything is reserved |
| Phone, covered by `PAWLINE_CLINIC_DIRECTORY_JSON` | your clinic's name, address and phone, "no bay reserved, call ahead" | the demo clinics, invented waits or bays |
| Phone, not covered | nearest 24-hour ER, ASPCA Poison Control (888-426-4435), and the on-call vet transfer | any clinic name, address or bay |

```bash
PAWLINE_CLINIC_DIRECTORY_JSON='[{"name":"Your After-Hours ER","address":"Street, City","phone":"+1…","coverage":"all"}]'
```

`coverage` is `"all"` or caller-ID prefixes (`["+1206"]`). Details in [Deploy](docs/DEPLOY_TWILIO.md).

## Watch a real phone call

Click **Watch Live Calls**, then dial the Pawline number from any phone. The console says *"Listening for live Twilio
PSTN calls..."* until the call connects, then shows the transcript, dose, case, routing and vet transfer as they happen.
Simulator calls never appear in this view. With `CONSOLE_API_KEY` set, enter it in the Inspector first.

## Vet ER handoff (SBAR)

Once a case is open, the **SMS & Vet Handoff** tab shows a Situation · Background · Assessment · Recommendation brief:
safety flags (no home emesis, contraindications, allergies), the engine's own dose arithmetic (or why no dose applies),
the Rev 1 → Rev 2 change, where the pet is headed and where the vet transfer stands. The owner's name is withheld.
**Copy SBAR Brief** puts it on the clipboard as plain text.

**Open 1-page ER sheet** (or journey step 4) previews the intake sheet as a white page, and **Print Intake Sheet** prints
that same page on Letter or A4. A long call shrinks the type, and condenses a long revision trail, to stay on one page.

**Export SBAR (.md)**, in the same preview, saves `pawline-sbar-<case>.md`: signalment, species and weight, the dose math,
thresholds and their source, safety flags, a timeline in UTC with the estimated exposure time, the destination, ETA and
the owner checklist. It is built in the browser from the brief on screen. Before anything is written it removes phone
numbers (including spaced, dashed, fullwidth and invisible-character-split forms), Twilio SIDs (`CA…` CallSids
included), API keys, JWTs, simulator session IDs, PIN digits, emails, caller street addresses and the owner's name, then
escapes the text so a pet name or clinic record can't add a link, image, heading or `@mention`.

**Export Audit Log (.json)** is redacted on the server: owner names (full and in parts, on every tool result, case
revision, transcript turn and transfer), `CA…` CallSids in session metadata and setup frames, `AC…`/`SK…` and other
SIDs, phones, emails, street addresses, PINs and keys. Clinic addresses stay. The browser checks SIDs and owner names once
more before saving.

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
| Toxicology engine | `server/toxicology.py` | 12 toxins × dog/cat, `count × strength → total_mg / weight_kg`, 4 tiers, red flags, emesis contraindications, true vs false lily split, dog xylitol, and owner checklist |
| Vet transfer | `server/handoff.py`, `server/twiml.py` | press-1 state machine, whisper, `<Dial action>` outcome, honest fallback |
| Clinic directory | `server/directory.py` | demo / verified / none, per caller; never a reservation |
| Reference API | `server/reference.py` | Toxin catalog and what-if dose check over the same engine, with mechanisms and linked sources |
| Audit export | `server/audit.py` | Server-side redacted `pawline.audit/v1` JSON export (`GET /api/sessions/{id}/audit`) masking owner names, CallSids, PINs, phones, emails, addresses & tokens |
| Tools | `server/tools.py` | 6 audited tools, SQLite audit rows with latency, Rev diffs, SMS, whisper script |
| Engines | `server/llm.py` | `mock` (default, offline), `anthropic` (`claude-haiku-4-5`), `openai` (`gpt-4.1-mini`), per-turn fallback |
| Relay + API | `server/main.py` | TwiML, `/twilio/*` transfer webhooks, `/ws/relay`, `/ws/console/{id}`, `live`, phone-only `pstn`, token, outbound, sessions, isolated replays |
| Security | `server/security.py` | HMAC-SHA1 signatures (HTTP + WS), 10/hr token limit, same-origin check |
| Console | `web/src` | React 19 + TS + Vite, journey bar, case switcher, dose meter, ER directory, chart + diff, SMS + SBAR + transfer, Watch Live Calls, ER intake sheet, Toxin Guide, transcript |
| Replay, SBAR, journey, tones | `web/src/lib` | `demo.ts` two guided replays, `sbar.ts` pure formatter, `sbarExport.ts` + `redact.ts` redacted exports, `transfer.ts` + `watch.ts`, `toxGuide.ts`, `journey.ts` step logic, `foley.ts` WebAudio cues |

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

Tremors, seizures, collapse, unresponsiveness, breathing distress, heavy bleeding, a swollen belly, blue or pale gums
raise the tier to `CRITICAL_ER` regardless of dose, and transfer on that turn even before a weight or amount is known.

### Demo pet records

| PIN | Pet | Owner |
|---|---|---|
| `2409` | Biscuit, Golden Retriever, dog, 39.7 lb / 18.0 kg, 11 months, sulfa allergy | Maya Chen |
| `6280` | Mochi, Domestic Shorthair, cat, 9.3 lb / 4.2 kg, 4 years, mild asthma | Carlos Mendez |

Five wrong PINs lock entry for 60 s (per caller number on real calls). Unverified callers can just state species and weight.

## Tests

```bash
.venv/bin/pytest -q                                        # Backend suite
(cd web && npm run typecheck && npm test && npm run build) # Frontend suite and build
.venv/bin/python scripts/capture_screenshots.py            # 1280×800 headless Chrome: replays, transfer, live watch, exports
```

The capture script also runs live Toxin Guide checks, downloads the SBAR Markdown and audit JSON through the real
buttons and reads both files back, watches a phone call driven with Twilio's transfer webhooks, and accepts a red-flag
transfer with the on-screen button. It fails on clipping, overlap, a wrong figure, a handoff checked off before the vet
accepts, a demo clinic told to a phone caller, a PIN, phone number or owner name in a download, any console error or
warning, any HTTP 4xx/5xx, or an ER sheet that prints on more than one page. It has only been run on macOS with Google
Chrome.

## Docs

- [30-second judge walkthrough](JUDGE.md)
- [Architecture](docs/ARCHITECTURE.md) · [diagram](docs/architecture.svg)
- [Deploy & Twilio setup](docs/DEPLOY_TWILIO.md)
- [Demo script (< 3 min): live phone, press-1 transfer](docs/DEMO_SCRIPT.md)
- [Devpost submission](docs/DEVPOST_SUBMISSION.md)

MIT licensed.
