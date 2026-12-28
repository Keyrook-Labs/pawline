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
| `/ws/console/live`, non-sim sessions | `CONSOLE_API_KEY` via `X-Console-Api-Key` or the `auth.<key>` subprotocol (server selects `pawline.console`, never echoes the key) |
| `SIM-…` sessions | 128-bit random IDs act as capabilities for the browser that created them |
| `/api/twilio/token` | Same-origin `Origin`/`Referer` check, 10 tokens/hour/IP, 15-minute TTL, outgoing-only grant |
| `/api/call/outbound` | Console key when configured, E.164 validation |
| PIN | 5 failures → 60 s lockout, persisted in SQLite per caller number |

## State

A single uvicorn worker holds call sessions, the console hub and the rate limiter in memory; SQLite (WAL) holds
everything that must survive: pets, clinics, cases and revisions, tool audit, SMS log and PIN attempts. Scaling out
would move sessions and the limiter to Redis; that is not needed for an after-hours clinic line.
