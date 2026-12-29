/**
 * Vet ER SBAR handoff (Situation · Background · Assessment · Recommendation).
 *
 * Pure formatter over the deterministic case record. Every number comes from the toxicology
 * engine's own output (formula, mg/kg, band thresholds); nothing here re-derives a dose.
 */
import { formatDiffValue } from "./diff";
import { sentenceCase, TIER_LABEL } from "./meter";
import { DEMO_CLINIC_ADDRESSES, OWNER_WITHHELD, redact } from "./redact";
import { transferPhase } from "./transfer";
import { voiceLatencyFooter } from "./voiceTelemetry";
import type { Assessment, CaseData, Checklist, Clinic, Handoff, Pet, Revision, Tier, VoiceTelemetry } from "./types";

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
  voiceLatency?: string;
  /** The rest feeds the 1-page ER intake sheet. */
  acuity: Acuity;
  patient: PatientFields;
  toxin: ToxinBlock;
  /** ER protocol steps (feline lily: decontamination and IV fluid diuresis); empty for other toxins. */
  plan: string[];
  trail: TrailRow[];
  checklist: Checklist;
  arrival: Arrival;
  /** The rest feeds the Markdown export. */
  caseId: string;
  /** Owner on the clinic record. Never written into the brief: kept only so exports can mask stray mentions. */
  owner: string | null;
  /** Clinic addresses, which redaction keeps: they are the destination. */
  publicAddresses: string[];
  /** Estimated exposure time (epoch seconds): the caller's "minutes ago" counted back from the latest revision. */
  exposureAt: number | null;
}

export type AcuityCode = "RED" | "AMBER" | "GREEN";

export interface Acuity {
  code: AcuityCode;
  label: string;
  priority: string;
  reason: string;
}

export interface PatientFields {
  name: string;
  signalment: string;
  weight: string;
}

export interface ToxinBlock {
  heading: string;
  /** The one line a vet reads first: the dose arithmetic, or why no dose applies. */
  headline: string;
  lines: string[];
  citations: string[];
}

export interface TrailRow {
  revision: number;
  at: number;
  exposure: string;
  triage: string;
  bay: string;
  change: string;
}

export interface Arrival {
  eta: string;
  detail: string;
  destination: string;
  transfer: string;
}

export const ACUITY_CODE: Record<Tier, AcuityCode> = {
  CRITICAL_ER: "RED",
  URGENT_ER: "AMBER",
  VET_CALLBACK: "AMBER",
  SAFE_MONITOR: "GREEN",
};

export interface SbarInput {
  caseData: CaseData | null;
  assessment: Assessment | null;
  pet: Pet | null;
  revisions: Revision[];
  clinic: Clinic | null;
  handoff: Handoff | null;
  voiceTelemetry?: VoiceTelemetry | null;
}

/** Urban drive estimate used for the ETA line (clearly labelled as an estimate). */
export const URBAN_MPH = 25;
export const NO_EMESIS_FLAG = "Never induce emesis without DVM sign-off.";
export const SBAR_FOOTER = "Educational triage aid. Not a diagnosis; a licensed veterinarian makes the clinical decision.";
export const DEMO_DIRECTORY = "DEMO directory";

/**
 * Where each compound's thresholds stand against the Merck Veterinary Manual. The chocolate bands match it;
 * the engine triages the other drugs earlier on purpose, and the vet is told so.
 */
export const THRESHOLD_SOURCE: Record<string, string> = {
  theobromine: "Thresholds: Merck Veterinary Manual, chocolate toxicosis.",
  xylitol: "Thresholds: Merck Veterinary Manual, xylitol toxicosis (dogs: >100 mg/kg hypoglycemia, >500 mg/kg liver failure).",
  ibuprofen: "Conservative triage cut-offs; Merck Veterinary Manual figures for dogs are higher (GI 100–125, renal 175–300, CNS >400 mg/kg).",
  acetaminophen: "Conservative triage cut-offs; Merck Veterinary Manual: dogs show signs above 100 mg/kg, cats usually 40–50 (some at 10).",
};
const DEFAULT_SOURCE = "Source: published veterinary toxicology reference values.";

/** What happens next when there is no warm transfer. */
function followUp(tier: Tier, directory: string): string {
  if (tier === "VET_CALLBACK") return "Owner advised to call regular vet today or ASPCA Poison Control (888-426-4435)";
  if (tier === "SAFE_MONITOR") return "Monitor at home; vet callback if signs appear";
  if (directory === "none") return "Owner directed to the nearest 24-hour ER and ASPCA Poison Control";
  if (directory === "verified") return "Owner en route; call ahead, no bay is reserved";
  return "Owner en route; demo bay is simulated, nothing is reserved";
}

/** Where the pet is going, saying plainly when the clinic is a demo or nothing is reserved. */
export function destinationText(c: CaseData): string {
  const directory = c.erDirectory ?? "demo";
  if (directory === "none") return `Nearest 24-hour emergency vet (${c.erBayPriority}) · no clinic reserved`;
  const clinic = `${c.erClinicName}, ${c.erClinicAddress}`;
  if (directory === "verified") return `${clinic} (${c.erBayPriority}) · no bay reserved, call ahead`;
  return `${DEMO_DIRECTORY} · ${clinic} · simulated bay ${c.erBayCode} (${c.erBayPriority})`;
}

export function etaMinutes(distanceMi: number, mph = URBAN_MPH): number {
  if (!Number.isFinite(distanceMi) || distanceMi <= 0) return 1;
  return Math.max(1, Math.round((distanceMi / mph) * 60));
}

const mgkg = (n: number | null) => (n === null ? "no mg/kg" : `${n.toFixed(1)} mg/kg`);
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

export function isFelineLily(x: { toxin: string; species: string }): boolean {
  return x.toxin === "lilies" && x.species === "cat";
}

export function weightText(kg: number | null | undefined, lb: number | null | undefined): string {
  return typeof kg === "number" && typeof lb === "number" ? `${kg.toFixed(1)} kg (${lb.toFixed(1)} lb)` : "weight not reported";
}

export function citation(a: Assessment): string {
  if (a.sources?.length) return a.sources.join(" ");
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
  const dose =
    doseIndependent || first.doseMgKg === null || now.doseMgKg === null
      ? ""
      : `${mgkg(first.doseMgKg)} → ${mgkg(now.doseMgKg)} (${signed(now.doseMgKg - first.doseMgKg)}) · `;
  const unchanged = first.tier === now.tier && first.erBayPriority === now.erBayPriority;
  const triage = unchanged
    ? `still ${TIER_LABEL[now.tier]} (${now.erBayPriority})`
    : `${TIER_LABEL[first.tier]} → ${TIER_LABEL[now.tier]} · ${first.erBayPriority} → ${now.erBayPriority}`;
  const out = [`Rev 1 → Rev ${last.revision}: ${dose}${triage}`];
  // A corrected exposure explains itself; otherwise say why the case was amended.
  if (doseIndependent && first.toxinName === now.toxinName && first.amount !== now.amount) {
    out.push(`Exposure updated: ${first.amount} → ${now.amount}`);
  } else if (first.toxinName !== now.toxinName || first.amount !== now.amount) {
    out.push(`Exposure corrected: ${first.amount} of ${first.toxinName} → ${now.amount} of ${now.toxinName}`);
  } else if (last.reason) out.push(`Why: ${last.reason}`);
  return out;
}

export function safetyFlags(a: Assessment, c: CaseData, pet: Pet | null): string[] {
  const flags = [NO_EMESIS_FLAG, ...(a.emesis?.contraindications ?? [])];
  const allergies = c.allergies ?? pet?.allergies ?? null;
  if (allergies) flags.push(`Allergy on file: ${allergies}. Check before prescribing.`);
  if (!c.verified) {
    const weight = c.weightKg === null ? "no weight given; weigh" : "weight is owner-reported; re-weigh";
    flags.push(`Unverified caller: ${weight} on intake.`);
  }
  return [...new Set(flags)];
}

const contactClock = (mins: number | null | undefined) =>
  mins !== null && mins !== undefined && Number.isFinite(mins) ? `~${Math.round(mins)} min ago` : "time unknown";

/** Revision history, oldest first: what was known at each revision and how it was triaged. */
export function revisionTrail(revisions: Revision[]): TrailRow[] {
  return revisions.map((r, i) => {
    const d = r.data;
    const prev = i > 0 ? revisions[i - 1].data : null;
    const dose = d.doseMgKg === null || d.anyExposure ? "" : `${mgkg(d.doseMgKg)} · `;
    const added: string[] = [];
    if (prev && prev.toxinName !== d.toxinName) added.push("substance");
    else if (prev && prev.amount !== d.amount) added.push(d.toxin === "lilies" ? "exposure" : "amount");
    if (prev && prev.symptoms !== d.symptoms) added.push("new signs");
    if (prev && prev.minutesReported !== d.minutesReported) added.push("timing");
    if (prev && prev.petName !== d.petName) added.push("clinic record");
    return {
      revision: r.revision,
      at: r.at,
      exposure: `${d.amount} · ${formatDiffValue("toxinName", d.toxinName)}`,
      triage: `${dose}${TIER_LABEL[d.tier]} · ${d.erBayPriority}`,
      bay: d.erBayCode,
      change: prev ? `Updated: ${added.join(", ") || "details"}` : "First report",
    };
  });
}

function toxinBlock(a: Assessment, c: CaseData, mins: number | null | undefined): ToxinBlock {
  const signs = `Expect ${a.expectedSigns}`;
  if (isFelineLily(a)) {
    return {
      heading: "Feline lily contraindication",
      headline: "No safe dose. Any true lily (Lilium / Hemerocallis) contact is nephrotoxic to cats.",
      lines: [`Exposure: ${c.amount} · first contact ${contactClock(mins)}`, `No home emesis. ${signs}`],
      citations: a.sources?.length ? a.sources : [citation(a)],
    };
  }
  if (a.anyExposure || a.doseMgKg === null) {
    return {
      heading: "Dose-independent exposure",
      headline: a.formula,
      lines: [thresholdLine(a), `Band: ${sentenceCase(a.band)}. ${signs}`],
      citations: [citation(a)],
    };
  }
  return {
    heading: "Exact toxin math",
    headline: `${a.formula} = ${mgkg(a.doseMgKg)} ${a.compound}`,
    lines: [thresholdLine(a), `Band: ${sentenceCase(a.band)}. ${signs}`],
    citations: [citation(a)],
  };
}

function acuityReason(a: Assessment, c: CaseData): string {
  const signs = c.symptoms && c.symptoms !== "none reported" ? ` · ${c.symptoms}` : "";
  if (isFelineLily(a)) return `True-lily exposure in a cat: acute kidney injury risk${signs}`;
  if (a.anyExposure || a.doseMgKg === null) return `${sentenceCase(a.band)}${signs}`;
  return `${mgkg(a.doseMgKg)} ${a.compound}, ${sentenceCase(a.band).toLowerCase()} band${signs}`;
}

export function buildSbar({ caseData: c, assessment: a, pet, revisions, clinic, handoff, voiceTelemetry }: SbarInput): SbarBrief | null {
  if (!c || !a) return null;
  const name = c.petName ?? pet?.name ?? null;
  const breed = c.breed ?? pet?.breed ?? null;
  const identity = [name ?? `Unverified ${c.species}`, name ? c.species : null, breed].filter(Boolean).join(" · ");
  const mins = a.minutesSinceIngestion ?? c.minutesSinceIngestion;
  const when = contactClock(mins);
  const signs = c.symptoms && c.symptoms !== "none reported" ? c.symptoms : "none reported";
  const independent = a.anyExposure || a.doseMgKg === null;
  const dose = independent ? "any exposure (dose-independent)" : `${a.formula} = ${mgkg(a.doseMgKg)} ${a.compound}`;
  const exposure =
    a.toxin === "lilies"
      ? `True lily exposure: ${c.amount} · first contact ${when} · signs: ${signs}`
      : `${c.amount} of ${c.toxinName} ingested ${when} · signs: ${signs}`;
  const lilyLines = isFelineLily(a)
    ? [
        "Contraindication: no safe dose of any true lily in a cat; petals, leaves, pollen and vase water are all nephrotoxic",
        `Window: first contact ${when}; a delay of 18 h or more usually means irreversible kidney failure`,
      ]
    : [];
  const directory = c.erDirectory ?? "demo";
  const dist = directory === "none" ? null : (clinic?.distance_mi ?? null);
  const wait = directory === "none" ? null : (clinic?.wait_min ?? null);
  const destination = destinationText(c);
  const route = [destination];
  let drive: string | null = null;
  if (dist !== null) {
    drive = `${dist.toFixed(1)} mi at ${URBAN_MPH} mph est.`;
    route.push(`ETA ~${etaMinutes(dist)} min drive (${drive})${wait !== null ? ` · intake wait ~${wait} min` : ""}`);
  }
  let transfer: string;
  if (handoff) {
    // A configured line arrives masked ("•••• 0199"); otherwise the server says it is simulated.
    const dvm = handoff.vetLine.startsWith("•") ? `on-call DVM (${handoff.vetLine})` : handoff.vetLine;
    const phase = transferPhase(handoff.status);
    transfer =
      phase === "connected"
        ? `Warm transfer: ${dvm} pressed 1 and connected${handoff.status === "completed" ? "; spoke with the owner" : ""}`
        : phase === "accepted"
          ? `Warm transfer: ${dvm} pressed 1 and accepted (awaiting bridge confirmation)`
          : phase === "failed"
            ? `Warm transfer to ${dvm} not connected; owner directed to the nearest 24-hour ER`
            : `Warm transfer to ${dvm}; whisper briefing plays before the owner is bridged`;
  } else {
    transfer = followUp(c.tier, directory);
  }
  route.push(transfer);
  const goingIn = c.tier === "CRITICAL_ER" || c.tier === "URGENT_ER";
  const latest = revisions.at(-1);
  const reported = latest?.data.minutesSinceIngestion;
  const exposureAt = latest && latest.at > 1e9 && typeof reported === "number" ? latest.at - reported * 60 : null;
  const age = pet?.age ?? null;
  const sex = pet?.sex ? pet.sex.charAt(0).toUpperCase() + pet.sex.slice(1) : null;

  return {
    title: "Vet ER handoff",
    caseLine: `${c.caseId} Rev ${c.revision} · ${TIER_LABEL[c.tier]} (${c.erBayPriority})`,
    tier: c.tier,
    sections: [
      {
        key: "S",
        label: "Situation",
        lines: [`${identity} · ${weightText(c.weightKg, c.weightLb)}`, exposure],
      },
      {
        key: "B",
        label: "Background",
        lines: [
          `${c.owner ? OWNER_WITHHELD : "Owner not on file"} · ${c.verified ? "verified clinic record (PIN)" : "unverified caller"}` +
            `${age ? ` · ${age}` : ""}`,
          c.verified
            ? `Allergies: ${c.allergies ?? "none on file"} · chronic: ${c.chronic ?? "none on file"}`
            : "Allergies and chronic conditions: unknown (no clinic record)",
        ],
      },
      {
        key: "A",
        label: "Assessment",
        lines: [
          `Dose: ${dose}`,
          ...lilyLines,
          `Band: ${sentenceCase(a.band)} · expect ${a.expectedSigns}`,
          ...revisionDelta(revisions, independent),
        ],
        notes: [thresholdLine(a), citation(a)],
      },
      { key: "R", label: "Recommendation", lines: [...(a.erProtocol ?? []), ...route] },
    ],
    flags: safetyFlags(a, c, pet),
    footer: SBAR_FOOTER,
    voiceLatency: voiceLatencyFooter(voiceTelemetry?.summary),
    acuity: { code: ACUITY_CODE[c.tier], label: TIER_LABEL[c.tier], priority: c.erBayPriority, reason: acuityReason(a, c) },
    patient: {
      name: name ?? `Unverified ${c.species}`,
      signalment: [sentenceCase(c.species), breed, sex, age].filter(Boolean).join(" · "),
      weight: weightText(c.weightKg, c.weightLb),
    },
    toxin: toxinBlock(a, c, mins),
    plan: a.erProtocol ?? [],
    trail: revisionTrail(revisions),
    checklist: a.checklist ?? { do: [], dont: a.doNot },
    arrival: {
      eta: dist === null ? "ETA unknown" : goingIn ? `ETA ~${etaMinutes(dist)} min` : `~${etaMinutes(dist)} min away`,
      detail: [directory === "demo" && drive ? "Demo" : null, drive, wait !== null ? `intake wait ~${wait} min` : null]
        .filter(Boolean)
        .join(" · "),
      destination,
      transfer,
    },
    caseId: c.caseId,
    owner: c.owner,
    publicAddresses: [...DEMO_CLINIC_ADDRESSES, c.erClinicAddress].filter(Boolean),
    exposureAt,
  };
}

/** Plain-text brief for the clipboard (pastes cleanly into an EMR note or a text message). */
export function formatSbarText(b: SbarBrief): string {
  const safe = (l: string) => redact(l, b.owner, b.publicAddresses);
  const out = [`Pawline ${b.title} (SBAR) · ${b.caseLine}`, "", "Safety flags"];
  for (const f of b.flags) out.push(`  ! ${safe(f)}`);
  out.push("");
  for (const s of b.sections) {
    out.push(`${s.key} · ${s.label}`);
    for (const l of [...s.lines, ...(s.notes ?? [])]) out.push(`  ${safe(l)}`);
  }
  out.push("", b.footer);
  if (b.voiceLatency) out.push(b.voiceLatency);
  return out.join("\n");
}
