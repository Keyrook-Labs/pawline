# PAWLINE v2.12.0 · 30-second judge fast path

Twilio Voice AI Hackathon · Track 1, Wave 15

Open [`/?demo=1`](http://localhost:8000/?demo=1) on the running Pawline console. The browser drives the same ConversationRelay handler as a live call with a simulated caller and vet. The replay runs without credentials.

| When | What to watch |
| --- | --- |
| Start | The line answers and keys Biscuit’s clinic PIN `2409` while the greeting is still speaking. The patient card verifies Biscuit at 18 kg. |
| Rev 1 | The caller reports dark chocolate. The console shows **57.0 mg/kg · Urgent ER** and fills the TTFT and Tool lanes. |
| Cut in | The caller corrects the report to four squares of baking chocolate and shaking. The transcript marks the unheard tail as rolled back. **Barge-In Cutover** updates and **Rev 2** escalates to **86.7 mg/kg · Critical ER**. |
| Handoff | The ER line plays a private **Rev 2** SBAR whisper to the simulated vet, who presses **1**. The console shows **Vet Pressed 1 · Bridging to Owner**. |
| Export | In **SMS & Vet Handoff**, open **Open 1-page ER sheet** and choose **Export SBAR (.md)**. Its footer lists session p50/p95. **Inspector → Export Audit Log (.json)** includes `voiceTelemetry.turns`, `bargeIns`, `errorRecoveries`, and `summary`. |
| Glitch | In a live simulated call, open **Inspector** and click **Test Line Glitch** to fire a real Twilio `{"type":"error","code":64101}` frame: Pawline redacts diagnostics, speaks a calm bilingual recovery prompt with DTMF PIN fallback, throttles error storms, and records `errorRecoveryCount`. |
| Silence | Choose **Answer Line**, then use **Inspector → Test Silence Nudge**. Listen for the clinic-PIN or intake check-in and look for its count in the voice telemetry strip. Two consecutive check-ins are allowed before the caller speaks, uses the keypad, or interrupts. |
| Caption & Preflight | While on a simulated call, open **Inspector** to see the live **Twilio preflight (`/api/preflight`)** readiness card (`DEMO MODE` / `LIVE READY`, HMAC, `/ws/relay`, SQLite WAL, Voice SDK, SMS, ER) with **Re-check**, and click **Test Live Caption** to verify redacted `Caller speaking…` partial speech frames (`last: false`) in **Live Transcript** with zero raw PIN or phone digits. |

Open [`/api/preflight`](http://localhost:8000/api/preflight) in a second tab. A default local run reports `demo`, the registered `/ws/relay` route, and SQLite write `ok`. For a live run, check `webhookSignature: enforced`, `conversationRelay.status: registered`, and `sqlite.write: ok`. Check `voiceSdk: configured` for browser calling, `llm.status: configured` for a hosted model, `sms: configured` for live care cards, and `erTransfer: configured` for vet dialing. The endpoint checks local configuration and performs a rolled-back SQLite write. Provider reachability and credential validity are verified by placing a call.

**Reading the timing strip.** TTFT starts at the final speech prompt received by Pawline. Tool bars show execution within that turn. Cutover starts at the event reporting that TTS playback stopped and ends when Pawline commits the heard-only transcript and model history. [Twilio ConversationRelay WebSocket events](https://www.twilio.com/docs/voice/conversationrelay/websocket-messages)
