# Pawline · Devpost submission

**Track:** 1, The Voice AI Agent
**Tagline:** After-hours pet poison triage by phone: exact mg/kg math, safe advice, and a real ER vet who presses 1 to take the call.

## Inspiration

Pet poisonings peak in the evening and on holidays, when family vets are closed. Owners call whatever line answers,
and the person on it can't turn "half a bar of 70% dark chocolate" and "22 pounds" into a theobromine dose. Chatbots
guess. Wrong guesses either send a healthy dog to a $1,500 ER visit or keep a seizing dog at home. Cats have a harsher
version of the same problem: a few grains of lily pollen can destroy their kidneys while they still look fine.

## What it does

Pawline answers a phone number through Twilio ConversationRelay. It verifies the pet with a keypad PIN (even while it is
still talking), asks only for missing facts, and runs a deterministic toxicology engine for 12 modeled household toxins
in dogs and cats (chocolate, dog xylitol/birch sugar, ibuprofen, acetaminophen, grapes/raisins, and an explicit split of
true nephrotoxic *Lilium/Hemerocallis* lilies from Peace, Calla and Peruvian lilies and Lily of the Valley). Counts
multiply strengths: "three 800 mg ibuprofen tablets" is 2,400 mg, 240 mg/kg for a 10 kg dog. It tells the owner the
dose, the tier and what not to do, opens a case and texts a care card.

**Red flags never wait for a dose.** A seizure, collapse, breathing distress, heavy bleeding, a swollen belly or blue
gums goes to the vet on that turn, whatever is known about the toxin or the weight.

When the owner interrupts with a correction, Pawline rolls back the speech the caller never heard, recalculates, and
amends the case to a new revision with a field-by-field diff.

**The vet accepts the call, and bridge confirmation is verified.** For critical cases Twilio dials the on-call ER veterinarian with
`<Dial action="/twilio/dial-status"><Number url="/twilio/vet-whisper">`. The vet hears the current revision's SBAR
inside `<Gather numDigits="1">` ("…revision 2: 10 kilogram dog, 240 milligrams per kilogram ibuprofen, critical tier…
Press 1 to accept and join the pet owner now"). Only **1** bridges the owner. A connected owner (`DialBridged=true`) is thanked; if nobody
accepts or the bridge fails (`DialBridged=false`), the owner is told plainly and sent to the nearest ER. The console shows `Bridging (Whispering Rev 2 to Vet)`,
then `Vet Pressed 1 · Bridging to Owner` while connecting, and checks off Step 4 (`Transfer completed · bridge confirmed`) only after bridge confirmation. If ConversationRelay itself fails (`ErrorCode` / `SessionStatus=failed`), `/twiml/handoff` speaks an emergency failover message with the nearest ER and ASPCA Poison Control instead of hanging up silently.

**Honest routing.** The demo clinic list is invented (Seattle 555 numbers), so it appears only in the simulator,
labelled as a demo with a simulated bay. A phone caller hears a clinic the operator configured, or "your nearest 24-hour
emergency animal hospital" and ASPCA Poison Control. Pawline never says a bed is reserved.

For a cat and a true lily there is no dose to compute. Pawline marks it critical on the first report, at any weight, says
never to induce vomiting, asks once about pollen and vase water, and transfers on the next words (or after 45 seconds).

For the ER team, the console writes a **1-page Veterinary ER SBAR intake sheet**: a RED or AMBER acuity banner, species
and weight, the exact toxin math or the feline lily contraindication with sources, the revision trail, an owner
Do / Don't checklist and the transfer status. **Watch Live Calls** lets anyone follow a phone call from the console as it
happens. **Toxin Guide** checks any of the 12 toxins on the same engine, with Merck and FDA sources.

**Export SBAR (.md)** and **Export Audit Log (.json)** hold no owner name, Twilio CallSid or other SIDs, phone number,
email, caller address, PIN or key, including forms split by invisible Unicode characters.

## Try it in 25 seconds

- `?demo=1` · **Biscuit** (dog, 18 kg) ate three bars of 70% dark chocolate: 57.0 mg/kg, urgent. Mid-answer the owner
  cuts in (“¡Espera! Wait, it was baking chocolate… he's shaking”): 86.7 mg/kg, critical. The simulated vet hears the
  Rev 2 whisper and presses 1.
- `?demo=2` · **Mochi** (cat, 4.2 kg) chewed an Easter lily petal: critical at once. She also licked the vase water:
  decontamination, 48–72 h of IV fluids, and the vet presses 1.
- Or **Answer Line (Demo)** and type "My dog ate dark chocolate and is having a seizure".
- On a real phone: click **Watch Live Calls**, then call.

The replays drive the live `/ws/relay` socket on a fresh, unsaved session, so they never touch real cases.

## How we built it

- **Twilio:** ConversationRelay (`interruptible`, `reportInputDuringAgentSpeech="any"`, DTMF, `<Language>` for en-US and
  es-US with Google Neural2), `language` and `end` messages, `<Connect action>` handoff, `<Number url>` call screening with
  `<Gather numDigits="1">`, `<Dial action>` outcome handling, Programmable SMS, Voice JS SDK for WebRTC, REST outbound
  calls, signature validation on HTTP and WebSocket.
- **Backend:** Python, FastAPI, SQLite in WAL mode; six audited tools; pluggable engines (deterministic offline engine,
  Claude Haiku 4.5, GPT-4.1 mini) that never compute doses themselves.
- **Console:** React 19 + TypeScript + Vite. A bespoke SVG threshold meter with the Rev 1 → Rev 2 jump, a labelled ER
  directory, triage chart with revision diff, SMS, SBAR and press-1 transfer views, Watch Live Calls, a bilingual
  transcript with struck-through rolled-back speech, a protocol inspector, and quiet WebAudio line tones (never OS speech).
- **Tests:** 378 pytest tests (dose maths and count × strength, mixed-exposure risk prioritization, unlisted high-risk poisons like rat poison, red flags including double-negated active seizures, the transfer
  state machine and its TwiML/failover, DTMF 1 / decline / silence / late press-1 rejection, `DialCallStatus` & `DialBridged=false` outcomes, honest directory routing for phone
  callers, masked live PSTN snapshots preserving ASPCA 888-426-4435, audit redaction of names/CallSids/partial PINs, lily separation, simulator isolation, HMAC,
  PIN lockout, barge-in, Spanish, both replays) and 243 Vitest tests (the journey bar checks off handoff only on bridge confirmation, vet controls on simulator calls only, honest ER directory states, redacted exports, replay parity, SBAR and
  intake sheet, Toxin Guide) — **621 tests total**. The web tests format fixtures that backend tests check against the
  live engine and API.

## Challenges

- Aligning `utteranceUntilInterrupt` with what we sent when TTS changes punctuation and case.
- Parsing corrections like "baking chocolate, not the dark bars" or "TWO bars, not half a bar" without picking up the
  negated substance or amount.
- Keeping the doctor in charge: the agent never recommends inducing vomiting and lists the contraindications instead.
- Saying nothing that isn't true. A lily has no dose, so every `mg/kg` figure had to disappear from speech, SMS, whisper
  and sheet for it, and "lily of the valley" had to stop matching the true-lily rule. Our demo clinics are invented, so a
  real caller must never hear them, and nothing anywhere may claim a bed is reserved.
- Knowing whether the vet really took the call. Twilio bridges when screening TwiML ends without a hangup, and can report
  `completed` for a voicemail box, so only an explicit 1 connects and only an accepted, completed call counts.
- "Three 800 mg tablets" versus "800 mg": one reading is 240 mg/kg and the other 80 mg/kg.
- Knowing which animal the caller means when the record on file is a dog and the cat chewed the lily.
- Redacting around characters nobody can see. A zero-width space inside a phone number defeats the pattern, so it has
  to be removed first. But removing one that sat between "Call" and the number glues the two into one word, which defeats
  the pattern a different way. Text that carried a hidden character is now matched without word boundaries.

## What we're proud of

The barge-in moment: the caller cuts in, the needle jumps from 57.0 to 86.7 mg/kg, the case becomes Rev 2, the vet's
phone rings with the Rev 2 briefing, and the console waits, visibly, until a human presses 1.

## What's next

A clinic booking API so a configured clinic can confirm intake, live wait times, more toxins
(rodenticides, permethrin in cats, cannabis edibles) and a reviewed threshold table signed off by a DVM.

## Disclaimer

Pawline is an educational triage aid built for a hackathon. Thresholds summarise commonly published veterinary
reference values and must be reviewed by a licensed veterinarian before clinical use.

## Links

- Demo video: *(YouTube link)*
- Repository: https://github.com/Keyrook-Labs/pawline
- Screenshots: `docs/screenshot-console.png`, `docs/screenshot-handoff.png`, `docs/screenshot-live.png`,
  `docs/screenshot-sbar.png`, `docs/screenshot-toxin-guide.png`
