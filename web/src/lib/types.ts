export type Tier = "SAFE_MONITOR" | "VET_CALLBACK" | "URGENT_ER" | "CRITICAL_ER";

export interface Band {
  label: string;
  start: number;
  tier: Tier;
}

export interface Emesis {
  homeInduction: boolean;
  instruction: string;
  vetMayConsider: boolean;
  contraindications: string[];
  windowMinutes: number;
  windowRemainingMin: number | null;
}

export interface Assessment {
  toxin: string;
  toxinName: string;
  compound: string;
  species: "dog" | "cat";
  /** `null` only for a dose-independent exposure reported without a weight. */
  weightKg: number | null;
  weightLb: number | null;
  amount: number | null;
  unit: string | null;
  mgPerUnit: number | null;
  /** `null` when the toxin is dose-independent (`anyExposure`): there is no meaningful mg/kg. */
  totalMg: number | null;
  doseMgKg: number | null;
  formula: string;
  amountText?: string;
  exposureParts?: string[];
  checklist?: Checklist;
  erProtocol?: string[];
  sources?: string[];
  anyExposure: boolean;
  band: string;
  expectedSigns: string;
  tier: Tier;
  symptoms: string[];
  nextThresholdMgKg: number | null;
  bands: Band[];
  scaleMax: number;
  minutesSinceIngestion: number | null;
  emesis: Emesis;
  doNot: string[];
  revision?: number;
  note?: string;
  organ?: string;
}

export interface Checklist {
  do: string[];
  dont: string[];
}

/** "demo": seeded, invented clinics (simulator only). "verified": configured. "none": no clinic may be named. */
export type DirectoryKind = "demo" | "verified" | "none";

export interface Clinic {
  id: string;
  name: string;
  address: string;
  phone: string;
  /** Unknown for a configured clinic unless the operator gave it: never invented. */
  distance_mi: number | null;
  wait_min: number | null;
  oxygen: boolean;
  dialysis: boolean;
  map_x: number | null;
  map_y: number | null;
  bay_prefix: string;
  recommended?: boolean;
  capable?: boolean;
}

export interface CaseData {
  caseId: string;
  revision: number;
  tier: Tier;
  band: string;
  doseMgKg: number | null;
  totalMg: number | null;
  anyExposure?: boolean;
  toxin: string;
  toxinName: string;
  compound: string;
  amount: string;
  species: string;
  petName: string | null;
  breed: string | null;
  owner: string | null;
  allergies: string | null;
  chronic: string | null;
  weightKg: number | null;
  weightLb: number | null;
  minutesSinceIngestion: number | null;
  minutesReported?: number | null;
  symptoms: string;
  erClinicId: string;
  erDirectory?: DirectoryKind;
  erClinicName: string;
  erClinicAddress: string;
  erClinicPhone?: string;
  /** Only the demo directory has (simulated) bays; empty otherwise. */
  erBayCode: string;
  erBayPriority: string;
  status: string;
  language: string;
  verified: boolean;
}

export interface DiffEntry {
  field: string;
  before: unknown;
  after: unknown;
}

export interface Revision {
  revision: number;
  data: CaseData;
  diff: DiffEntry[];
  reason: string;
  at: number;
}

export interface SmsCard {
  caseId: string | null;
  revision: number | null;
  to: string | null;
  status: "preview" | "sent" | "failed";
  sid: string | null;
  body: string;
  at: number;
}

export interface Handoff {
  reason: string;
  caseId: string | null;
  revision: number | null;
  vetLine: string;
  whisper: string;
  handoffData: Record<string, unknown>;
  connectAction: string;
  /** bridging → whispering → vet_accepted → completed, or vet_declined / no_answer / busy / failed / canceled. */
  status: string;
  at: number;
  events?: { status: string; at: number }[];
  acceptedAt?: number | null;
  acceptedRevision?: number | null;
  revisionMatched?: boolean | null;
}

/** A life-threatening sign transferred before any dose could be computed. */
export interface RedFlag {
  signs: string[];
  species: string | null;
  weightKg: number | null;
  toxin: string | null;
  toxinName: string | null;
  petName: string | null;
  at: number;
}

export interface TranscriptEntry {
  id: number;
  role: "caller" | "agent" | "system";
  text: string;
  lang: string;
  kind?: string;
  spoken?: string | null;
  rolledBack?: string | null;
  interruptedAtMs?: number | null;
  at: number;
}

export interface ToolEntry {
  id: number;
  name: string;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
  latencyMs: number;
  ok: boolean;
  at: number;
}

export interface Frame {
  dir: "in" | "out";
  at: number;
  data: Record<string, unknown>;
}

export interface PinState {
  buffer: string;
  failures: number;
  remaining: number;
  lockedFor: number;
  verified: boolean;
}

export interface Pet {
  name: string;
  species: "dog" | "cat";
  breed: string;
  sex: string;
  weightLb: number;
  weightKg: number;
  age: string;
  owner: string;
  allergies: string | null;
  chronic: string | null;
  clinic: string | null;
}

export interface VoiceTurn {
  kind: "greeting" | "speech" | "dtmf" | "transferTimeout";
  agentEntryId: number | null;
  firstTokenMs: number | null;
  speechEndToFirstTokenMs: number | null;
  toolExecMs: number;
  toolSpans: { offsetMs: number; durationMs: number }[];
  totalTurnMs: number;
}

export type VoiceMetric = "speechEndToFirstTokenMs" | "toolExecMs" | "totalTurnMs" | "bargeInCutoverMs";

export interface VoiceTelemetry {
  scope: "relay";
  turns: VoiceTurn[];
  bargeIns: { agentEntryId: number; bargeInCutoverMs: number; rolledBackChars: number }[];
  heardOnlyRollbackCount: number;
  errorRecoveryCount?: number;
  errorRecoveries?: { agentEntryId: number; code: number | null; reason: string; recoveryMs: number }[];
  silenceRepromptCount?: number;
  silenceReprompts?: {
    agentEntryId: number;
    lang: string;
    context: "pin" | "intake" | "emergency" | "care";
    trigger: "timer" | "drill";
  }[];
  summary: Record<VoiceMetric, { count: number; p50: number | null; p95: number | null }>;
}

export interface Snapshot {
  sessionId: string;
  mode: "sim" | "twilio";
  demo?: boolean;
  status: "active" | "handoff" | "ended";
  language: string;
  startedAt: number;
  now: number;
  caller: string | null;
  llm: string;
  pin: PinState;
  pet: Pet | null;
  slots?: { species: string | null; weightKg: number | null } | null;
  /** A feline lily case is open and the warm transfer follows the caller's next words. */
  transferPending?: boolean;
  assessment: Assessment | null;
  assessmentHistory: { doseMgKg: number | null; tier: Tier; revision: number | null }[];
  clinics: Clinic[];
  recommendedClinic: Clinic | null;
  case: CaseData | null;
  revisions: Revision[];
  sms: SmsCard[];
  handoff: Handoff | null;
  redFlag?: RedFlag | null;
  directory?: DirectoryKind;
  partialPrompt: string | null;
  transcript: TranscriptEntry[];
  tools: ToolEntry[];
  voiceTelemetry?: VoiceTelemetry | null;
  frames: Frame[];
}
