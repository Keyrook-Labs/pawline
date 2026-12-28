# Pawline · Devpost submission

**Track:** 1, The Voice AI Agent
**Tagline:** After-hours pet poison triage by phone: exact mg/kg math, safe advice, and a warm handoff to a real ER vet.

## Inspiration

Pet poisonings peak in the evening and on holidays, when family vets are closed. Owners call whatever line answers,
and the person on it can't turn "half a bar of 70% dark chocolate" and "22 pounds" into a theobromine dose. Chatbots
guess. Wrong guesses either send a healthy dog to a $1,500 ER visit or keep a seizing dog at home.

## What it does

Pawline answers a phone number through Twilio ConversationRelay. It verifies the pet with a keypad PIN (even while it
is still talking), asks only for missing facts, and runs a deterministic toxicology engine for 8 common household toxins
in dogs and cats. It tells the owner the dose, the tier (`SAFE_MONITOR`, `VET_CALLBACK`, `URGENT_ER`, `CRITICAL_ER`) and
what not to do, opens a triage case holding an ER intake bay, and texts a care card the ER nurse can read at the door.

When the panicked owner interrupts with a correction, Pawline rolls back the speech the caller never heard, recalculates,
amends the case to a new revision with a field-by-field diff, and resends the SMS. Critical cases end the relay with
`handoffData`; Twilio dials the on-call ER veterinarian, who hears a private whisper briefing before the owner is bridged.
Callers can switch between English and Spanish mid-call.

## How we built it

- **Twilio:** ConversationRelay (`interruptible`, `reportInputDuringAgentSpeech="any"`, DTMF, `<Language>` for en-US and
  es-US with Google Neural2), `language` and `end` messages, `<Connect action>` handoff, `<Dial><Number url>` whisper,
  Programmable SMS, Voice JS SDK for WebRTC, REST outbound calls, signature validation on HTTP and WebSocket.
- **Backend:** Python, FastAPI, SQLite in WAL mode; six audited tools; pluggable engines (deterministic offline engine,
  Claude Haiku 4.5, GPT-4.1 mini) that never compute doses themselves.
- **Console:** React 19 + TypeScript + Vite. A bespoke SVG threshold meter with the Rev 1 → Rev 2 jump, an ER bay map,
  triage chart with revision diff, SMS and whisper cards, a bilingual transcript with struck-through rolled-back speech,
  and a protocol inspector showing every relay frame.
- **Tests:** 69 pytest tests (dose maths, TwiML, HMAC, PIN lockout, barge-in, handoff, Spanish switch, full call flow)
  and 61 Vitest tests (DTMF, speech slicing, meter projection, diff parsing, CSS hygiene).

## Challenges

- Aligning `utteranceUntilInterrupt` with what we sent when TTS changes punctuation and case.
- Parsing corrections like "TWO bars, not half a bar" without picking up the negated amount.
- Keeping the doctor in charge: the agent never recommends inducing vomiting and lists the contraindications instead.

## What we're proud of

The barge-in moment: the caller cuts in, the needle jumps from 17.1 to 68.5 mg/kg, the case becomes Rev 2, and a vet's
phone rings with a briefing, in about two seconds.

## What's next

Clinic-specific ER rosters and live wait times, ASPCA/Pet Poison Helpline referral integration, more toxins
(rodenticides, permethrin in cats, cannabis edibles) and a reviewed threshold table signed off by a DVM.

## Disclaimer

Pawline is an educational triage aid built for a hackathon. Thresholds summarise commonly published veterinary
reference values and must be reviewed by a licensed veterinarian before clinical use.

## Links

- Demo video: *(YouTube link)*
- Repository: https://github.com/Keyrook-Labs/pawline
- Screenshot: `docs/screenshot-console.png`
