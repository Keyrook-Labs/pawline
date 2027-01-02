import type { PinState, Snapshot, TranscriptEntry } from "./types";

const ROLES = new Set(["caller", "agent", "system"]);

function arr<T>(v: unknown): T[] {
  return Array.isArray(v) ? (v as T[]) : [];
}

function num(v: unknown, fallback = 0): number {
  const n = typeof v === "number" ? v : typeof v === "string" ? Number(v) : NaN;
  return Number.isFinite(n) ? n : fallback;
}

function str(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : fallback;
}

function obj<T>(v: unknown): T | null {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as T) : null;
}

export const EMPTY_PIN: PinState = { buffer: "", failures: 0, remaining: 5, lockedFor: 0, verified: false };

/** Defensive parse of a server snapshot so the console never crashes on a partial frame. */
export function normalizeSnapshot(raw: unknown): Snapshot | null {
  const s = obj<Record<string, unknown>>(raw);
  if (!s || typeof s.sessionId !== "string" || !s.sessionId) return null;
  const pinRaw = obj<Record<string, unknown>>(s.pin) ?? {};
  const pin: PinState = {
    buffer: str(pinRaw.buffer).replace(/[^0-9•]/g, "").slice(0, 4),
    failures: num(pinRaw.failures),
    remaining: num(pinRaw.remaining, 5),
    lockedFor: Math.max(0, num(pinRaw.lockedFor)),
    verified: pinRaw.verified === true,
  };
  const transcript = arr<TranscriptEntry>(s.transcript)
    .filter((t) => t && ROLES.has(t.role) && typeof t.text === "string")
    .map((t) => ({ ...t, spoken: t.spoken ?? null, rolledBack: t.rolledBack ?? null }));
  const mode = s.mode === "twilio" ? "twilio" : "sim";
  const status = s.status === "handoff" || s.status === "ended" ? s.status : "active";
  return {
    sessionId: s.sessionId,
    mode,
    demo: s.demo === true,
    status,
    language: str(s.language, "en-US"),
    startedAt: num(s.startedAt),
    now: num(s.now),
    caller: typeof s.caller === "string" ? s.caller : null,
    llm: str(s.llm, "mock"),
    pin,
    pet: obj(s.pet),
    slots: obj(s.slots),
    transferPending: s.transferPending === true,
    assessment: obj(s.assessment),
    assessmentHistory: arr(s.assessmentHistory),
    clinics: arr(s.clinics),
    recommendedClinic: obj(s.recommendedClinic),
    case: obj(s.case),
    revisions: arr(s.revisions),
    sms: arr(s.sms),
    handoff: obj(s.handoff),
    redFlag: obj(s.redFlag),
    directory: s.directory === "none" || s.directory === "verified" ? s.directory : mode === "twilio" ? "none" : "demo",
    partialPrompt: str(s.partialPrompt) || null,
    transcript,
    tools: arr(s.tools),
    voiceTelemetry: obj(s.voiceTelemetry),
    frames: arr(s.frames),
  };
}

/** Pull a snapshot out of a console WebSocket message (`{type:"snapshot", session}`). */
export function parseConsoleMessage(data: string): Snapshot | null | "waiting" {
  try {
    const msg = JSON.parse(data) as { type?: string; session?: unknown };
    if (msg.type === "waiting") return "waiting";
    if (msg.type === "snapshot") return normalizeSnapshot(msg.session);
  } catch {
    /* ignore malformed frames */
  }
  return null;
}
