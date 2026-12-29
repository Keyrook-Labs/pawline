# Architecture

![Architecture](architecture.svg)

## Call path

1. **Inbound.** Twilio POSTs `/twiml/voice`. The server validates `X-Twilio-Signature` (HMAC-SHA1 over URL + sorted
   params) when `TWILIO_VALIDATE_SIGNATURE=true`, then returns:

   ```xml
   <Connect action="https://…/twiml/handoff">
     <ConversationRelay url="wss://…/ws/relay" language="en-US" ttsProvider="Google" voice="en-US-Neural2-F"
         transcriptionProvider="Google" interruptible="true" reportInputDuringAgentSpeech="any" dtmfDetection="true">
       <Language code="en-US" voice="en-US-Neural2-F" …/>
       <Language code="es-US" voice="es-US-Neural2-A" …/>
     </ConversationRelay>
   </Connect>
   ```

2. **Relay.** Twilio opens `WS /ws/relay` (handshake signature checked). Frames in: `setup`, `prompt`, `dtmf`,
   `interrupt`, `error`. Frames out: `text` (sentence tokens, `last`, `lang`), `language`, `end`.
3. **Turn.** Each final `prompt` runs `engine.handle_prompt` in a worker thread. The engine may switch language, then
   calls tools and returns actions. DTMF never goes to a model: the PIN path is always deterministic.
4. **Barge-in.** On `interrupt`, `CallSession.apply_interrupt` aligns `utteranceUntilInterrupt` with the full utterance
   on alphanumeric characters (TTS normalisation changes punctuation and case), stores `spoken` / `rolledBack`, and
   rewrites the LLM history to `spoken + " [caller interrupted]"` so the model only remembers what the caller heard.
5. **Correction.** The next prompt (`"it was baking chocolate, not the dark bars. Four squares, and he's shaking"`) is
   parsed with negation awareness, the dose is recalculated, and `create_or_update_triage_case` writes Rev 2 with a diff
   over `doseMgKg`, `tier`, `erBayPriority`, `erBayCode`, `toxinName`, `amount`, `totalMg`, `symptoms`, `erClinicName`.
6. **Handoff.** `escalate_er_vet_handoff` stores the whisper script and `handoffData`. The relay sends the final
   sentence, then `{"type":"end","handoffData":"{…}"}`. Twilio POSTs `HandoffData` to `/twiml/handoff`, which returns
   `<Dial answerOnBridge="true"><Number url="/twiml/whisper?case=PAW-4091&rev=2">ER_VET_NUMBER</Number></Dial>`.
   `/twiml/whisper` reads the case from SQLite (only a case ID travels in the URL) and plays the briefing to the vet
   only. Without `ER_VET_NUMBER`, the caller hears the clinic address and the call ends.

## Guided replays

`/ws/relay?sim=1&demo=1` (Biscuit) and `demo=2` (Mochi) run the same call path with three differences: the session ID is
forced to `SIM-DEMO-…`, its tools write to a throwaway `:memory:` database, and its snapshots never reach the `live`
console feed. `demo=` without `sim=1` is ignored, and `ALLOW_SIMULATOR=false` turns the replays off along with the
simulator.

## Toxicology reference API

`server/reference.py` serves the engine to people. `GET /api/toxicology/catalog` lists the 12 toxins with their units,
per-species bands and urgency, mechanism, warnings and linked Merck / FDA sources. `POST /api/toxicology/check` calls the
same `toxicology.assess` a live call does, so its mg/kg, band and tier are the agent's. Both are public and stateless: no
session, no database write, no model. The check is dose-only; signs are not an input, and the response says so.

The schema is strict because this is dose arithmetic. Numbers must be JSON numbers within range, unknown fields are
refused, and a unit the toxin does not have is a 422 (the engine's fallback to a default unit exists for model tool
calls and does not apply here). Validation errors never echo the input, and a body that is not JSON is a 400.

The console's **Toxin Guide** drawer (`ToxinGuide.tsx`, `lib/toxGuide.ts`) is a client of these two endpoints and does
no dose math of its own.

## SBAR Markdown export

`lib/sbarExport.ts` formats the `SbarBrief` behind the intake sheet, so the figures match the sheet. Each value is
stripped of invisible characters, redacted (phone numbers, Twilio SIDs, API keys, JWTs, simulator session IDs, PIN
digits, the owner's name), then escaped for Markdown. Nothing is uploaded.

## Redaction and invisible characters

The audit export (`server/audit.py`) and the SBAR export (`lib/sbarExport.ts`) apply the same three steps to each string:

1. **Strip hidden characters:** Unicode format (`Cf`) and default-ignorable code points, plus non-whitespace controls.
   Otherwise a zero-width space or soft hyphen splits a number or a key past the patterns.
2. **Match.** The patterns normally refuse to start or end inside a longer word or number. A string that carried a hidden
   character is matched without those guards, because step 1 may have glued a secret to its neighbour. It can therefore
   mask more than usual.
3. **Fold and look again.** NFKC turns fullwidth digits and letters into ASCII. The folded string is exported only if it
   revealed something to mask, so `º`, `½` and accented text stay as written.

The live console still shows the transcript as it arrived; redaction applies to the two downloads.

## Browser simulator isolation

`?sim=1` carries no signature, so the server treats it as anonymous:

- `setup` may name only a `SIM-…` session, or none, in which case the server generates a 128-bit one. Anything else
  closes the socket with `1008` before a session exists.
- Once a phone call has registered, browser sessions neither take nor publish to the operator's `live` feed.
- When the in-memory registry is full (200 sessions), browser sessions are evicted before phone calls.
- `send_sms_care_card` sends a real text only on a phone call.

## Feline true lilies

A lily is dose-independent, so `calculate_toxin_risk` returns `doseMgKg: null`, needs no weight and records the exposure
routes (petal, leaf, flower, pollen, vase water). Opening such a case for a cat sets `transfer_pending`. The next caller
turn performs the warm transfer, adding anything new as a revision first. If nothing arrives for 45 seconds the relay
loop transfers anyway, and a model engine that fails to escalate on that turn is overruled in code.

## Determinism boundary

Models choose *which* tool to call and how to phrase the reply. They never compute a dose. `calculate_toxin_risk`
is pure Python with published-style veterinary thresholds, and the system prompt forbids quoting a number that did not
come from it. The default `mock` engine is a deterministic slot-filling dialogue manager (species, weight, toxin,
amount, time, symptoms) that runs the same tools, so the demo works with no network at all. Real-model engines fall
back to it for a turn if the API errors.

## Safety rules in code

- `homeInduction` is always `false`. Dogs get "Do not induce vomiting at home unless a veterinarian tells you to"; cats get
  "Never try to make a cat vomit at home".
- Contraindications are listed explicitly: more than 120 minutes since ingestion, caustic substances, a pet that is
  shaking, seizing, weak or not alert, and hydrogen peroxide in cats.
- Symptom floors: tremors, seizure, collapse, unconsciousness, breathing trouble, pale gums → `CRITICAL_ER`.
- Species guard: a record describes one animal. A cat mentioned with a lily on a dog's record is scored as an unverified
  cat; for other toxins, a caller naming only the other species is asked for that animal's weight.
- Lily of the valley and flame lilies are not true lilies; they go straight to the on-call vet.
- Every tool call is stored in `tool_calls` with arguments, result, latency and success.

## Security

| Surface | Control |
|---|---|
| `/twiml/*` | HMAC-SHA1 `X-Twilio-Signature`; whisper takes only a validated `PAW-\d+` case ID |
| `/ws/relay` | Signature on the WS handshake for real calls; `?sim=1` allowed only if `ALLOW_SIMULATOR=true` |
| `/ws/relay?sim=1` | `SIM-…` session IDs only (`1008` otherwise), no real SMS, never displaces a phone call |
| `/api/toxicology/*` | Public reference data: read-only, strict request schema, input never echoed in errors |
| `/api/sessions/{id}/audit` | Server-side redaction of PINs, phone numbers (any common format) and account tokens, invisible characters stripped first |
| `/ws/console/live`, non-sim sessions | `CONSOLE_API_KEY` via `X-Console-Api-Key` or the `auth.<key>` subprotocol (server selects `pawline.console`, never echoes the key) |
| `SIM-…` sessions | 128-bit random IDs act as capabilities for the browser that created them |
| `/api/twilio/token` | Same-origin `Origin`/`Referer` check, 10 tokens/hour/IP, 15-minute TTL, outgoing-only grant |
| `/api/call/outbound` | Console key when configured, E.164 validation |
| PIN | 5 failures → 60 s lockout, persisted in SQLite per caller number |

## State

A single uvicorn worker holds call sessions, the console hub and the rate limiter in memory; SQLite (WAL) holds
everything that must survive: pets, clinics, cases and revisions, tool audit, SMS log and PIN attempts. Scaling out
would move sessions and the limiter to Redis; that is not needed for an after-hours clinic line.
