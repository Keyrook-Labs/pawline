/**
 * Toxin Guide: a typed client for the toxicology reference API and the pure parts of the what-if form.
 *
 * Every dose, tier and band comes back from `POST /api/toxicology/check`, which runs the engine a live call runs.
 * Nothing here computes a dose.
 */
import type { Assessment, Emesis, Tier } from "./types";

export type Species = "dog" | "cat";
export type Urgency = "RED" | "AMBER" | "GREEN";

export interface Citation {
  text: string;
  url: string | null;
}

export interface ReferenceBand {
  label: string;
  start: number;
  tier: Tier;
  urgency: Urgency;
  signs: string;
}

export interface SpeciesReference {
  doseIndependent: boolean;
  erFromMgKg: number | null;
  bands: ReferenceBand[];
  citations: Citation[];
}

export interface ReferenceToxin {
  key: string;
  name: string;
  compound: string;
  mechanism: string;
  warnings: string[];
  thresholdNote: string | null;
  defaultUnit: string;
  units: { unit: string; label: string; mgPerUnit: number | null }[];
  species: Record<Species, SpeciesReference>;
}

export interface Catalog {
  count: number;
  disclaimer: string;
  toxins: ReferenceToxin[];
}

export interface CheckResult {
  toxin: string;
  species: Species;
  doseMgKg: number | null;
  totalMg: number | null;
  formula: string;
  assumption: string;
  tier: Tier;
  urgency: Urgency;
  band: string;
  expectedSigns: string;
  emesis: Emesis;
  erProtocol: string[];
  mechanism: string;
  warnings: string[];
  thresholdNote: string | null;
  citations: Citation[];
  scope: string;
}

export interface CheckPayload {
  species: Species;
  toxin: string;
  weight_kg?: number;
  amount?: number;
  unit: string;
  minutes_since_ingestion?: number;
}

/** What the form holds: numbers stay text until a request is built. */
export interface GuideForm {
  toxin: string;
  species: Species;
  weight: string;
  amount: string;
  unit: string;
  minutes: string;
}

export const DEFAULT_FORM: GuideForm = {
  toxin: "dark_chocolate", species: "dog", weight: "10", amount: "1", unit: "bar", minutes: "",
};

/** Limits mirror `CheckRequest` on the server, which stays the authority. */
export const LIMITS = { minWeightKg: 0.05, maxWeightKg: 120, maxAmount: 1_000_000, maxMinutes: 525_600 } as const;

const text = (n: number | null | undefined) => (typeof n === "number" ? String(n) : "");

/** Pre-fill from the case on screen, so its dose can be checked against the reference in one click. */
export function formFromAssessment(a: Assessment): GuideForm {
  return {
    toxin: a.toxin,
    species: a.species,
    weight: text(a.weightKg),
    amount: text(a.amount),
    unit: a.unit ?? "",
    minutes: a.minutesSinceIngestion === null ? "" : String(Math.round(a.minutesSinceIngestion)),
  };
}

/** Another toxin has other units, so the amount starts again at one of its default unit. */
export function pickToxin(form: GuideForm, t: ReferenceToxin): GuideForm {
  return { ...form, toxin: t.key, unit: t.defaultUnit, amount: "1" };
}

export function unitFor(form: GuideForm, t: ReferenceToxin): string {
  return t.units.some((u) => u.unit === form.unit) ? form.unit : t.defaultUnit;
}

/**
 * A dose input: digits with a decimal point or comma. Parsed here because a number field follows the machine's locale,
 * and "1,000" could mean one or a thousand, so it is refused.
 */
export function readNumber(raw: string): number | undefined | "ambiguous" | "invalid" {
  const s = raw.trim();
  if (s === "") return undefined;
  if (/^-?[1-9]\d{0,2},\d{3}$/.test(s)) return "ambiguous";
  return /^-?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(s) ? Number(s.replace(",", ".")) : "invalid";
}

/** The request for this form, or what is still missing. Incomplete input never reaches the server. */
export function buildCheck(form: GuideForm, t: ReferenceToxin): { payload: CheckPayload } | { hint: string } {
  const weight = readNumber(form.weight);
  const amount = readNumber(form.amount);
  const minutes = readNumber(form.minutes);
  if ([weight, amount, minutes].includes("ambiguous"))
    return { hint: "Write numbers without thousands separators: 1000, not 1,000." };
  const inRange = (n: ReturnType<typeof readNumber>, min: number, max: number) =>
    n === undefined || (typeof n === "number" && n >= min && n <= max);
  if (!inRange(weight, LIMITS.minWeightKg, LIMITS.maxWeightKg))
    return { hint: `Weight must be between ${LIMITS.minWeightKg} and ${LIMITS.maxWeightKg} kg.` };
  if (!inRange(amount, 0, LIMITS.maxAmount)) return { hint: "Amount must be zero or more." };
  if (!inRange(minutes, 0, LIMITS.maxMinutes)) return { hint: "Minutes ago must be zero or more." };
  if (!t.species[form.species].doseIndependent) {
    if (weight === undefined) return { hint: "Enter the weight to work out mg/kg." };
    if (amount === undefined) return { hint: "Enter the amount eaten to work out mg/kg." };
  }
  const payload: CheckPayload = { species: form.species, toxin: t.key, unit: unitFor(form, t) };
  if (typeof weight === "number") payload.weight_kg = weight;
  if (typeof amount === "number") payload.amount = amount;
  if (typeof minutes === "number") payload.minutes_since_ingestion = minutes;
  return { payload };
}

/** One cell of the 12-toxin table: how urgent, and from what dose. */
export function speciesSummary(s: SpeciesReference): { urgency: Urgency; text: string } {
  const band = s.doseIndependent ? s.bands[0] : (s.bands.find((b) => b.start === s.erFromMgKg) ?? s.bands.at(-1)!);
  if (s.doseIndependent) return { urgency: band.urgency, text: "any exposure" };
  return { urgency: band.urgency, text: band.start === 0 ? "ER at any dose" : `ER ≥${band.start} mg/kg` };
}

export type CheckOutcome = { ok: true; result: CheckResult } | { ok: false; error: string };

export function errorText(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map((d) => String((d as { msg?: unknown }).msg ?? "Invalid input")).join(" · ");
  }
  return `The check failed (${status}).`;
}

export async function checkToxin(
  payload: CheckPayload,
  signal?: AbortSignal,
  fetchFn: typeof fetch = fetch,
): Promise<CheckOutcome> {
  try {
    const res = await fetchFn("/api/toxicology/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });
    const body: unknown = await res.json();
    return res.ok ? { ok: true, result: body as CheckResult } : { ok: false, error: errorText(res.status, body) };
  } catch {
    return { ok: false, error: "Could not reach the Pawline server." };
  }
}

export async function loadCatalog(signal?: AbortSignal, fetchFn: typeof fetch = fetch): Promise<Catalog> {
  const res = await fetchFn("/api/toxicology/catalog", { signal });
  if (!res.ok) throw new Error(`catalog ${res.status}`);
  return (await res.json()) as Catalog;
}
