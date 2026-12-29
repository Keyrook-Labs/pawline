# Demo script (2 min 55 s)

Record at 1280×800. Use a real phone call for the voice (shows Neural2), with the console open on the `live` feed, or
the browser line for a fully reproducible take: `?demo=1` (Biscuit, dog, chocolate), then click **Mochi** in the header,
which plays `?demo=2` (cat, Easter lily). Each replay takes about 25 seconds and ends on the vet handoff. **OS Voice**
stays off.

| Time | Screen | Say / do |
|---|---|---|
| 0:00–0:10 | Idle console | "It's 11:30 at night. Your puppy just ate chocolate. Your vet is closed, and whoever answers can't do toxicology math. This is Pawline." |
| 0:10–0:18 | **Answer Line** | Greeting plays. "A Twilio ConversationRelay agent with Google Neural2 voices in English and Spanish." |
| 0:18–0:26 | Keypad + journey bar | Key `2409` *while the greeting is still playing*. "The PIN works mid-sentence." Step 1 completes: Dog · 18 kg, sulfa allergy. |
| 0:26–0:46 | Dose meter | "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago." 1026 mg ÷ 18.00 kg = **57.0 mg/kg**, cardiac band, Rev 1, bay at Lake Union, SMS. "No model did this math." |
| 0:46–1:02 | Transcript | Cut in mid-sentence: "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!" Show the strikethrough: "Twilio tells us what the caller actually heard. We roll back the rest." |
| 1:02–1:16 | Meter jump + diff | Needle jumps to **86.7 mg/kg**. Priority P2 → P1. All four journey steps complete; the on-call vet hears a private whisper before the owner joins. |
| 1:16–1:32 | Header → **Toxin Guide** | It opens on Biscuit's case: **RED**, **86.7 mg/kg**, the arithmetic and the Merck link. "Don't take the agent's word for it: same engine, no language model." Scroll to **All 12 toxins**: dogs and cats side by side, each with Merck or FDA sources. Close. |
| 1:32–1:48 | Header switcher → **Mochi** | "Now a cat." Key `6280`: "Mochi just chewed a petal off the Easter lily on our table!" **RED at once**, "Any exposure", no `mg/kg`. "There is no safe dose of a true lily for a cat. Pawline never asks her to vomit." |
| 1:48–2:08 | Transcript + case card | Cut in: "¡Espera! Wait — she also licked the water in the lily vase, about thirty minutes ago!" Rev 2: exposure petal + vase water, first contact 30 min ago, decontamination and 48–72 h of IV fluids, transfer to the ER vet. |
| 2:08–2:28 | Journey step 4 → **ER SBAR intake sheet** | "One page for the receiving vet: RED, ETA, the contraindication with Merck and FDA citations, the plan, what changed from Rev 1 to Rev 2, and what the owner must not do." Point at **Print Intake Sheet**. |
| 2:28–2:36 | Same preview → **Export SBAR (.md)** | Open `pawline-sbar-PAW-4091.md`. "The same brief for the clinic record or Slack, without the owner's name, PIN or any phone number." Close the preview. |
| 2:36–2:46 | **Inspector** (Protocol Inspector) → **Export Audit Log (.json)** | Show the relay frames, then download. "Frames, tool latencies and revisions, redacted on the server." |
| 2:46–2:55 | Close | "Pawline. Exact numbers, safe advice, and a warm handoff to a real vet, at any hour." |

Optional second call: say "Español" and the relay switches TTS and STT to es-US mid-call.

Reminder to state on camera: Pawline is an educational triage aid and never replaces a licensed veterinarian.

## v2.5 highlights, if a judge asks

- Two real cases: a dog and dark chocolate (`?demo=1`), and a cat and an Easter lily (`?demo=2`), critical on first
  contact at any weight, with no `mg/kg`.
- **Toxin Guide:** a what-if dose check for 12 toxins on the voice agent's own engine, with Merck and FDA sources.
- A 1-page Veterinary ER SBAR intake sheet, plus **Export SBAR (.md)** and **Export Audit Log (.json)**, both redacted.
- Zero-width spaces, soft hyphens and other invisible characters can't split a phone number or a key past redaction.
- 254 pytest and 209 Vitest tests, both guided replays included.
