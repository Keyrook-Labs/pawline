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
6. **Transfer.** `escalate_er_vet_handoff` stores the whisper script and `handoffData`. The relay sends the final
   sentence, then `{"type":"end","handoffData":"{…}"}`. Twilio POSTs `HandoffData` to `/twiml/handoff`, which returns
   `<Dial action="/twilio/dial-status?…" timeout="25" answerOnBridge="true"><Number url="/twilio/vet-whisper?…">`.
   Without `ER_VET_NUMBER`, the caller hears where to go and the call ends.

## Vet-accepted transfer

```
bridging ─ /twilio/vet-whisper ─▶ whispering ─ Digits=1 ─▶ vet_accepted ─ dial completed ─▶ completed
                                      │ other digit ─▶ vet_declined
                                      └ silence ─▶ no_answer          dial busy/no-answer/failed/canceled ─▶ (same)
```

- `server/handoff.py` owns the states. The whisper is `<Gather numDigits="1" timeout="8" actionOnEmptyResult="true">`
  followed by `<Hangup/>`: Twilio bridges when screening TwiML ends without a hangup, so only the empty `<Response/>`
  returned for **1** connects the owner.
- `/twilio/dial-status` requires both: `vet_accepted` and `DialCallStatus` `completed`/`answered`. A `completed` status
  without a 1 (a voicemail box, or a vet who hung up) gets the fallback. An accepted, completed call is thanked.
- The webhooks find the session by a random per-transfer token, never the CallSid. The case ID and revision travel too,
  so a restarted server can still brief the vet and say the right thing.
- The console checks off the handoff only at `vet_accepted` or `completed`. Simulator calls get buttons that post to
  `/api/sessions/{SIM-…}/sim-vet`, which runs the same state machine; phone calls are refused with `403`.

## Red flags

Seizure, collapse, unresponsiveness, breathing distress, heavy bleeding, a swollen belly, blue or pale gums and
tremors are life-threatening signs (`toxicology.CRITICAL_SIGNS`). An active one transfers on that turn, whatever is
known about toxin or weight. If every fact is already known the dose is scored first, then transferred. Negated,
hypothetical ("can chocolate cause seizures?") and long-past mentions are ignored. Model engines never see a red-flag
turn: the deterministic engine handles it.

## Dose parsing

A stated strength or size multiplies the count: "three 800 mg ibuprofen tablets" is 2,400 mg, and "half a 100 g bar" is
50 g of chocolate. Strength and count can arrive in separate turns. A strength with no count is scored as one item and
the caller is told to report how many. Totals ("1 g of acetaminophen", "1,500 mg") are converted, never multiplied.
Standard strengths said without "mg" ("three 800 ibuprofens", "Tylenol 500") are read as milligrams, and a "bottle of"
painkillers with no count transfers to the vet at once.

## Clinic directory

`server/directory.py` decides which clinics a caller may hear: `demo` (seeded, invented 555 clinics: simulator and
guided replays only, labelled "simulated"), `verified` (`PAWLINE_CLINIC_DIRECTORY_JSON`, covering the caller) or `none`
(a phone caller with no covering clinic: nearest 24-hour ER and ASPCA Poison Control, no clinic or bay named). The
directory kind goes into the case, speech, SMS, whisper, fallback TwiML, SBAR and console.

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

## SBAR exports

`lib/sbarExport.ts` formats the `SbarBrief` behind the intake sheet, so the figures match the sheet. The brief itself
never holds the owner's name, so the sheet, the print-out and the copied text don't either. Each value is stripped of
invisible characters, redacted (`lib/redact.ts`: phone numbers, Twilio SIDs, API keys, JWTs, simulator session IDs,
PIN digits, emails, caller street addresses, the owner's name), then escaped for Markdown. Nothing is uploaded.

## Redaction and invisible characters

The audit export (`server/audit.py`) and the browser exports (`lib/redact.ts`) apply the same three steps to each string.
The audit also masks every owner name on file or self-introduced (full name and each part), Twilio SIDs including the
`CA…` CallSid, emails, and street addresses other than clinic addresses. ID fields keep their last four characters.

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
- The console's **Watch Live Calls** subscribes to `/ws/console/pstn`, which carries Twilio calls only.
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
| `/twiml/*`, `/twilio/*` | HMAC-SHA1 `X-Twilio-Signature`; transfers found by a random token; only a validated `PAW-\d+` case ID is read |
| `/ws/relay` | Signature on the WS handshake for real calls; `?sim=1` allowed only if `ALLOW_SIMULATOR=true` |
| `/ws/relay?sim=1` | `SIM-…` session IDs only (`1008` otherwise), no real SMS, never displaces a phone call |
| `/api/toxicology/*` | Public reference data: read-only, strict request schema, input never echoed in errors |
| `/api/sessions/{id}/audit` | Server-side redaction of PINs, owner names, phones, emails, addresses, Twilio SIDs and tokens, invisible characters stripped first |
| `/api/sessions/{id}/sim-vet` | `SIM-…` simulator calls only; a console can never accept for a real vet |
| `/ws/console/live`, `/ws/console/pstn`, non-sim sessions | `CONSOLE_API_KEY` via `X-Console-Api-Key` or the `auth.<key>` subprotocol (server selects `pawline.console`, never echoes the key) |
| `SIM-…` sessions | 128-bit random IDs act as capabilities for the browser that created them |
| `/api/twilio/token` | Same-origin `Origin`/`Referer` check, 10 tokens/hour/IP, 15-minute TTL, outgoing-only grant |
| `/api/call/outbound` | Console key when configured, E.164 validation |
| PIN | 5 failures → 60 s lockout, persisted in SQLite per caller number |

## State

A single uvicorn worker holds call sessions, the console hub and the rate limiter in memory; SQLite (WAL) holds
everything that must survive: pets, clinics, cases and revisions, tool audit, SMS log and PIN attempts. Scaling out
would move sessions and the limiter to Redis; that is not needed for an after-hours clinic line.
