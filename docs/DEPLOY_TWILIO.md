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

## 3. ER vet warm handoff

Set `ER_VET_NUMBER` to the on-call veterinarian's phone. When the agent escalates, Twilio requests `/twiml/handoff`,
dials that number with `answerOnBridge`, and plays `/twiml/whisper` to the vet before connecting the owner. Set
`TWILIO_FROM_NUMBER` so the vet sees your clinic line as caller ID.

## 4. SMS care cards

With `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER` set, care cards are sent to the caller's number
(US numbers need A2P 10DLC or a toll-free verified sender). Otherwise the console shows a preview.

## 5. Browser WebRTC ("Via Twilio")

1. Create an API key (Console → Account → API keys) → `TWILIO_API_KEY` / `TWILIO_API_SECRET`.
2. Create a TwiML App with Voice URL `POST https://<host>/twiml/voice` → `TWILIO_TWIML_APP_SID`.
3. Open the console, set the operator key in **Protocol → Operator console key** if `CONSOLE_API_KEY` is set, and click
   **Via Twilio**. The console follows the call through the `live` feed.

## 6. Outbound demo call

**Protocol → Outbound PSTN call** dials any E.164 number from `TWILIO_FROM_NUMBER` and connects it to Pawline
(`POST /api/call/outbound`, console key required when configured). Trial accounts can only call verified numbers.

## 7. Optional real LLM

```bash
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=…   # claude-haiku-4-5
LLM_PROVIDER=openai    OPENAI_API_KEY=…      # gpt-4.1-mini
```

Dose maths stays deterministic either way; API failures fall back to the mock engine for that turn.

## Checklist

- [ ] `GET /api/health` shows `"db": "wal"` and the expected `twilio` flags
- [ ] Call the number: greeting, PIN `2409`, "he ate three bars of 70% dark chocolate" → 57.0 mg/kg, urgent
- [ ] Interrupt mid-answer with "it was baking chocolate, four squares, and he's shaking" → 86.7 mg/kg, Rev 2, SMS,
      transfer to `ER_VET_NUMBER` with whisper
- [ ] Say "español" mid-call → Spanish voice and recognition
