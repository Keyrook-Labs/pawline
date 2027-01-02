import { useCallback, useEffect, useRef, useState } from "react";
import { AuditLog } from "./components/AuditLog";
import { CaseCard, LatestExchange } from "./components/CaseCard";
import { CaseSwitcher } from "./components/CaseSwitcher";
import { ClinicalHero } from "./components/ClinicalHero";
import { ErBayMap } from "./components/ErBayMap";
import { Inspector } from "./components/Inspector";
import { SheetPreview } from "./components/IntakeSheet";
import { JourneyBar } from "./components/JourneyBar";
import { PatientCard } from "./components/PatientCard";
import { PrintSheet } from "./components/SbarCard";
import { SmsHandoff } from "./components/SmsHandoff";
import { ToxinGuide } from "./components/ToxinGuide";
import { TransferBar } from "./components/TransferBar";
import { Transcript } from "./components/Transcript";
import { CheckIcon, VoiceLine, type LineState } from "./components/VoiceLine";
import { VoiceTelemetryStrip } from "./components/VoiceTelemetryStrip";
import { SCENARIOS, demoScenario, demoSessionId, runDemoReplay, sleep, type DemoDriver, type DemoFlag, type ScenarioId } from "./lib/demo";
import { Foley, armOnGesture } from "./lib/foley";
import { randomSessionId, wsBase } from "./lib/format";
import { journeySteps } from "./lib/journey";
import { buildSbar } from "./lib/sbar";
import { SimRelay, interruptIfSpeaking, openConsoleFeed } from "./lib/relay";
import { DEFAULT_OS_VOICE_MUTED, SimSpeaker } from "./lib/speech";
import { EMPTY_PIN } from "./lib/snapshot";
import { startTwilioCall, type TwilioCallHandle } from "./lib/twilio";
import { lineDot, lineText, playVet, transferPhase, type VetAction } from "./lib/transfer";
import type { Clinic, DirectoryKind, Snapshot } from "./lib/types";
import { PSTN_FEED, isPhoneCall, watchStatus } from "./lib/watch";

export type TabId = "care" | "transcript" | "handoff" | "audit";

export const TABS: { id: TabId; label: string }[] = [
  { id: "care", label: "Care & ER Map" },
  { id: "transcript", label: "Live Transcript" },
  { id: "handoff", label: "SMS & Vet Handoff" },
  { id: "audit", label: "Audit Log" },
];

function initialTab(): TabId {
  const t = new URLSearchParams(window.location.search).get("tab");
  return TABS.some((x) => x.id === t) ? (t as TabId) : "care";
}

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
  const [guide, setGuide] = useState(false);
  const [consoleKey, setConsoleKey] = useState(() => localStorage.getItem("pawline.consoleKey") ?? "");
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [demoClinics, setDemoClinics] = useState<Clinic[]>([]);
  const [idleDirectory, setIdleDirectory] = useState<DirectoryKind>("demo");
  const [watching, setWatching] = useState(false);
  const [vetBusy, setVetBusy] = useState(false);
  const [cueStep, setCueStep] = useState(0);
  const [tab, setTab] = useState<TabId>(initialTab);
  const [demoOn, setDemoOn] = useState(false);
  const [scenarioId, setScenarioId] = useState<ScenarioId>(() => demoScenario(window.location.search) ?? "biscuit");
  const [sheetOpen, setSheetOpen] = useState(false);
  const scenario = SCENARIOS[scenarioId];
  const [tonesMuted, setTonesMuted] = useState(() => localStorage.getItem("pawline.tones") === "off");

  const speaker = useRef(new SimSpeaker({ muted: DEFAULT_OS_VOICE_MUTED }));
  const relay = useRef<SimRelay | null>(null);
  const feed = useRef<ReturnType<typeof openConsoleFeed> | null>(null);
  const voiceAttempt = useRef<AbortController | null>(null);
  const call = useRef<TwilioCallHandle | null>(null);
  const recog = useRef<Recognition | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const lineRef = useRef<LineState>("idle");
  const snapRef = useRef<Snapshot | null>(null);
  const pendingEnd = useRef<LineState | null>(null);
  const cutInSent = useRef(false);
  const foley = useRef(new Foley({ muted: localStorage.getItem("pawline.tones") === "off" }));
  const demoAbort = useRef<AbortController | null>(null);
  const chimeMark = useRef<string | null>(null);

  const setLine = useCallback((l: LineState) => {
    lineRef.current = l;
    setLineState(l);
    if (l === "ended" || l === "handoff") setEndedAt(Date.now());
  }, []);

  useEffect(() => {
    snapRef.current = snap;
  }, [snap]);

  // WebAudio foley is armed only by a trusted user gesture; autoplayed demos stay silent until one.
  useEffect(() => armOnGesture(window, foley.current), []);

  // Once the vet presses 1 to bridge (or bridge is confirmed), the browser line stops the agent's audio.
  const vetConnected = !!snap?.handoff && (transferPhase(snap.handoff.status) === "accepted" || transferPhase(snap.handoff.status) === "connected");
  useEffect(() => {
    // Simulator line only (it alone has a relay): a WebRTC caller is still on the call, now with the vet.
    if (!vetConnected || lineRef.current !== "live" || !relay.current) return;
    pendingEnd.current = null;
    relay.current.close();
    relay.current = null;
    speaker.current.reset();
    setLine("handoff");
  }, [setLine, vetConnected]);

  // Soft chime once when the ER handoff or a Rev 2+ escalation commits.
  useEffect(() => {
    if (!snap) return;
    const rev = snap.case?.revision ?? 0;
    const mark = snap.handoff ? `${snap.sessionId}:handoff` : rev >= 2 ? `${snap.sessionId}:rev${rev}` : null;
    if (mark && mark !== chimeMark.current) {
      chimeMark.current = mark;
      foley.current.chime();
    }
  }, [snap]);

  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => setHealth(null));
    fetch("/api/clinics")
      .then((r) => r.json())
      .then((d) => {
        setClinics(d.clinics ?? []);
        setDemoClinics(d.demoClinics ?? []);
        setIdleDirectory(d.directory === "verified" ? "verified" : "demo");
      })
      .catch(() => undefined);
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
    voiceAttempt.current?.abort();
    voiceAttempt.current = null;
    call.current?.hangup();
    call.current = null;
    recog.current?.stop();
    speaker.current.reset();
    pendingEnd.current = null;
  }, []);

  useEffect(() => teardown, [teardown]);

  const subscribe = useCallback(
    (sessionId: string, accept: (s: Snapshot) => boolean = () => true) => {
      const retryNotice = "Console offline. Reconnecting…";
      const ws = openConsoleFeed(
        wsBase(),
        sessionId,
        consoleKey,
        (s) => {
          if (feed.current === ws && accept(s)) setSnap(s);
        },
        (st) => {
          if (feed.current !== ws) return;
          if (st === "retrying") return setNotice(retryNotice);
          if (st === "open" || st === "waiting") {
            setNotice((prev) => prev === retryNotice ? null : prev);
            if (st === "waiting" && sessionId === PSTN_FEED) setSnap(null);
            return;
          }
          if (st === "denied") setNotice("Console refused. Check the operator key in Inspector.");
          else setNotice("Console offline. Check the server and operator key.");
          if (sessionId === PSTN_FEED && lineRef.current === "watching") {
            setWatching(false);
            setLine("idle");
          }
        },
      );
      feed.current = ws;
    },
    [consoleKey, setLine],
  );

  const answer = useCallback(async (demo: DemoFlag | false = false): Promise<boolean> => {
    teardown();
    setWatching(false);
    setSnap(null);
    setCueStep(0);
    setNotice(null);
    cutInSent.current = false;
    foley.current.ring();
    const id = demo ? demoSessionId() : randomSessionId();
    subscribe(id);
    const r = new SimRelay(wsBase(), id, {
      onText: (token, last, lang) => speaker.current.push(token, last, lang),
      onLanguage: () => undefined,
      onEnd: (data) => {
        pendingEnd.current = data ? "handoff" : "ended";
      },
      onClose: () => {
        if (relay.current === r && lineRef.current === "live" && !pendingEnd.current) {
          teardown();
          setLine("ended");
          setNotice("Browser line disconnected. Answer again to start a new call.");
        }
      },
    }, demo);
    relay.current = r;
    setVia("sim");
    setStartedAt(Date.now());
    setEndedAt(null);
    setLine("connecting");
    try {
      await r.connect();
      if (relay.current !== r || !r.open) return false;
      setLine("live");
      return true;
    } catch {
      if (relay.current !== r) return false;
      teardown();
      setNotice("Could not reach /ws/relay. Is the Pawline server running?");
      setStartedAt(null);
      setLine("idle");
      return false;
    }
  }, [setLine, subscribe, teardown]);

  /** Stop the guided replay (if any) and forget its throwaway server session. */
  const stopDemo = useCallback(() => {
    const ac = demoAbort.current;
    demoAbort.current = null;
    ac?.abort();
    setDemoOn(false);
    const sid = snapRef.current?.sessionId;
    if (snapRef.current?.demo && sid) {
      void fetch(`/api/sessions/${encodeURIComponent(sid)}/reset`, { method: "POST" }).catch(() => undefined);
    }
  }, []);

  const hangup = useCallback(() => {
    stopDemo();
    teardown();
    setMicActive(false);
    setLine("ended");
  }, [setLine, stopDemo, teardown]);

  const viaTwilio = useCallback(async () => {
    stopDemo();
    teardown();
    setWatching(false);
    setSnap(null);
    setNotice(null);
    setVia("twilio");
    setLine("connecting");
    setStartedAt(null);
    setEndedAt(null);
    const attempt = new AbortController();
    voiceAttempt.current = attempt;
    const reconnecting = "Twilio audio interrupted. Reconnecting…";
    try {
      const handle = await startTwilioCall(attempt.signal, (failed) => {
        if (voiceAttempt.current !== attempt) return;
        teardown();
        setLine("ended");
        setNotice(failed ? "Twilio call failed. Check your connection and microphone." : null);
      }, (connected) => {
        if (voiceAttempt.current !== attempt) return;
        if (!connected) return setNotice(reconnecting);
        setNotice((prev) => prev === reconnecting ? null : prev);
        setStartedAt((start) => start ?? Date.now());
        setLine("live");
      });
      if (voiceAttempt.current !== attempt) return;
      call.current = handle;
      subscribe(PSTN_FEED, isPhoneCall);
    } catch {
      if (voiceAttempt.current !== attempt) return;
      teardown();
      setVia(null);
      setLine("idle");
      setNotice("Twilio WebRTC unavailable. Check the microphone and Voice SDK setup, or use Answer Line.");
    }
  }, [setLine, stopDemo, subscribe, teardown]);

  /** Barge-in: stop simulated TTS and report what the caller actually heard. */
  const cutIn = useCallback(() => interruptIfSpeaking(speaker.current, relay.current), []);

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
      if (call.current) return call.current.dtmf(d);
      foley.current.dtmf(d);
      cutIn();
      relay.current?.dtmf(d);
    },
    [cutIn],
  );

  const runCue = useCallback(
    async (step: number) => {
      setCueStep((s) => Math.max(s, step));
      if (step === 1) {
        const current = relay.current;
        for (const d of scenario.pin) {
          if (!current || current !== relay.current) return;
          pressKey(d);
          await sleep(220);
        }
      } else if (step === 2) {
        sendCaller(scenario.report);
      } else {
        cutInSent.current = true;
        sendCaller(scenario.cutIn);
      }
    },
    [pressKey, scenario, sendCaller],
  );

  /** The caller text box lives on the transcript tab: switch there, then focus it. */
  const focusCallerInput = useCallback(() => {
    setTab("transcript");
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }, []);

  const bargeIn = useCallback(() => {
    if (!cutInSent.current && cueStep >= 2) {
      void runCue(3);
      return;
    }
    cutIn();
    focusCallerInput();
  }, [cueStep, cutIn, focusCallerInput, runCue]);

  const talkStart = useCallback(() => {
    cutIn();
    const W = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
    const Ctor = W.SpeechRecognition ?? W.webkitSpeechRecognition;
    if (!Ctor) {
      setNotice("Speech recognition is unavailable in this browser: type the caller's words in the transcript box.");
      focusCallerInput();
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
  }, [cutIn, focusCallerInput, sendCaller]);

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
    if (watching) {
      setSnap(null); // keep watching for the next phone call
      return;
    }
    hangup();
    setSnap(null);
    setStartedAt(null);
    setLine("idle");
  };

  /** The simulated vet on a simulator call; the server runs the same state machine Twilio drives. */
  const onVet = useCallback(async (action: VetAction) => {
    const sid = snapRef.current?.sessionId;
    if (!sid) return;
    setVetBusy(true);
    const ok = await playVet(sid, action).catch(() => false);
    setVetBusy(false);
    if (!ok) setNotice("The simulated vet could not respond. Is the Pawline server running?");
  }, []);

  /** Guided replay: a fresh SIM-DEMO session driven through the live /ws/relay protocol. */
  const startDemo = useCallback((id: ScenarioId) => {
    stopDemo();
    setWatching(false);
    const picked = SCENARIOS[id];
    const ac = new AbortController();
    demoAbort.current = ac;
    setDemoOn(true);
    setSheetOpen(false);
    const driver: DemoDriver = {
      answer: () => answer(picked.flag),
      key: (d) => pressKey(d),
      say: (text) => sendCaller(text),
      bargeIn: (text) => {
        cutInSent.current = true;
        sendCaller(text); // interrupt frame with utteranceUntilInterrupt, then the prompt
      },
      showTab: (t) => setTab(t),
      cue: (n) => setCueStep((v) => Math.max(v, n)),
      speaking: () => speaker.current.speaking,
      pinVerified: () => !!snapRef.current?.pin.verified,
      revision: () => snapRef.current?.case?.revision ?? 0,
      handoffStatus: () => snapRef.current?.handoff?.status ?? null,
      vetAccepts: () => void onVet("accept"),
      sleep,
    };
    void runDemoReplay(driver, ac.signal, undefined, picked).then((result) => {
      if (demoAbort.current !== ac) return;
      demoAbort.current = null; // finished: the demo session stays on screen until toggled off
      if (result === "failed") setNotice("The demo replay could not finish. Is the Pawline server running?");
    });
  }, [answer, onVet, pressKey, sendCaller, stopDemo]);

  /** Stop everything and return the console to its idle state. */
  const clearConsole = useCallback(() => {
    stopDemo();
    teardown();
    setWatching(false);
    setMicActive(false);
    setSnap(null);
    setCueStep(0);
    setNotice(null);
    setSheetOpen(false);
    setTab("care");
    setStartedAt(null);
    setLine("idle");
  }, [setLine, stopDemo, teardown]);

  /** Watch Live Calls: follow phone calls on the phone-only feed, without placing a call from this browser. */
  const toggleWatch = useCallback(() => {
    if (watching) {
      clearConsole();
      return;
    }
    clearConsole();
    setVia(null);
    setWatching(true);
    setLine("watching");
    subscribe(PSTN_FEED, isPhoneCall);
  }, [clearConsole, setLine, subscribe, watching]);

  const toggleDemo = useCallback(() => {
    if (demoOn) clearConsole();
    else startDemo(scenarioId);
  }, [clearConsole, demoOn, scenarioId, startDemo]);

  /** Switching cases replays the other one if a replay is on screen; otherwise it just resets to idle. */
  const switchCase = useCallback(
    (id: ScenarioId) => {
      if (id === scenarioId) return;
      setScenarioId(id);
      if (demoOn) startDemo(id);
      else clearConsole();
    },
    [clearConsole, demoOn, scenarioId, startDemo],
  );

  // ?demo=1 / ?demo=2 start a guided replay on load (judging and screenshots). Audio stays off until a gesture.
  useEffect(() => {
    const requested = demoScenario(window.location.search);
    if (!requested) return;
    const id = window.setTimeout(() => startDemo(requested), 400);
    return () => {
      window.clearTimeout(id);
      stopDemo();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const toggleTones = () => {
    const next = !tonesMuted;
    setTonesMuted(next);
    foley.current.setMuted(next);
    localStorage.setItem("pawline.tones", next ? "off" : "on");
  };

  // If the case disappears (new call on the operator feed), don't let the sheet pop back up for the next one.
  const hasCase = !!snap?.case;
  useEffect(() => {
    if (!hasCase) setSheetOpen(false);
  }, [hasCase]);

  const progress = speaker.current.progress();
  // A watched phone call is timed by the server's clock: it began before this console saw it.
  const phoneOver = !!snap && (snap.status === "ended" || (!!snap.handoff && transferPhase(snap.handoff.status) === "failed") || snap.handoff?.status === "completed");
  const elapsed = watching
    ? snap ? Math.max(0, (phoneOver ? snap.now : Date.now() / 1000) - snap.startedAt) : 0
    : startedAt ? ((endedAt ?? Date.now()) - startedAt) / 1000 : 0;
  const pin = snap?.pin ?? EMPTY_PIN;
  const pinEcho = pin.verified ? "••••" : pin.buffer;
  const hist = snap?.assessmentHistory ?? [];
  const prev = hist.length ? hist[hist.length - 1] : null;
  const c = snap?.case ?? null;
  const directory = snap ? (snap.directory ?? "demo") : idleDirectory;
  const shownClinics = snap?.clinics?.length ? snap.clinics : directory === "demo" && demoClinics.length ? demoClinics : clinics;
  const language = snap?.language ?? "en-US";

  const tools = snap?.tools ?? [];
  const live = line === "live";
  const caseClinic = c && c.erDirectory !== "none" ? (shownClinics.find((x) => x.id === c.erClinicId) ?? snap?.recommendedClinic ?? null) : null;
  const sbar = buildSbar({
    caseData: c,
    assessment: snap?.assessment ?? null,
    pet: snap?.pet ?? null,
    revisions: snap?.revisions ?? [],
    clinic: caseClinic,
    handoff: snap?.handoff ?? null,
    voiceTelemetry: snap?.voiceTelemetry,
  });

  const openSheet = sbar ? () => setSheetOpen(true) : undefined;
  const steps = journeySteps({
    pet: snap?.pet ?? null,
    slots: snap?.slots,
    assessment: snap?.assessment ?? null,
    caseData: c,
    handoff: snap?.handoff ?? null,
    transferPending: snap?.transferPending,
    redFlag: snap?.redFlag ?? null,
  });
  const statusText = watching
    ? snap?.handoff ? lineText(snap.handoff) : watchStatus(snap)
    : line === "handoff" ? lineText(snap?.handoff) : undefined;
  const statusDot: LineState | undefined =
    snap?.handoff && (watching || line === "handoff") ? lineDot(snap.handoff) : watching && snap?.status === "active" ? "live" : undefined;
  // A demo session stays on screen after its replay ends; only a real visitor call locks the switcher.
  const visitorOnLine = (live || line === "connecting") && !demoOn && !snap?.demo;

  const tabBadge = (id: TabId): string | null => {
    if (id === "audit") return String(tools.length);
    return null;
  };
  const tabDot = (id: TabId): boolean => (id === "handoff" ? !!snap?.handoff : false) && tab !== id;

  return (
    <>
    <div className="app" inert={sheetOpen && !!sbar}>
      <aside className="rail" aria-label="Caller line">
        <header className="brand">
          <span className="emblem" aria-hidden>
            <svg viewBox="0 0 24 24" width="16" height="16">
              <path d="M12 6v12M6 12h12" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" />
            </svg>
          </span>
          <div className="brand-text">
            <span className="wordmark">Pawline</span>
            <span className="tagline">Veterinary ER · Toxicology</span>
          </div>
          <button className={`toggle${muted ? "" : " toggle-on"}`} onClick={toggleVoice} aria-pressed={!muted} title="Robotic OS speech synthesis (real calls use Twilio Neural2 voices)">
            <span className="switch" aria-hidden>
              <i />
            </span>
            OS Voice: {muted ? "Off" : "On"}
          </button>
        </header>

        <PatientCard pet={snap?.pet ?? null} caseData={c} />

        <VoiceLine
          line={line}
          via={via}
          elapsed={elapsed}
          progress={progress}
          micActive={micActive}
          tick={tick}
          pin={pin}
          pinEcho={pinEcho}
          language={language}
          notice={notice}
          onAnswer={() => {
            stopDemo();
            void answer(false);
          }}
          onHangup={hangup}
          onTwilio={viaTwilio}
          onTalkStart={talkStart}
          onTalkEnd={talkEnd}
          onBargeIn={bargeIn}
          onKey={pressKey}
          watching={watching}
          listening={watching && !snap}
          onWatch={toggleWatch}
          statusText={statusText}
          statusDot={statusDot}
        />

        {!watching && (
        <nav className="cues" aria-label="Demo walkthrough">
          <span className="cues-title">Demo walkthrough</span>
          <ol>
            {scenario.cues.map((cue) => (
              <li key={cue.step}>
                <button className={`cue${cueStep >= cue.step ? " cue-done" : ""}`} disabled={!live} onClick={() => runCue(cue.step)} title={cue.detail}>
                  <span className="cue-n">{cueStep >= cue.step ? <CheckIcon /> : cue.step}</span>
                  <span className="cue-label">{cue.label}</span>
                </button>
              </li>
            ))}
          </ol>
        </nav>
        )}
      </aside>

      <main className="main">
        <header className="topnav">
          <div className="crumbs">
            <CaseSwitcher value={scenarioId} onChange={switchCase} disabled={visitorOnLine} />
            {c && <span className="crumb-now">{c.caseId}</span>}
            <span className="meta-pill">LLM {String(health?.llm ?? snap?.llm ?? "mock")}</span>
          </div>
          <span className="disclaimer">Triage aid only. A licensed vet makes the clinical call.</span>
          <div className="top-actions">
            <button
              className={`btn btn-soft btn-demo${demoOn ? " btn-demo-on" : ""}`}
              onClick={toggleDemo}
              aria-pressed={demoOn}
              title={`Guided ${scenario.pet} triage replay (about 25 seconds) on a fresh, unsaved demo session`}
            >
              {demoOn ? "Stop Demo" : "Demo Call"}
              <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden className="demo-glyph">
                {demoOn ? <rect x="2" y="2" width="8" height="8" rx="1.6" fill="currentColor" /> : <path d="M3 1.8v8.4c0 .5.5.8.9.5l6.4-4.2c.4-.3.4-.8 0-1L3.9 1.3c-.4-.3-.9 0-.9.5Z" fill="currentColor" />}
              </svg>
            </button>
            <button
              className="btn btn-soft"
              onClick={() => {
                setDrawer(false);
                setGuide((g) => !g);
              }}
              aria-expanded={guide}
              title="Toxin reference and what-if dose check"
            >
              Toxin Guide
            </button>
            <button
              className="btn btn-soft"
              onClick={() => {
                setGuide(false);
                setDrawer((d) => !d);
              }}
              aria-expanded={drawer}
              aria-label="Protocol Inspector"
              title="Protocol Inspector"
            >
              Inspector
            </button>
            <button className="btn btn-soft" onClick={reset} disabled={!snap}>
              Reset
            </button>
          </div>
        </header>

        <div className="workspace">
          <JourneyBar steps={steps} onOpenSheet={openSheet} />
          <ClinicalHero
            assessment={snap?.assessment ?? null}
            caseData={c}
            pet={snap?.pet ?? null}
            previousDose={prev?.doseMgKg ?? null}
            previousRevision={prev?.revision ?? null}
            redFlag={snap?.redFlag ?? null}
            listening={watching && !snap}
          />
          <VoiceTelemetryStrip telemetry={snap?.voiceTelemetry} />

          <div className="tabs-row">
          <div className="tabs" role="tablist" aria-label="Case views">
            {TABS.map((t) => (
              <button
                key={t.id}
                role="tab"
                id={`tab-${t.id}`}
                data-tab={t.id}
                aria-selected={tab === t.id}
                aria-controls={`panel-${t.id}`}
                className={`tab${tab === t.id ? " tab-on" : ""}`}
                onClick={() => setTab(t.id)}
              >
                {t.label}
                {tabBadge(t.id) !== null && <span className="tab-count num">({tabBadge(t.id)})</span>}
                {tabDot(t.id) && <span className="tab-dot" aria-label="new" />}
              </button>
            ))}
          </div>
          <TransferBar handoff={snap?.handoff ?? null} mode={snap?.mode} onVet={onVet} busy={vetBusy} />
          </div>

          <div className={`tab-panel panel-${tab}`} role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === "care" && (
              <div className="care-grid">
                <ErBayMap clinics={shownClinics} caseData={c} directory={watching && !snap ? "listening" : directory} />
                <div className="care-side">
                  <CaseCard caseData={c} pet={snap?.pet ?? null} assessment={snap?.assessment ?? null} revisions={snap?.revisions ?? []} redFlag={!!snap?.redFlag} />
                  <LatestExchange entries={snap?.transcript ?? []} onOpen={() => setTab("transcript")} />
                  {!c && (
                    <section className="redflag-ref" aria-label="Emergency ER thresholds">
                      <header className="redflag-head">
                        <h3>ER red-flag thresholds</h3>
                        <button type="button" className="link-btn" onClick={() => setGuide(true)}>
                          Toxin guide →
                        </button>
                      </header>
                      <dl className="redflag-list">
                        <div><dt>Lilies (cats)</dt><dd className="t-crit">Any contact · ER</dd></div>
                        <div><dt>Xylitol</dt><dd className="t-crit">&ge; 100 mg/kg · ER</dd></div>
                        <div><dt>Theobromine</dt><dd className="t-warn">&ge; 40 mg/kg · Cardiac</dd></div>
                        <div><dt>Grapes / raisins</dt><dd className="t-crit">Any dose · ER</dd></div>
                      </dl>
                    </section>
                  )}
                </div>
              </div>
            )}
            {tab === "transcript" && (
              <Transcript
                entries={snap?.transcript ?? []}
                partialPrompt={snap?.partialPrompt ?? null}
                progress={progress}
                language={language}
                canSend={line === "live" && via === "sim"}
                onSend={sendCaller}
                inputRef={inputRef}
                emptyText={watching ? "Listening for live Twilio PSTN calls... What the caller says appears here." : undefined}
              />
            )}
            {tab === "handoff" && (
              <SmsHandoff
                sms={snap?.sms ?? []}
                handoff={snap?.handoff ?? null}
                sbar={sbar}
                onPrint={() => window.print()}
                onOpenSheet={openSheet}
                mode={snap?.mode}
                onVet={onVet}
                vetBusy={vetBusy}
              />
            )}
            {tab === "audit" && <AuditLog tools={tools} />}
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
        owners={[snap?.pet?.owner, c?.owner]}
        tonesMuted={tonesMuted}
        onToggleTones={toggleTones}
        canGlitch={line === "live" && via === "sim"}
        onSimulateGlitch={() => {
          cutIn();
          relay.current?.error("Simulated STT line dropout", 64101);
        }}
        canNudge={line === "live" && via === "sim" && snap?.status === "active" && !snap.transferPending && !snap.handoff}
        onTestSilenceNudge={() => relay.current?.silenceNudge()}
        canPartial={line === "live" && via === "sim" && snap?.status === "active"}
        partialPrompt={snap?.partialPrompt ?? null}
        onTestPartialCaption={() => {
          const sample = snap?.language === "es-US"
            ? "Mi PIN es 2409 y mi teléfono 206-555-0199 — Biscuit comió chocolate negro"
            : "My clinic PIN is 2409 and callback 206-555-0199 — Biscuit ate dark chocolate";
          relay.current?.partialPrompt(sample, snap?.language ?? "en-US");
        }}
      />
      <ToxinGuide
        open={guide}
        onClose={() => setGuide(false)}
        assessment={snap?.assessment ?? null}
        caseId={c?.caseId ?? null}
      />
    </div>
    {sheetOpen && sbar && <SheetPreview brief={sbar} onClose={() => setSheetOpen(false)} onPrint={() => window.print()} />}
    <PrintSheet brief={sbar} />
    </>
  );
}
