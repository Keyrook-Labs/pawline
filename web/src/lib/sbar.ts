/**
 * Vet ER SBAR handoff (Situation · Background · Assessment · Recommendation).
 *
 * Pure formatter over the deterministic case record. Every number comes from the toxicology
 * engine's own output (formula, mg/kg, band thresholds); nothing here re-derives a dose.
 */
import { sentenceCase, TIER_LABEL } from "./meter";
import type { Assessment, CaseData, Clinic, Handoff, Pet, Revision, Tier } from "./types";

export type SbarKey = "S" | "B" | "A" | "R";

export interface SbarSection {
  key: SbarKey;
  label: string;
  lines: string[];
  /** Reference material (thresholds and their source): set smaller on screen and on paper. */
  notes?: string[];
}

export interface SbarBrief {
  title: string;
  caseLine: string;
  tier: Tier;
  sections: SbarSection[];
  flags: string[];
  footer: string;
}

export interface SbarInput {
  caseData: CaseData | null;
  assessment: Assessment | null;
  pet: Pet | null;
  revisions: Revision[];
  clinic: Clinic | null;
  handoff: Handoff | null;
}

/** Urban drive estimate used for the ETA line (clearly labelled as an estimate). */
export const URBAN_MPH = 25;
export const NO_EMESIS_FLAG = "Never induce emesis without DVM sign-off.";
export const SBAR_FOOTER = "Educational triage aid. Not a diagnosis; a licensed veterinarian makes the clinical decision.";

/**
 * Where each compound's thresholds stand against the Merck Veterinary Manual. The chocolate bands match it;
 * the engine triages the other drugs earlier on purpose, and the vet is told so.
 */
export const THRESHOLD_SOURCE: Record<string, string> = {
  theobromine: "Thresholds: Merck Veterinary Manual, chocolate toxicosis.",
  xylitol: "Conservative triage cut-offs; Merck Veterinary Manual cites >100 mg/kg (hypoglycemia) and >500 mg/kg (liver).",
  ibuprofen: "Conservative triage cut-offs; Merck Veterinary Manual figures for dogs are higher (GI 100–125, renal 175–300, CNS >400 mg/kg).",
  acetaminophen: "Conservative triage cut-offs; Merck Veterinary Manual: dogs show signs above 100 mg/kg, cats usually 40–50 (some at 10).",
};
const DEFAULT_SOURCE = "Source: published veterinary toxicology reference values.";

/** What happens next when there is no warm transfer. */
const FOLLOW_UP: Record<Tier, string> = {
  CRITICAL_ER: "Owner en route; bay held for intake",
  URGENT_ER: "Owner en route; bay held for intake",
  VET_CALLBACK: "On-call vet to call the owner back within 30 minutes",
  SAFE_MONITOR: "Monitor at home; vet callback if signs appear",
};

export function etaMinutes(distanceMi: number, mph = URBAN_MPH): number {
  if (!Number.isFinite(distanceMi) || distanceMi <= 0) return 1;
  return Math.max(1, Math.round((distanceMi / mph) * 60));
}

const mgkg = (n: number) => `${n.toFixed(1)} mg/kg`;
const signed = (n: number) => `${n >= 0 ? "+" : "−"}${Math.abs(n).toFixed(1)}`;

/** "Theobromine thresholds (dog): mild GI ≥20 · cardiac ≥40 · seizure / critical ≥60 mg/kg". */
export function thresholdLine(a: Assessment): string {
  const lead = (label: string) => {
    const t = sentenceCase(label);
    return /^[A-Z]{2,}\b/.test(t) ? t : t.charAt(0).toLowerCase() + t.slice(1);
  };
  const steps = a.bands.filter((b) => b.start > 0).map((b) => `${lead(b.label)} ≥${b.start}`);
  // A cat on acetaminophen is already urgent below the first threshold: say so.
  const base = a.bands.find((b) => b.start === 0);
  if (base && (base.tier === "URGENT_ER" || base.tier === "CRITICAL_ER")) steps.unshift(`any dose ${lead(TIER_LABEL[base.tier])}`);
  const compound = a.compound.charAt(0).toUpperCase() + a.compound.slice(1);
  if (a.anyExposure || steps.length === 0) return `${compound} (${a.species}): dose-independent, any exposure counts`;
  return `${compound} thresholds (${a.species}): ${steps.join(" · ")} mg/kg`;
}

export function citation(a: Assessment): string {
  let src = THRESHOLD_SOURCE[a.compound] ?? DEFAULT_SOURCE;
  if (a.compound === "xylitol" && a.species === "cat") src += " Merck reports this toxicosis in dogs only.";
  return a.note ? `${a.note} ${src}` : src;
}

/** Rev 1 → Rev N delta lines, or a single "no amendments" line. Dose-independent toxins get no mg/kg delta. */
export function revisionDelta(revisions: Revision[], doseIndependent = false): string[] {
  if (revisions.length < 2) return ["Rev 1 on file · no amendments"];
  const first = revisions[0].data;
  const last = revisions[revisions.length - 1];
  const now = last.data;
  const dose = doseIndependent ? "" : `${mgkg(first.doseMgKg)} → ${mgkg(now.doseMgKg)} (${signed(now.doseMgKg - first.doseMgKg)}) · `;
  const out = [
    `Rev 1 → Rev ${last.revision}: ${dose}${TIER_LABEL[first.tier]} → ${TIER_LABEL[now.tier]} · ${first.erBayPriority} → ${now.erBayPriority}`,
  ];
  // A corrected exposure explains itself; otherwise say why the case was amended.
  if (first.toxinName !== now.toxinName || first.amount !== now.amount) {
    out.push(`Exposure corrected: ${first.amount} of ${first.toxinName} → ${now.amount} of ${now.toxinName}`);
  } else if (last.reason) out.push(`Why: ${last.reason}`);
  return out;
}

export function safetyFlags(a: Assessment, c: CaseData, pet: Pet | null): string[] {
  const flags = [NO_EMESIS_FLAG, ...(a.emesis?.contraindications ?? [])];
  const allergies = c.allergies ?? pet?.allergies ?? null;
  if (allergies) flags.push(`Allergy on file: ${allergies}. Check before prescribing.`);
  if (!c.verified) flags.push("Unverified caller: weight is owner-reported; re-weigh on intake.");
  return [...new Set(flags)];
}

export function buildSbar({ caseData: c, assessment: a, pet, revisions, clinic, handoff }: SbarInput): SbarBrief | null {
  if (!c || !a) return null;
  const name = c.petName ?? pet?.name ?? null;
  const breed = c.breed ?? pet?.breed ?? null;
  const identity = [name ?? `Unverified ${c.species}`, name ? c.species : null, breed].filter(Boolean).join(" · ");
  const mins = a.minutesSinceIngestion ?? c.minutesSinceIngestion;
  const when = mins !== null && mins !== undefined && Number.isFinite(mins) ? `~${Math.round(mins)} min ago` : "time unknown";
  const signs = c.symptoms && c.symptoms !== "none reported" ? c.symptoms : "none reported";
  const dose = a.anyExposure ? "any exposure (dose-independent)" : `${a.formula} = ${mgkg(a.doseMgKg)} ${a.compound}`;
  const dist = clinic?.distance_mi ?? null;
  const route = [`${c.erClinicName}, ${c.erClinicAddress} · bay ${c.erBayCode} (${c.erBayPriority})`];
  if (dist !== null) {
    route.push(`ETA ~${etaMinutes(dist)} min drive (${dist.toFixed(1)} mi at ${URBAN_MPH} mph est.)${clinic ? ` · intake wait ~${clinic.wait_min} min` : ""}`);
  }
  if (handoff) {
    // A configured line arrives masked ("•••• 0199"); otherwise the server says it is simulated.
    const dvm = handoff.vetLine.startsWith("•") ? `on-call DVM (${handoff.vetLine})` : handoff.vetLine;
    route.push(`Warm transfer to ${dvm}; whisper briefing plays before the owner is bridged`);
  } else {
    route.push(FOLLOW_UP[c.tier]);
  }

  return {
    title: "Vet ER handoff",
    caseLine: `${c.caseId} Rev ${c.revision} · ${TIER_LABEL[c.tier]} (${c.erBayPriority})`,
    tier: c.tier,
    sections: [
      {
        key: "S",
        label: "Situation",
        lines: [
          `${identity} · ${c.weightKg.toFixed(1)} kg (${c.weightLb.toFixed(1)} lb)`,
          `${c.amount} of ${c.toxinName} ingested ${when} · signs: ${signs}`,
        ],
      },
      {
        key: "B",
        label: "Background",
        lines: [
          `${c.owner ? `Owner ${c.owner}` : "Owner not on file"} · ${c.verified ? "verified clinic record (PIN)" : "unverified caller"}` +
            `${pet?.age ? ` · ${pet.age}` : ""}`,
          c.verified
            ? `Allergies: ${c.allergies ?? "none on file"} · chronic: ${c.chronic ?? "none on file"}`
            : "Allergies and chronic conditions: unknown (no clinic record)",
        ],
      },
      {
        key: "A",
        label: "Assessment",
        lines: [`Dose: ${dose}`, `Band: ${sentenceCase(a.band)} · expect ${a.expectedSigns}`, ...revisionDelta(revisions, a.anyExposure)],
        notes: [thresholdLine(a), citation(a)],
      },
      { key: "R", label: "Recommendation", lines: route },
    ],
    flags: safetyFlags(a, c, pet),
    footer: SBAR_FOOTER,
  };
}

/** Plain-text brief for the clipboard (pastes cleanly into an EMR note or a text message). */
export function formatSbarText(b: SbarBrief): string {
  const out = [`Pawline ${b.title} (SBAR) · ${b.caseLine}`, "", "Safety flags"];
  for (const f of b.flags) out.push(`  ! ${f}`);
  out.push("");
  for (const s of b.sections) {
    out.push(`${s.key} · ${s.label}`);
    for (const l of [...s.lines, ...(s.notes ?? [])]) out.push(`  ${l}`);
  }
  out.push("", b.footer);
  return out.join("\n");
}
