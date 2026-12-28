import { useCallback, useEffect, useRef, useState } from "react";
import { CareCards } from "./components/CareCards";
import { ErBayMap } from "./components/ErBayMap";
import { Inspector } from "./components/Inspector";
import { ToolFeed } from "./components/ToolFeed";
import { ToxinMeter } from "./components/ToxinMeter";
import { Transcript } from "./components/Transcript";
import { TriageChart } from "./components/TriageChart";
import { VoiceLine, type LineState } from "./components/VoiceLine";
import { DEMO_CUT_IN, DEMO_PIN, DEMO_REPORT, sleep } from "./lib/demo";
import { playDtmf } from "./lib/dtmf";
import { langLabel, randomSessionId, wsBase } from "./lib/format";
import { TIER_LABEL, TIER_TONE } from "./lib/meter";
import { SimRelay, openConsoleFeed } from "./lib/relay";
import { DEFAULT_OS_VOICE_MUTED, SimSpeaker } from "./lib/speech";
import { EMPTY_PIN } from "./lib/snapshot";
import { startTwilioCall, type TwilioCallHandle } from "./lib/twilio";
import type { Clinic, Snapshot } from "./lib/types";

type Recognition = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: (() => void) | null;
  start: () => void;
  stop: () => void;
};

export default function App() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [line, setLineState] = useState<LineState>("idle");
  const [via, setVia] = useState<"sim" | "twilio" | null>(null);
  const [muted, setMuted] = useState(DEFAULT_OS_VOICE_MUTED);
  const [tick, setTick] = useState(0);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [endedAt, setEndedAt] = useState<number | null>(null);
  const [micActive, setMicActive] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [consoleKey, setConsoleKey] = useState(() => localStorage.getItem("pawline.consoleKey") ?? "");
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [cueStep, setCueStep] = useState(0);

  const speaker = useRef(new SimSpeaker({ muted: DEFAULT_OS_VOICE_MUTED }));
  const relay = useRef<SimRelay | null>(null);
  const feed = useRef<WebSocket | null>(null);
  const call = useRef<TwilioCallHandle | null>(null);
  const recog = useRef<Recognition | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const lineRef = useRef<LineState>("idle");
  const snapRef = useRef<Snapshot | null>(null);
  const pendingEnd = useRef<LineState | null>(null);
  const cutInSent = useRef(false);

  const setLine = useCallback((l: LineState) => {
    lineRef.current = l;
    setLineState(l);
    if (l === "ended" || l === "handoff") setEndedAt(Date.now());
  }, []);

  useEffect(() => {
    snapRef.current = snap;
  }, [snap]);

  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => setHealth(null));
    fetch("/api/clinics").then((r) => r.json()).then((d) => setClinics(d.clinics ?? [])).catch(() => undefined);
  }, []);

  // 10 Hz UI clock: drives TTS progress, the LED bar and the deferred relay close after `end`.
  useEffect(() => {
    const id = window.setInterval(() => {
      setTick((t) => t + 1);
      if (pendingEnd.current && !speaker.current.speaking) {
        const next = pendingEnd.current;
        pendingEnd.current = null;
        relay.current?.close();
        relay.current = null;
        setLine(next);
      }
    }, 100);
    return () => window.clearInterval(id);
  }, [setLine]);

  const teardown = useCallback(() => {
    relay.current?.close();
    relay.current = null;
    feed.current?.close();
    feed.current = null;
    call.current?.hangup();
    call.current = null;
    recog.current?.stop();
    speaker.current.reset();
    pendingEnd.current = null;
  }, []);

  useEffect(() => teardown, [teardown]);

  const subscribe = useCallback(
    (sessionId: string) => {
      feed.current = openConsoleFeed(wsBase(), sessionId, consoleKey, setSnap, (st) => {
        if (st === "denied") setNotice("Console feed refused: set the operator console key in the Protocol Inspector.");
      });
    },
    [consoleKey],
  );

  const answer = useCallback(async () => {
    teardown();
    setSnap(null);
    setCueStep(0);
    setNotice(null);
    cutInSent.current = false;
    const id = randomSessionId();
    subscribe(id);
    const r = new SimRelay(wsBase(), id, {
      onText: (token, last, lang) => speaker.current.push(token, last, lang),
      onLanguage: () => undefined,
      onEnd: (data) => {
        pendingEnd.current = data ? "handoff" : "ended";
      },
      onClose: () => {
        if (lineRef.current === "live" && !pendingEnd.current) setLine("ended");
      },
    });
    relay.current = r;
    setVia("sim");
    setStartedAt(Date.now());
    setEndedAt(null);
    setLine("connecting");
    try {
      await r.connect();
      setLine("live");
    } catch {
      setNotice("Could not reach /ws/relay. Is the Pawline server running?");
      setLine("idle");
    }
  }, [setLine, subscribe, teardown]);

  const hangup = useCallback(() => {
    teardown();
    setMicActive(false);
    setLine("ended");
  }, [setLine, teardown]);

  const viaTwilio = useCallback(async () => {
    teardown();
    setSnap(null);
    setNotice(null);
    setVia("twilio");
    setLine("connecting");
    try {
      subscribe("live");
      call.current = await startTwilioCall(() => setLine("ended"));
      setStartedAt(Date.now());
      setEndedAt(null);
      setLine("live");
    } catch (e) {
      feed.current?.close();
      setVia(null);
      setLine("idle");
      setNotice(`Twilio WebRTC unavailable (${(e as Error).message}). Answer Line runs the same relay protocol in-browser.`);
    }
  }, [setLine, subscribe, teardown]);

  /** Barge-in: stop simulated TTS and report what the caller actually heard. */
  const cutIn = useCallback(() => {
    const info = speaker.current.interrupt();
    if (info && relay.current) relay.current.interrupt(info.utteranceUntilInterrupt, info.durationUntilInterruptMs);
  }, []);

  const sendCaller = useCallback(
    (text: string) => {
      if (!relay.current) {
        setNotice("Caller text drives the in-browser line; on a Twilio call, just speak.");
        return;
      }
      cutIn();
      relay.current.prompt(text, snapRef.current?.language ?? "en-US");
    },
    [cutIn],
  );

  const pressKey = useCallback(
    (d: string) => {
      playDtmf(d);
      cutIn();
      relay.current?.dtmf(d);
    },
    [cutIn],
  );

  const runCue = useCallback(
    async (step: number) => {
      setCueStep((s) => Math.max(s, step));
      if (step === 1) {
        for (const d of DEMO_PIN) {
          pressKey(d);
          await sleep(220);
        }
      } else if (step === 2) {
        sendCaller(DEMO_REPORT);
      } else {
        cutInSent.current = true;
        sendCaller(DEMO_CUT_IN);
      }
    },
    [pressKey, sendCaller],
  );

  const bargeIn = useCallback(() => {
    if (!cutInSent.current && cueStep >= 2) {
      void runCue(3);
      return;
    }
    cutIn();
    inputRef.current?.focus();
  }, [cueStep, cutIn, runCue]);

  const talkStart = useCallback(() => {
    cutIn();
    const W = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
    const Ctor = W.SpeechRecognition ?? W.webkitSpeechRecognition;
    if (!Ctor) {
      setNotice("Speech recognition is unavailable in this browser: type the caller's words in the transcript box.");
      inputRef.current?.focus();
      return;
    }
    const r = new Ctor();
    r.lang = snapRef.current?.language ?? "en-US";
    r.interimResults = false;
    r.continuous = false;
    r.onresult = (ev) => {
      const res = ev.results[ev.results.length - 1];
      if (res && res.isFinal && res[0]) sendCaller(res[0].transcript);
    };
    r.onerror = () => setMicActive(false);
    recog.current = r;
    r.start();
    setMicActive(true);
  }, [cutIn, sendCaller]);

  const talkEnd = useCallback(() => {
    recog.current?.stop();
    setMicActive(false);
  }, []);

  const toggleVoice = () => {
    const next = !muted;
    setMuted(next);
    speaker.current.setMuted(next);
  };

  const reset = async () => {
    if (!snap) return;
    await fetch(`/api/sessions/${encodeURIComponent(snap.sessionId)}/reset`, {
      method: "POST",
      headers: consoleKey ? { "X-Console-Api-Key": consoleKey } : {},
    });
    hangup();
    setSnap(null);
    setLine("idle");
  };

  // ?demo=1 autoplays the three-step cue (used for judging and screenshots).
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("demo") !== "1") return;
    let cancelled = false;
    const waitQuiet = async (limitMs: number) => {
      const until = Date.now() + limitMs;
      while (speaker.current.speaking && Date.now() < until) await sleep(100);
    };
    (async () => {
      await sleep(400);
      await answer();
      await sleep(2600);
      if (!cancelled) await runCue(1);
      await sleep(800);
      await waitQuiet(14_000);
      await sleep(600);
      if (!cancelled) await runCue(2);
      await sleep(7600);
      if (!cancelled) await runCue(3);
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const progress = speaker.current.progress();
  const elapsed = startedAt ? ((endedAt ?? Date.now()) - startedAt) / 1000 : 0;
  const pin = snap?.pin ?? EMPTY_PIN;
  const pinEcho = pin.verified ? "••••" : pin.buffer;
  const hist = snap?.assessmentHistory ?? [];
  const prev = hist.length ? hist[hist.length - 1] : null;
  const c = snap?.case ?? null;
  const shownClinics = snap?.clinics?.length ? snap.clinics : clinics;
  const language = snap?.language ?? "en-US";

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 24 24" className="mark" aria-hidden>
            <rect x="0.5" y="0.5" width="23" height="23" rx="5" />
            <path d="M12 6v12M6 12h12" />
          </svg>
          <div>
            <div className="wordmark">PAWLINE</div>
            <div className="tagline">Pet poison &amp; after-hours ER triage line</div>
          </div>
        </div>
        <div className="top-status">
          {c ? (
            <span className={`tier tier-${TIER_TONE[c.tier]}`}>
              {c.caseId} · REV {c.revision} · {TIER_LABEL[c.tier]}
            </span>
          ) : (
            <span className="chip">No active case</span>
          )}
          <span className="chip mono">{langLabel(language)}</span>
          <span className="chip mono">LLM {String(health?.llm ?? snap?.llm ?? "mock")}</span>
          <span className="disclaimer">Educational triage aid · a licensed DVM makes the clinical call</span>
        </div>
        <div className="top-actions">
          <button className={`toggle${muted ? "" : " toggle-on"}`} onClick={toggleVoice} aria-pressed={!muted}>
            OS Voice: {muted ? "Off" : "On"}
          </button>
          <button className="btn btn-quiet" onClick={() => setDrawer((d) => !d)} aria-expanded={drawer}>
            Protocol
          </button>
        </div>
      </header>

      <main className="grid">
        <div className="col-left">
          <VoiceLine
            line={line}
            via={via}
            elapsed={elapsed}
            progress={progress}
            micActive={micActive}
            tick={tick}
            pin={pin}
            pinEcho={pinEcho}
            pet={snap?.pet ?? null}
            notice={notice}
            cueStep={cueStep}
            onAnswer={answer}
            onHangup={hangup}
            onTwilio={viaTwilio}
            onTalkStart={talkStart}
            onTalkEnd={talkEnd}
            onBargeIn={bargeIn}
            onKey={pressKey}
            onCue={runCue}
          />
          <ToolFeed tools={snap?.tools ?? []} />
        </div>
        <div className="col-right">
          <div className="row-top">
            <ToxinMeter
              assessment={snap?.assessment ?? null}
              previousDose={prev?.doseMgKg ?? null}
              previousRevision={prev?.revision ?? null}
            />
            <ErBayMap clinics={shownClinics} caseData={c} />
          </div>
          <div className="row-bottom">
            <TriageChart caseData={c} pet={snap?.pet ?? null} assessment={snap?.assessment ?? null} revisions={snap?.revisions ?? []} />
            <CareCards sms={snap?.sms ?? []} handoff={snap?.handoff ?? null} />
            <Transcript
              entries={snap?.transcript ?? []}
              progress={progress}
              language={language}
              canSend={line === "live" && via === "sim"}
              onSend={sendCaller}
              inputRef={inputRef}
            />
          </div>
        </div>
      </main>

      <Inspector
        open={drawer}
        onClose={() => setDrawer(false)}
        frames={snap?.frames ?? []}
        sessionId={snap?.sessionId ?? null}
        consoleKey={consoleKey}
        onConsoleKey={(k) => {
          setConsoleKey(k);
          localStorage.setItem("pawline.consoleKey", k);
        }}
        onReset={reset}
        health={health}
      />
    </div>
  );
}
