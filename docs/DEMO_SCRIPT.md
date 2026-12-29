# Demo script (2 min 55 s)

The video opens on a **real phone call**: an owner phone, a second phone playing the on-call vet, and the console at
1280×800 watching the call. **OS Voice** stays off.

## Before recording

- Deployed with `PUBLIC_BASE_URL`, the Twilio number pointed at `/twiml/voice`, signature validation on
  ([DEPLOY_TWILIO.md](DEPLOY_TWILIO.md)).
- `ER_VET_NUMBER` = the second phone (the "vet"), `TWILIO_FROM_NUMBER` set. Put both phones on speaker.
- Optional: `PAWLINE_CLINIC_DIRECTORY_JSON` with your clinic. Without it the caller hears the nearest 24-hour ER and
  ASPCA Poison Control, which is worth saying on camera.
- Console open; with `CONSOLE_API_KEY`, enter it in **Inspector** first. Click **Watch Live Calls**.

## Script

| Time | Screen / phones | Say / do |
|---|---|---|
| 0:00–0:10 | "Listening for live Twilio PSTN calls..." Dial Pawline on speaker | "It's 11:30 at night and your puppy just ate chocolate. This is a real phone call to Pawline, and this console is watching it live." |
| 0:10–0:20 | Greeting; key `2409` on the phone *while it is still talking* | "Twilio ConversationRelay, Google Neural2 in English and Spanish. The PIN works mid-sentence." Biscuit, 18 kg, sulfa allergy. |
| 0:20–0:40 | Say: "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago." | **57.0 mg/kg**, cardiac band, Rev 1. "No language model did this math. And it never reads a made-up clinic to a real caller." |
| 0:40–0:55 | Cut in mid-sentence: "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!" | Needle jumps to **86.7 mg/kg**, Rev 2, P1. Show the struck-through speech: "Twilio tells us what the caller actually heard." |
| 0:55–1:15 | The vet phone rings. Answer it on speaker | Console: **Bridging (Whispering Rev 2 to Vet)**, step 4 unchecked. The vet hears: "Pawline urgent triage handoff, revision 2: 18 kilogram dog, 86.7 milligrams per kilogram… Press 1 to accept." |
| 1:15–1:30 | Vet presses **1**; talk for two seconds; hang up | **Vet Pressed 1 · Accepted & Connected**, step 4 checks off, then **Transfer completed**. "Only a human pressing 1 gets the owner. A voicemail box never does." |
| 1:30–1:45 | **Stop Watching** → **Answer Line (Demo)**; transcript tab: "My dog ate dark chocolate and is having a seizure" | "A seizure never waits for a weight." Red-flag transfer at once; click **Vet presses 1**. |
| 1:45–1:55 | **Answer Line (Demo)**: "My 10 kg dog ate three 800 mg ibuprofen tablets" | **240 mg/kg RED**: "2,400 milligrams, not 800." Then **Hang Up**. |
| 1:55–2:22 | Header → **Mochi** → **Demo Call** (`?demo=2`) | "Now a cat. There is no safe dose of a true lily." RED at once, no `mg/kg`; she licked the vase water → Rev 2, IV fluid plan, the vet presses 1. |
| 2:22–2:35 | Journey step 4 → **ER SBAR intake sheet** → **Export SBAR (.md)** | "One page for the receiving vet. The export has no owner name, phone number or CallSid." |
| 2:35–2:45 | Header → **Toxin Guide** | "Don't take the agent's word for it: same engine, no model, Merck and FDA sources." |
| 2:45–2:55 | **Inspector** → **Export Audit Log (.json)**; close | "Every frame and tool call, redacted on the server. Pawline: exact numbers, safe advice, and a vet who said yes." |

State on camera that Pawline is an educational triage aid and never replaces a licensed veterinarian.

## Without phones

`?demo=1` (Biscuit) and `?demo=2` (Mochi) run the same relay protocol in the browser and end with the simulated vet
hearing the Rev 2 whisper and pressing 1, through the same server state machine Twilio drives. On your own simulator
call, **No answer** shows the fallback: the transcript records exactly what the owner would hear.

Optional second call: say "Español" and the relay switches TTS and STT to es-US mid-call.

## v2.6 highlights, if a judge asks

- Press-1 vet-accepted transfer: `<Dial action>` + `<Number url>` screening + `<Gather numDigits="1">`; the console never
  marks a handoff done while it is only ringing.
- Red flags (seizure, collapse, breathing, bleeding, bloat, blue gums) transfer before any dose question.
- Count × strength dosing: `3 × 800 mg`, `2 500mg pills`, `half a 100g bar`, and a bottle of painkillers escalates.
- Demo clinics are labelled simulated and never read to a phone caller; Pawline never claims a bed is reserved.
- **Watch Live Calls** shows phone calls only; audit and SBAR exports hold no owner name or CallSid.
- 366 pytest and 243 Vitest tests.
