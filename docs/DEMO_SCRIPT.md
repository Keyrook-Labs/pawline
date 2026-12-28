# Demo script (2 min 50 s)

Record at 1280×800. Use a real phone call for the voice (shows Neural2), with the console open on the `live` feed, or
the browser line with `?demo=1` for a fully reproducible take.

| Time | Screen | Say / do |
|---|---|---|
| 0:00–0:15 | Idle console | "It's 11:30 at night. Your puppy just ate chocolate. Your vet is closed, and the person who answers can't do toxicology math. This is Pawline." |
| 0:15–0:30 | Answer Line | Greeting plays. "It's a Twilio ConversationRelay agent with Google Neural2 voices in English and Spanish." |
| 0:30–0:45 | Keypad | Key `3104` *while the greeting is still playing*. "reportInputDuringAgentSpeech is set to any, so the PIN works mid-sentence. Five wrong tries lock it for 60 seconds." Biscuit's record loads: 22 lb, 9.98 kg, sulfa allergy. |
| 0:45–1:15 | Meter + chart | Say: "Biscuit just ate half a bar of 70% dark chocolate about 15 minutes ago." Point at the tool feed: calculate_toxin_risk, 171 mg ÷ 9.98 kg = **17.1 mg/kg**, below the 20 mg/kg line. Case PAW-4091 Rev 1, bay held at Cascade, SMS card. "No model did this math. It's a deterministic engine covering 8 toxins for dogs and cats." |
| 1:15–1:45 | Transcript | Cut in mid-sentence: "Wait, he actually ate TWO bars, not half a bar, and he's shaking!" Show the strikethrough: "Twilio tells us exactly what the caller heard, `utteranceUntilInterrupt`. We roll back the rest, so the model never thinks it said it." |
| 1:45–2:15 | Meter jump + diff | Needle jumps Rev 1 17.1 → Rev 2 **68.5 mg/kg**, seizure band. Diff: doseMgKg, tier SAFE_MONITOR → CRITICAL_ER, priority P4 → P1, bay CAS-R1. Second SMS. |
| 2:15–2:35 | Handoff card | "Critical plus shaking means a human vet now. The relay ends with handoffData, Twilio dials the on-call DVM, and the vet hears this private whisper briefing before the owner is connected." Play the whisper on the vet's phone if recording live. |
| 2:35–2:45 | Language | (Optional second call) say "Español": the language frame switches TTS and STT to es-US mid-call. |
| 2:45–2:50 | Close | "Pawline. Exact numbers, safe advice, and a warm handoff to a real vet, at any hour." |

Reminder to state on camera: Pawline is an educational triage aid and never replaces a licensed veterinarian.
