import type { DiffEntry, Revision, Tier } from "./types";

const TIER_TEXT: Record<Tier, string> = {
  SAFE_MONITOR: "Safe to monitor",
  VET_CALLBACK: "Vet callback",
  URGENT_ER: "Urgent ER",
  CRITICAL_ER: "Critical ER",
};

const TIER_ORDER: Tier[] = ["SAFE_MONITOR", "VET_CALLBACK", "URGENT_ER", "CRITICAL_ER"];

export const FIELD_LABELS: Record<string, string> = {
  doseMgKg: "Dose",
  tier: "Triage level",
  erBayPriority: "Priority",
  erBayCode: "ER bay",
  toxinName: "Substance",
  amount: "Amount eaten",
  totalMg: "Total toxin",
  symptoms: "Signs",
  erClinicName: "ER clinic",
  minutesReported: "Time since eaten",
  petName: "Patient record",
  weightKg: "Weight",
};

/** Display order for "What changed": the clinically loudest fields first. */
export const FIELD_PRIORITY = [
  "doseMgKg", "toxinName", "erBayPriority", "symptoms", "tier", "amount", "minutesReported", "petName", "weightKg", "erBayCode",
  "totalMg", "erClinicName",
];

export function rankDiffRows(rows: DiffRow[]): DiffRow[] {
  const rank = (f: string) => {
    const i = FIELD_PRIORITY.indexOf(f);
    return i < 0 ? FIELD_PRIORITY.length : i;
  };
  return [...rows].sort((a, b) => rank(a.field) - rank(b.field));
}

export type DiffDirection = "up" | "down" | "changed";

export interface DiffRow {
  field: string;
  label: string;
  before: string;
  after: string;
  direction: DiffDirection;
}

/** Short substance names so a corrected exposure fits on one line of the case card. */
const SHORT_TOXIN: Record<string, string> = {
  "70% dark chocolate": "70% dark",
  "unsweetened baking chocolate": "baking chocolate",
  "true lily (Lilium/Hemerocallis)": "true lily",
};

export function formatDiffValue(field: string, v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (field === "toxinName") return SHORT_TOXIN[String(v)] ?? String(v);
  if (field === "doseMgKg" && typeof v === "number") return `${v.toFixed(1)} mg/kg`;
  if (field === "totalMg" && typeof v === "number") return `${Math.round(v)} mg`;
  if (field === "minutesReported" && typeof v === "number") return `~${Math.round(v)} min ago`;
  if (field === "weightKg" && typeof v === "number") return `${v} kg`;
  if (field === "tier" && typeof v === "string" && v in TIER_TEXT) return TIER_TEXT[v as Tier];
  if (field === "symptoms" && (v === "none reported" || v === "none")) return "None";
  return String(v);
}

function direction(field: string, before: unknown, after: unknown): DiffDirection {
  if (typeof before === "number" && typeof after === "number") return after > before ? "up" : "down";
  if (field === "tier") {
    const a = TIER_ORDER.indexOf(before as Tier);
    const b = TIER_ORDER.indexOf(after as Tier);
    if (a >= 0 && b >= 0) return b > a ? "up" : "down";
  }
  if (field === "erBayPriority" && typeof before === "string" && typeof after === "string") {
    // P1 is the most urgent: a smaller number is an escalation.
    return Number(after.slice(1)) < Number(before.slice(1)) ? "up" : "down";
  }
  return "changed";
}

export function parseRevisionDiff(diff: DiffEntry[] | undefined | null): DiffRow[] {
  if (!Array.isArray(diff)) return [];
  return diff
    .filter((d) => d && typeof d.field === "string")
    .map((d) => ({
      field: d.field,
      label: FIELD_LABELS[d.field] ?? d.field,
      before: formatDiffValue(d.field, d.before),
      after: formatDiffValue(d.field, d.after),
      direction: direction(d.field, d.before, d.after),
    }));
}

export function latestDiff(revisions: Revision[]): { from: number; to: number; rows: DiffRow[]; reason: string } | null {
  const last = revisions.at(-1);
  if (!last || last.revision < 2) return null;
  return { from: last.revision - 1, to: last.revision, rows: parseRevisionDiff(last.diff), reason: last.reason };
}
