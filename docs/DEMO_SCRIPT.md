# Demo script (2 min 50 s)

Record at 1280×800. Use a real phone call for the voice (shows Neural2), with the console open on the `live` feed, or
the browser line with `?demo=1` for a fully reproducible take (about 25 seconds, ending on the vet handoff).

| Time | Screen | Say / do |
|---|---|---|
| 0:00–0:15 | Idle console | "It's 11:30 at night. Your puppy just ate chocolate. Your vet is closed, and the person who answers can't do toxicology math. This is Pawline." |
| 0:15–0:30 | Answer Line | Greeting plays. "It's a Twilio ConversationRelay agent with Google Neural2 voices in English and Spanish." |
| 0:30–0:45 | Keypad | Key `2409` *while the greeting is still playing*. "reportInputDuringAgentSpeech is set to any, so the PIN works mid-sentence. Five wrong tries lock it for 60 seconds." Biscuit's record loads: 39.7 lb, 18.0 kg, sulfa allergy. |
| 0:45–1:15 | Meter + chart | Say: "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago." Point at the Audit Log: calculate_toxin_risk, 1026 mg ÷ 18.00 kg = **57.0 mg/kg**, cardiac band. Case PAW-4091 Rev 1, bay held at Lake Union, SMS card. "No model did this math. It's a deterministic engine covering 8 toxins for dogs and cats." |
| 1:15–1:45 | Transcript | Cut in mid-sentence: "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!" Show the strikethrough: "Twilio tells us exactly what the caller heard, `utteranceUntilInterrupt`. We roll back the rest, so the model never thinks it said it." |
| 1:45–2:15 | Meter jump + diff | Needle jumps Rev 1 57.0 → Rev 2 **86.7 mg/kg**, seizure band. Diff: dose, substance, priority P2 → P1, bay LKU-R1. Second SMS. |
| 2:15–2:35 | Handoff tab | "Critical plus shaking means a human vet now. The relay ends with handoffData, Twilio dials the on-call DVM, and the vet hears this private whisper briefing before the owner is connected." Show the SBAR brief and **Print Vet Handoff**. Play the whisper on the vet's phone if recording live. |
| 2:35–2:45 | Language | (Optional second call) say "Español": the language frame switches TTS and STT to es-US mid-call. |
| 2:45–2:50 | Close | "Pawline. Exact numbers, safe advice, and a warm handoff to a real vet, at any hour." |

Reminder to state on camera: Pawline is an educational triage aid and never replaces a licensed veterinarian.
