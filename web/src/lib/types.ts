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
  weightKg: number;
  weightLb: number;
  amount: number;
  unit: string;
  mgPerUnit: number;
  totalMg: number;
  doseMgKg: number;
  formula: string;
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

export interface Clinic {
  id: string;
  name: string;
  address: string;
  phone: string;
  distance_mi: number;
  wait_min: number;
  oxygen: boolean;
  dialysis: boolean;
  map_x: number;
  map_y: number;
  bay_prefix: string;
  recommended?: boolean;
  capable?: boolean;
}

export interface CaseData {
  caseId: string;
  revision: number;
  tier: Tier;
  band: string;
  doseMgKg: number;
  totalMg: number;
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
  weightKg: number;
  weightLb: number;
  minutesSinceIngestion: number | null;
  symptoms: string;
  erClinicId: string;
  erClinicName: string;
  erClinicAddress: string;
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
  status: string;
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
  assessment: Assessment | null;
  assessmentHistory: { doseMgKg: number; tier: Tier; revision: number | null }[];
  clinics: Clinic[];
  recommendedClinic: Clinic | null;
  case: CaseData | null;
  revisions: Revision[];
  sms: SmsCard[];
  handoff: Handoff | null;
  transcript: TranscriptEntry[];
  tools: ToolEntry[];
  frames: Frame[];
}
