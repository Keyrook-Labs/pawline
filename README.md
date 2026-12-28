# PAWLINE

**24/7 multilingual pet poison & after-hours vet emergency voice triage on Twilio ConversationRelay.**
Twilio Voice AI Hackathon · Track 1: The Voice AI Agent.

![Pawline triage console mid-call: Rev 2 critical escalation and ER handoff](docs/screenshot-console.png)

It is 11:30 PM. A caller says *"My 22 lb golden retriever just ate half a bar of 70% dark chocolate!"*
A receptionist can't do `mg/kg` toxicology in their head, and a generic chatbot will guess. Pawline:

1. answers the call on Twilio ConversationRelay (Google Neural2, `en-US` and `es-US`),
2. verifies the pet by a 4-digit clinic PIN on the keypad (DTMF, accepted even while the agent is talking),
3. computes the exact dose with a deterministic toxicology engine: `171 mg ÷ 9.98 kg = 17.1 mg/kg → SAFE_MONITOR`,
4. opens case **PAW-4091 Rev 1**, holds an ER intake bay and texts a care card,
5. when the owner **cuts in** (*"Wait, he actually ate TWO bars, and he's shaking!"*), rolls back the TTS the caller never heard,
   recalculates to `68.5 mg/kg → CRITICAL_ER`, amends the case to **Rev 2** with a field-by-field diff and re-sends the SMS,
6. ends the relay with `handoffData`, and Twilio's `<Connect action>` dials the on-call ER veterinarian, who hears a
   **private whisper briefing** before the owner is bridged.

> Pawline is an educational triage aid. It never diagnoses, never tells a caller to induce vomiting, and always routes
> the decision to a licensed veterinarian.

## Quick start (offline, no keys needed)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
(cd web && npm ci && npm run build)
.venv/bin/uvicorn server.main:app --port 8000 --workers 1
open http://localhost:8000            # or http://localhost:8000/?demo=1 to autoplay the 3-step demo
```

Click **Answer Line**, then follow the three triage cues under the keypad (`1 Key PIN 3104`, `2 Report ingestion`,
`3 Cut in`). The browser line speaks the exact ConversationRelay wire protocol against `/ws/relay?sim=1`, so it
exercises the same server code as a phone call. The OS voice is **off by default** (`OS Voice: Off` in the header): the
simulator tracks speech timing for barge-in without playing robotic system TTS. Real calls are voiced by Neural2.

For development with hot reload: `cd web && npm run dev` (proxies `/api`, `/ws` and `/twiml` to port 8000).

## Real phone calls

See [docs/DEPLOY_TWILIO.md](docs/DEPLOY_TWILIO.md). In short: deploy (Fly, Render or ngrok), set `PUBLIC_BASE_URL`
and Twilio credentials, point your number's voice webhook at `POST {PUBLIC_BASE_URL}/twiml/voice`.

## What's inside

| Piece | Where | Notes |
|---|---|---|
| Toxicology engine | `server/toxicology.py` | 8 toxins × dog/cat, `total_mg / weight_kg`, 4 tiers, symptom floors, emesis contraindications |
| Tools | `server/tools.py` | 6 audited tools, SQLite audit rows with latency, Rev diffs, SMS, whisper script |
| Engines | `server/llm.py` | `mock` (default, offline), `anthropic` (`claude-haiku-4-5`), `openai` (`gpt-4.1-mini`), per-turn fallback |
| Relay + API | `server/main.py` | TwiML, `/ws/relay`, `/ws/console/{id}` + `live`, token, outbound, sessions |
| Security | `server/security.py` | HMAC-SHA1 signatures (HTTP + WS), 10/hr token limit, same-origin check |
| Console | `web/src` | React 19 + TS + Vite, SVG `ToxinMeter`, ER bay map, chart + diff, SMS + whisper cards, transcript |

### The 8 toxins

| Key | Content | Dog thresholds | Cat |
|---|---|---|---|
| `dark_chocolate` | 228 mg/oz theobromine, 1.5 oz bar | mild ≥20, cardiac ≥40, seizure ≥60 mg/kg | same |
| `milk_chocolate` | 58 mg/oz | same bands | same |
| `baking_chocolate` | 390 mg/oz | same bands | same |
| `xylitol` | 300 mg/piece gum | hypoglycemia ≥75, hepatic ≥500 mg/kg | same |
| `ibuprofen` | 200 mg/tablet | GI ≥50, renal ≥100, CNS ≥175 mg/kg | half the thresholds |
| `grapes_raisins` | dose-independent | any ingestion → `URGENT_ER`, dialysis center | `VET_CALLBACK` |
| `lilies` | dose-independent | mild GI only → `SAFE_MONITOR` | any exposure → `CRITICAL_ER` |
| `acetaminophen` | 325 / 500 mg tablet | ≥75 mg/kg → `CRITICAL_ER` | any dose `URGENT_ER`, ≥10 mg/kg `CRITICAL_ER` |

Tremors, seizures, collapse or breathing trouble raise the tier to `CRITICAL_ER` regardless of dose.

### Demo pet records

| PIN | Pet | Owner |
|---|---|---|
| `3104` | Biscuit, Golden Retriever, dog, 22 lb / 9.98 kg, 11 months, sulfa allergy | Maya Chen |
| `6280` | Mochi, Domestic Shorthair, cat, 9.5 lb / 4.31 kg, 4 years, mild asthma | Carlos Mendez |

Five wrong PINs lock entry for 60 s (per caller number on real calls). Unverified callers can just state species and weight.

## Tests

```bash
.venv/bin/pytest -v                                        # 69 backend tests
cd web && npm run typecheck && npm test && npm run build   # 45 Vitest tests
.venv/bin/python scripts/capture_screenshots.py            # 1280×800 headless Chrome idle + Rev 2 captures
```

## Docs

- [Architecture](docs/ARCHITECTURE.md) · [diagram](docs/architecture.svg)
- [Deploy & Twilio setup](docs/DEPLOY_TWILIO.md)
- [Demo script (< 3 min)](docs/DEMO_SCRIPT.md)
- [Devpost submission](docs/DEVPOST_SUBMISSION.md)

MIT licensed.
