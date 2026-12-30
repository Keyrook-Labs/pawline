# Deploy and connect Twilio

## 1. Run somewhere Twilio can reach

**Local + ngrok**

```bash
.venv/bin/uvicorn server.main:app --port 8000 --workers 1 --proxy-headers
ngrok http 8000
export PUBLIC_BASE_URL=https://<id>.ngrok-free.app
```

**Fly.io**

```bash
fly launch --no-deploy --copy-config
fly volumes create pawline_data --size 1
fly secrets set PUBLIC_BASE_URL=https://pawline.fly.dev TWILIO_ACCOUNT_SID=AC… TWILIO_AUTH_TOKEN=… \
  TWILIO_FROM_NUMBER=+1… ER_VET_NUMBER=+1… CONSOLE_API_KEY=$(openssl rand -hex 16)
fly deploy
```

**Render:** create a Blueprint from `render.yaml`, then fill the `sync: false` variables in the dashboard.

Always run one worker (`--workers 1`); sessions live in process memory.

## 2. Phone number

Twilio Console → Phone Numbers → your number → Voice configuration:

- *A call comes in*: Webhook, `POST https://<host>/twiml/voice`

Keep `TWILIO_VALIDATE_SIGNATURE=true` and make sure `PUBLIC_BASE_URL` matches the URL configured in Twilio exactly,
since the signature covers the full URL.

ConversationRelay uses Google STT/TTS here (`en-US-Neural2-F`, `es-US-Neural2-A`). If your account requires it,
accept the ConversationRelay / AI features terms in the Twilio Console first.

## 3. ER vet warm transfer (press 1)

Set `ER_VET_NUMBER` to the on-call veterinarian's phone and `TWILIO_FROM_NUMBER` so the vet sees your clinic line as
caller ID. When the agent escalates, Twilio requests `/twiml/handoff` and dials the vet:

1. `<Number url="/twilio/vet-whisper">` plays the current revision's SBAR inside `<Gather numDigits="1" timeout="8">`.
2. `/twilio/vet-whisper-response`: **1** accepts, and Twilio bridges the owner. Any other digit, silence or a voicemail
   box hangs up the vet leg, so the owner is never connected to an answering machine.
3. `<Dial action="/twilio/dial-status">` thanks a connected owner, or says honestly that no vet picked up and sends them
   to the nearest 24-hour ER and ASPCA Poison Control.

All three webhooks validate the Twilio signature like `/twiml/voice`. Nothing else needs configuring in the Twilio
Console: their URLs come from `PUBLIC_BASE_URL`.

## 3b. Your clinic directory

The seeded Seattle clinics are a demo directory (555 numbers) and are never read to a phone caller. To name your real
clinic, set `PAWLINE_CLINIC_DIRECTORY_JSON` to inline JSON or a file path:

```json
[{"name": "Your After-Hours ER", "address": "Street, City", "phone": "+1…", "coverage": "all", "dialysis": true}]
```

`name`, `address` and `phone` are required. `coverage` is `"all"` (every caller of this line) or a list of caller-ID
prefixes such as `["+1206", "+1425"]`; without it the clinic is named to nobody. `distance_mi` and `wait_min` are
optional and are only spoken if you give them. Pawline has no booking API, so it never says a bed is reserved.

## 4. SMS care cards

With `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER` set, care cards are sent to the caller's number
(US numbers need A2P 10DLC or a toll-free verified sender). Otherwise the console shows a preview.

## 5. Browser WebRTC ("Via Twilio")

1. Create an API key (Console → Account → API keys) → `TWILIO_API_KEY` / `TWILIO_API_SECRET`.
2. Create a TwiML App with Voice URL `POST https://<host>/twiml/voice` → `TWILIO_TWIML_APP_SID`.
3. Open the console, set the operator key in **Inspector → Operator console key** if `CONSOLE_API_KEY` is set, and click
   **Via Twilio**. The console follows the call on the phone-only feed.

## 5b. Watch a real phone call

Set the operator key first if `CONSOLE_API_KEY` is set, click **Watch Live Calls**, then dial the number from any phone.
The console shows "Listening for live Twilio PSTN calls..." until the call connects, then follows its transcript, dose,
case, directory and vet transfer. Browser simulator calls never appear in this view.

## 6. Outbound demo call

**Protocol → Outbound PSTN call** dials any E.164 number from `TWILIO_FROM_NUMBER` and connects it to Pawline
(`POST /api/call/outbound`, console key required when configured). Trial accounts can only call verified numbers.

## 7. Optional real LLM

```bash
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=…   # claude-haiku-4-5
LLM_PROVIDER=openai    OPENAI_API_KEY=…      # gpt-4.1-mini
LLM_PROVIDER=gemini    GEMINI_API_KEY=…      # gemini-2.5-flash by default
```

`LLM_PROVIDER=auto` is the default and selects the first configured key in Anthropic, OpenAI, Gemini order. With no
keys, Pawline runs the deterministic `mock` engine. Use `LLM_PROVIDER=mock` to force offline mode. An explicit live
provider with a missing key also uses `mock` and reports `fallback` in `GET /api/preflight`.

Dose calculations stay deterministic, and API failures fall back to the mock engine for that turn. `GEMINI_MODEL`
overrides the model ID. Google currently routes `gemini-2.5-flash` requests to `gemini-3.5-flash-lite`.
[Google Gemini deprecations](https://ai.google.dev/gemini-api/docs/deprecations#gemini-2.5-flash-models)

## Checklist

- [ ] `GET /api/health` shows `"db": "wal"` and the expected `twilio` flags
- [ ] Call the number: greeting, PIN `2409`, "he ate three bars of 70% dark chocolate" → 57.0 mg/kg, urgent
- [ ] Interrupt mid-answer with "it was baking chocolate, four squares, and he's shaking" → 86.7 mg/kg, Rev 2, SMS,
      the vet phone rings and hears the Rev 2 whisper; press 1 → both parties connected, console shows
      "Vet Pressed 1 · Accepted & Connected"
- [ ] Call again and don't answer the vet phone → the owner hears the honest fallback, not a demo clinic
- [ ] Say "español" mid-call → Spanish voice and recognition
