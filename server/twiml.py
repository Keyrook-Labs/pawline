"""TwiML builders for ConversationRelay and the vet-accepted transfer (whisper, press 1, dial status)."""

from __future__ import annotations

from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from . import directory as clinics_dir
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
    tts_provider = settings.tts_provider or "Google"
    stt_provider = settings.transcription_provider or "Google"
    speech_model = settings.speech_model or "telephony"
    relay = _attrs(
        url=f"{base_ws}/ws/relay",
        language="en-US",
        ttsProvider=tts_provider,
        voice=settings.voice_en,
        transcriptionProvider=stt_provider,
        speechModel=speech_model,
        interruptible="true",
        reportInputDuringAgentSpeech="any",
        partialPrompts="true",
        partialPromptOnHangup="false",
        events="speaker-events",
        dtmfDetection="true",
        welcomeGreetingInterruptible="any",
        hints="Biscuit,Mochi,xylitol,birch sugar,sugar-free gum,ibuprofen,acetaminophen,Tylenol,Advil,theobromine,"
              "lily,Easter lily,peace lily,calla lily,Peruvian lily,Alstroemeria,lily of the valley,pollen,vase water,"
              "lirio,raisins,español",
    )
    en = _attrs(code="en-US", ttsProvider=tts_provider, voice=settings.voice_en, transcriptionProvider=stt_provider,
                speechModel=speech_model)
    es = _attrs(code="es-US", ttsProvider=tts_provider, voice=settings.voice_es, transcriptionProvider=stt_provider,
                speechModel=speech_model)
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


DIAL_TIMEOUT_S = 25
ACCEPT_TIMEOUT_S = 8


def _say_voice(settings: Settings, spanish: bool) -> str:
    """Twilio <Say> supports Google/Polly voices only; never pass ElevenLabs IDs into <Say>."""
    default = "es-US-Neural2-A" if spanish else "en-US-Neural2-F"
    configured = settings.voice_es if spanish else settings.voice_en
    if (settings.tts_provider or "Google").lower() == "google" and configured.startswith(("en-", "es-")):
        return f"Google.{configured}"
    return f"Google.{default}"


def _say(settings: Settings, text: str, spanish: bool) -> str:
    voice = _say_voice(settings, spanish)
    return f"<Say {_attrs(voice=voice, language='es-US' if spanish else 'en-US')}>{escape(text)}</Say>"


def handoff_query(token: str | None, case: dict | None, handoff: dict | None) -> str:
    """Query string for the transfer webhooks. The case and revision let them work even after a restart."""
    handoff = handoff or {}
    params = {"h": token, "case": handoff.get("caseId") or (case or {}).get("caseId"),
              "rev": handoff.get("revision") or (case or {}).get("revision")}
    return urlencode({k: v for k, v in params.items() if v})


def fallback_text(case: dict | None, spanish: bool) -> str:
    """What the owner hears when no vet accepted. Only a verified clinic is ever named."""
    case = case or {}
    apcc = clinics_dir.APCC_PHONE
    verified = case.get("erDirectory") == clinics_dir.VERIFIED
    case_id = str(case.get("caseId") or "").replace("-", " ")
    if spanish:
        go = (f"{case['erClinicName']}, en {case['erClinicAddress']}. Llame en camino al {case['erClinicPhone']}"
              if verified else "el hospital veterinario de urgencias 24 horas más cercano")
        text = f"Lo siento mucho, no pude conectarle con el veterinario de guardia. No espere: vaya ahora a {go}."
        text += f" En camino, llame a ASPCA Control de Envenenamientos al {apcc}."
        return text + (f" Su número de caso es {case_id}." if case_id else "")
    go = (f"{case['erClinicName']} at {case['erClinicAddress']}, and call them on the way at {case['erClinicPhone']}"
          if verified else "your nearest 24 hour emergency animal hospital")
    text = f"I'm so sorry, I couldn't connect you with the on-call vet. Please don't wait: go now to {go}."
    text += f" You can also call ASPCA Animal Poison Control at {apcc}."
    return text + (f" Your case number is {case_id}." if case_id else "")


def handoff_twiml(
    settings: Settings, base_http: str, handoff: dict | None, case: dict | None = None, token: str | None = None,
    *, relay_failed: bool = False, language: str = "en-US",
) -> str:
    """Twilio calls <Connect action> after ConversationRelay ends; HandoffData carries our payload."""
    if not handoff or handoff.get("reason") != "er_vet_handoff":
        if relay_failed:
            spanish = str(language).lower().startswith("es")
            apcc = clinics_dir.APCC_PHONE
            msg = (
                f"Lo siento, nuestra línea automatizada tuvo un problema técnico. Si su mascota tiene una emergencia, "
                f"vaya ahora al hospital veterinario de urgencias 24 horas más cercano o llame a ASPCA Control de "
                f"Envenenamientos al {apcc}."
                if spanish else
                f"I'm sorry, our automated line hit a technical issue. If your pet is having an emergency, go straight "
                f"to your nearest 24 hour emergency animal hospital or call ASPCA Animal Poison Control at {apcc}."
            )
            return f"{HEADER}<Response>{_say(settings, msg, spanish)}<Hangup/></Response>"
        return f"{HEADER}<Response><Hangup/></Response>"
    spanish = str(handoff.get("language", "en-US")).lower().startswith("es")
    intro = ("Le conecto ahora con el veterinario de urgencias de guardia. No cuelgue." if spanish else
             "Connecting you to the on-call emergency veterinarian now. Please stay on the line.")
    say_intro = _say(settings, intro, spanish)
    if not settings.er_vet_number:
        fallback = _say(settings, fallback_text(case, spanish), spanish)
        return f"{HEADER}<Response>{say_intro}{fallback}<Hangup/></Response>"
    query = handoff_query(token, case, handoff)
    whisper_url = f"{base_http}/twilio/vet-whisper?{query}"
    action_url = f"{base_http}/twilio/dial-status?{query}"
    number = f"<Number {_attrs(url=whisper_url, method='POST')}>{escape(settings.er_vet_number)}</Number>"
    attrs = _attrs(action=action_url, method="POST", timeout=DIAL_TIMEOUT_S, answerOnBridge=True,
                   callerId=settings.twilio_from_number)
    # With an action URL, Twilio continues with /twilio/dial-status: nothing after <Dial> would run.
    return f"{HEADER}<Response>{say_intro}<Dial {attrs}>{number}</Dial></Response>"


def vet_whisper_twiml(settings: Settings, script: str, response_url: str) -> str:
    """Screening TwiML, heard only by the vet. It may use just <Say>, <Play>, <Gather> and <Hangup>.

    ``actionOnEmptyResult`` sends silence (or a voicemail box) to the same handler, and the trailing <Hangup> means the
    owner is never bridged without a 1.
    """
    say = f"<Say {_attrs(voice=_say_voice(settings, False), language='en-US')}>{escape(script)}</Say>"
    gather = _attrs(input="dtmf", numDigits=1, action=response_url, method="POST", timeout=ACCEPT_TIMEOUT_S,
                    actionOnEmptyResult=True)
    return f"{HEADER}<Response><Gather {gather}>{say}</Gather><Hangup/></Response>"


def vet_response_twiml(accepted: bool) -> str:
    """An empty response ends screening, and Twilio bridges the vet to the owner."""
    return f"{HEADER}<Response/>" if accepted else f"{HEADER}<Response><Hangup/></Response>"


def dial_status_twiml(settings: Settings, connected: bool, case: dict | None, spanish: bool) -> str:
    if connected:
        case_id = str((case or {}).get("caseId") or "").replace("-", " ")
        if spanish:
            text = "Gracias por llamar a Pawline. Le deseo lo mejor a su mascota."
            text += f" Su número de caso es {case_id}." if case_id else ""
        else:
            text = "Thank you for calling Pawline. I hope your pet feels better soon."
            text += f" Your case number is {case_id}." if case_id else ""
    else:
        text = fallback_text(case, spanish)
    return f"{HEADER}<Response>{_say(settings, text, spanish)}<Hangup/></Response>"
