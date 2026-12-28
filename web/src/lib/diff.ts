import type { DiffEntry, Revision, Tier } from "./types";

const TIER_ORDER: Tier[] = ["SAFE_MONITOR", "VET_CALLBACK", "URGENT_ER", "CRITICAL_ER"];

export const FIELD_LABELS: Record<string, string> = {
  doseMgKg: "doseMgKg",
  tier: "tier",
  erBayPriority: "erBayPriority",
  erBayCode: "erBayCode",
  amount: "amount",
  totalMg: "totalMg",
  symptoms: "symptoms",
  erClinicName: "erClinic",
};

export type DiffDirection = "up" | "down" | "changed";

export interface DiffRow {
  field: string;
  label: string;
  before: string;
  after: string;
  direction: DiffDirection;
}

export function formatDiffValue(field: string, v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (field === "doseMgKg" && typeof v === "number") return `${v.toFixed(1)} mg/kg`;
  if (field === "totalMg" && typeof v === "number") return `${Math.round(v)} mg`;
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
