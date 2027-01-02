# PAWLINE v2.15.1 · 30-second judge fast path

Twilio Voice AI Hackathon · Track 1 · `771/771` automated tests PASS (`504` pytest + `267` Vitest)

Open [`/?demo=1`](http://localhost:8000/?demo=1) on the running Pawline ER Workstation console. The browser drives the exact same ConversationRelay handler as a live Twilio call with a simulated caller and ER vet — zero credentials required.

| When | What to watch |
| --- | --- |
| Start | The line answers and keys Biscuit's clinic PIN `2409` while the greeting is still speaking. The patient card verifies Biscuit at 18 kg. |
| Rev 1 | The caller reports dark chocolate. The console renders **57.0 mg/kg · Urgent ER** on the calibrated dose severity gauge and fills the TTFT and Tool lanes. |
| Cut in | The caller corrects the report to four squares of baking chocolate and shaking. The transcript marks the unheard tail as rolled back. **Barge-In Cutover** updates and **Rev 2** escalates to **86.7 mg/kg · Critical ER**. |
| Handoff | The ER line plays a private **Rev 2** SBAR whisper to the simulated vet, who presses **1**. The console shows **Vet Pressed 1 · Bridging to Owner**. On live Twilio calls, `events="speaker-events"` coordinates `agentSpeaking="off"` before `end` so closing ER instructions are never truncated. |
| Seal & Export | In **SMS & Vet Handoff**, open **Open 1-page ER sheet** and choose **Export SBAR (.md)** (footer lists session p50/p95). In **Inspector**, click **Export Audit Log (.json)** to verify the canonical WebCrypto `SHA-256` seal live (`SHA-256 … ✓`), or click **Verify seal (.json)** to check any downloaded or edited audit file offline. |
| Glitch | In a live simulated call, open **Inspector** and click **Test Line Glitch** to fire a real Twilio `{"type":"error","code":64101}` frame: Pawline scrubs URLs, phones, Twilio SIDs, `Bearer` tokens, and `AIza…` Gemini keys before truncation, speaks a calm bilingual recovery prompt with DTMF PIN fallback, throttles error storms, and records `errorRecoveryCount`. |
| Silence | Choose **Answer Line**, then use **Inspector → Test Silence Nudge**. Listen for the stage-aware check-in and watch the count increment in the voice telemetry strip. Live Twilio calls gate check-ins on real `agentSpeaking`/`clientSpeaking` speaker events (max 2 consecutive before next caller input). |
| Caption & Preflight | Open **Inspector** to inspect the live **Twilio preflight (`/api/preflight`)** readiness card (`DEMO MODE` / `LIVE READY`, HMAC, `/ws/relay`, SQLite WAL, Voice SDK, `anthropic`/`openai`/`gemini` LLM parity, SMS, ER) with **Re-check**, and click **Test Live Caption** to verify redacted `Caller speaking…` interim captions (`last: false`) with zero raw PIN or phone digits. |

Open [`/api/preflight`](http://localhost:8000/api/preflight) in a second tab. A default local run reports `demo`, the registered `/ws/relay` route, and SQLite write `ok`. For a live run, check `webhookSignature: enforced`, `conversationRelay.status: registered`, and `sqlite.write: ok`. Set `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`) with `LLM_PROVIDER=auto` or `LLM_PROVIDER=gemini` for native `gemini-2.5-flash` tool calling with deterministic toxicology math.

**Reading the timing strip.** TTFT starts at the final speech prompt received by Pawline. Tool bars show execution within that turn. Cutover starts at the event reporting that TTS playback stopped and ends when Pawline commits the heard-only transcript and model history. [Twilio ConversationRelay WebSocket events](https://www.twilio.com/docs/voice/conversationrelay/websocket-messages)
