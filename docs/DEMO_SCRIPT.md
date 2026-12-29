# Demo script (2 min 55 s)

Record at 1280×800. Use a real phone call for the voice (shows Neural2), with the console open on the `live` feed, or
the browser line for a fully reproducible take: `?demo=1` (Biscuit), then click **Mochi** in the header, which plays
`?demo=2`. Each replay takes about 25 seconds and ends on the vet handoff.

| Time | Screen | Say / do |
|---|---|---|
| 0:00–0:12 | Idle console | "It's 11:30 at night. Your puppy just ate chocolate. Your vet is closed, and whoever answers can't do toxicology math. This is Pawline." |
| 0:12–0:22 | Answer Line | Greeting plays. "A Twilio ConversationRelay agent with Google Neural2 voices in English and Spanish." |
| 0:22–0:32 | Keypad + journey bar | Key `2409` *while the greeting is still playing*. "The PIN works mid-sentence." Step 1 completes: Dog · 18 kg, sulfa allergy. |
| 0:32–0:55 | Meter + Audit Log | "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago." 1026 mg ÷ 18.00 kg = **57.0 mg/kg**, cardiac band, Rev 1, bay at Lake Union, SMS. "No model did this math." |
| 0:55–1:15 | Transcript | Cut in mid-sentence: "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!" Show the strikethrough: "Twilio tells us what the caller actually heard. We roll back the rest." |
| 1:15–1:35 | Meter jump + diff | Needle jumps to **86.7 mg/kg**. Priority P2 → P1. All four journey steps complete; the on-call vet hears a private whisper before the owner joins. |
| 1:35–1:55 | Header switcher → Mochi | "Now a cat." Key `6280`: "Mochi just chewed a petal off the Easter lily on our table!" **RED at once**, "Any exposure", no `mg/kg`. "There is no safe dose of a true lily for a cat. Pawline never asks her to vomit." |
| 1:55–2:20 | Transcript + case card | Cut in: "¡Espera! Wait — she also licked the water in the lily vase, about thirty minutes ago!" Rev 2: exposure petal + vase water, first contact 30 min ago, decontamination and 48–72 h of IV fluids, transfer to the ER vet. |
| 2:20–2:45 | Journey step 4 → ER sheet | "One page for the receiving vet: RED, ETA, the contraindication with Merck and FDA citations, the plan, what changed from Rev 1 to Rev 2, and what the owner must not do." Click **Print Intake Sheet**. |
| 2:45–2:55 | Close | "Pawline. Exact numbers, safe advice, and a warm handoff to a real vet, at any hour." |

Optional second call: say "Español" and the relay switches TTS and STT to es-US mid-call.

Reminder to state on camera: Pawline is an educational triage aid and never replaces a licensed veterinarian.

## v2.2 highlights, if a judge asks

- A second real case: a cat and an Easter lily (`?demo=2`), critical on first contact at any weight, with no `mg/kg`.
- A 1-page Veterinary ER SBAR intake sheet, previewed and printed from the same layout.
- A 4-step journey bar that advances only when the engine does.
- A species guard, so a dog's record is never used to score a cat.
- 152 pytest and 142 Vitest tests, both guided replays included.
