"""TwiML builders for ConversationRelay, the ER warm handoff and the DVM whisper."""

from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

from .config import Settings

HEADER = '<?xml version="1.0" encoding="UTF-8"?>'


def _attrs(**kw: object) -> str:
    out = []
    for k, v in kw.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = "true" if v else "false"
        out.append(f"{k}={quoteattr(str(v))}")
    return " ".join(out)


def voice_twiml(settings: Settings, base_http: str, base_ws: str, caller: str | None = None) -> str:
    relay = _attrs(
        url=f"{base_ws}/ws/relay",
        language="en-US",
        ttsProvider="Google",
        voice=settings.voice_en,
        transcriptionProvider="Google",
        speechModel="telephony",
        interruptible="true",
        reportInputDuringAgentSpeech="any",
        dtmfDetection="true",
        welcomeGreetingInterruptible="any",
        hints="Biscuit,Mochi,xylitol,birch sugar,sugar-free gum,ibuprofen,acetaminophen,Tylenol,Advil,theobromine,"
              "lily,Easter lily,peace lily,calla lily,Peruvian lily,Alstroemeria,lily of the valley,pollen,vase water,"
              "lirio,raisins,español",
    )
    en = _attrs(code="en-US", ttsProvider="Google", voice=settings.voice_en, transcriptionProvider="Google",
                speechModel="telephony")
    es = _attrs(code="es-US", ttsProvider="Google", voice=settings.voice_es, transcriptionProvider="Google",
                speechModel="telephony")
    params = f'<Parameter name="product" value="pawline"/>'
    if caller:
        params += f"<Parameter {_attrs(name='caller', value=caller)}/>"
    return (
        f"{HEADER}<Response>"
        f"<Connect action={quoteattr(base_http + '/twiml/handoff')}>"
        f"<ConversationRelay {relay}>"
        f"<Language {en}/><Language {es}/>{params}"
        f"</ConversationRelay></Connect></Response>"
    )


def handoff_twiml(
    settings: Settings, base_http: str, handoff: dict | None, case: dict | None = None
) -> str:
    """Twilio calls <Connect action> after ConversationRelay ends; HandoffData carries our payload."""
    if not handoff or handoff.get("reason") != "er_vet_handoff":
        return f"{HEADER}<Response><Hangup/></Response>"
    spanish = str(handoff.get("language", "en-US")).lower().startswith("es")
    voice = f"Google.{settings.voice_es if spanish else settings.voice_en}"
    lang = "es-US" if spanish else "en-US"
    clinic = (case or {}).get("erClinicName") or "the nearest 24 hour emergency vet"
    address = (case or {}).get("erClinicAddress") or ""
    if spanish:
        intro = "Le conecto ahora con el veterinario de urgencias de guardia. No cuelgue."
        fallback = f"No pudimos contactar al veterinario. Vaya directamente a {clinic}, {address}. Su caso ya está abierto."
    else:
        intro = "Connecting you to the on-call emergency veterinarian now. Please stay on the line."
        fallback = f"We couldn't reach the on-call vet. Go directly to {clinic}, {address}. Your case is already open."
    say_intro = f"<Say {_attrs(voice=voice, language=lang)}>{escape(intro)}</Say>"
    say_fallback = f"<Say {_attrs(voice=voice, language=lang)}>{escape(fallback)}</Say>"
    if not settings.er_vet_number:
        return f"{HEADER}<Response>{say_intro}{say_fallback}<Hangup/></Response>"
    case_id = handoff.get("caseId") or ""
    rev = handoff.get("revision") or ""
    whisper_url = f"{base_http}/twiml/whisper?case={case_id}&rev={rev}"
    number = f"<Number {_attrs(url=whisper_url, method='POST')}>{escape(settings.er_vet_number)}</Number>"
    caller_id = settings.twilio_from_number
    dial = f"<Dial {_attrs(timeout=25, answerOnBridge=True, callerId=caller_id)}>{number}</Dial>"
    return f"{HEADER}<Response>{say_intro}{dial}{say_fallback}</Response>"


def whisper_twiml(settings: Settings, script: str) -> str:
    """Played only to the vet (called party) before the bridge; the owner never hears it."""
    say = f"<Say {_attrs(voice='Google.' + settings.voice_en, language='en-US')}>{escape(script)}</Say>"
    return f"{HEADER}<Response>{say}<Pause length=\"1\"/></Response>"
