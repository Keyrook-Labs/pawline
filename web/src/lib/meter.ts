import type { Band, Clinic, Tier } from "./types";

export const DEFAULT_BANDS: Band[] = [
  { label: "SAFE", start: 0, tier: "SAFE_MONITOR" },
  { label: "MILD GI", start: 20, tier: "VET_CALLBACK" },
  { label: "CARDIAC", start: 40, tier: "URGENT_ER" },
  { label: "SEIZURE / CRITICAL", start: 60, tier: "CRITICAL_ER" },
];

export interface ProjectedBand extends Band {
  end: number;
  x: number;
  width: number;
}

function niceCeil(v: number): number {
  if (v <= 0) return 1;
  const mag = 10 ** Math.floor(Math.log10(v));
  for (const step of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) {
    if (step * mag >= v) return step * mag;
  }
  return 10 * mag;
}

/** Scale end: 1.5× the highest threshold, stretched so an off-chart dose stays visible. */
export function scaleMaxFor(bands: Band[], ...doses: (number | null | undefined)[]): number {
  const top = Math.max(0, ...bands.map((b) => b.start));
  const base = top > 0 ? top * 1.5 : 1;
  const peak = Math.max(0, ...doses.filter((d): d is number => typeof d === "number" && Number.isFinite(d)));
  return peak * 1.08 > base ? niceCeil(peak * 1.08) : base;
}

export function valueToX(value: number, max: number, x0: number, x1: number): number {
  if (!(max > 0)) return x0;
  const t = Math.min(1, Math.max(0, value / max));
  return Math.round((x0 + t * (x1 - x0)) * 100) / 100;
}

export function projectBands(bands: Band[], max: number, x0: number, x1: number): ProjectedBand[] {
  const sorted = [...bands].sort((a, b) => a.start - b.start);
  return sorted.map((b, i) => {
    const end = i + 1 < sorted.length ? sorted[i + 1].start : max;
    const x = valueToX(b.start, max, x0, x1);
    const xe = valueToX(end, max, x0, x1);
    return { ...b, end, x, width: Math.max(0, Math.round((xe - x) * 100) / 100) };
  });
}

export function bandAt(bands: Band[], value: number): Band {
  const sorted = [...bands].sort((a, b) => a.start - b.start);
  let hit = sorted[0];
  for (const b of sorted) if (value >= b.start) hit = b;
  return hit;
}

export function ticksFor(bands: Band[], max: number): number[] {
  const set = new Set<number>([0, ...bands.map((b) => b.start), Math.round(max * 10) / 10]);
  return [...set].filter((t) => t <= max).sort((a, b) => a - b);
}

export const TIER_TONE: Record<Tier, "safe" | "caution" | "urgent" | "critical"> = {
  SAFE_MONITOR: "safe",
  VET_CALLBACK: "caution",
  URGENT_ER: "urgent",
  CRITICAL_ER: "critical",
};

export const TIER_LABEL: Record<Tier, string> = {
  SAFE_MONITOR: "Safe to monitor",
  VET_CALLBACK: "Vet callback",
  URGENT_ER: "Urgent ER",
  CRITICAL_ER: "Critical ER",
};

/** Status-pill wording, e.g. "Critical ER priority". */
export const TIER_PRIORITY: Record<Tier, string> = {
  SAFE_MONITOR: "Home monitoring",
  VET_CALLBACK: "Vet callback priority",
  URGENT_ER: "Urgent ER priority",
  CRITICAL_ER: "Critical ER priority",
};

/** Plain-English hero headline for a tier. */
export function tierHeadline(tier: Tier, name: string | null | undefined): string {
  const who = name?.trim() || "This pet";
  switch (tier) {
    case "SAFE_MONITOR":
      return `${who} can be watched at home`;
    case "VET_CALLBACK":
      return `${who} should see a vet today`;
    case "URGENT_ER":
      return `${who} should head to the ER`;
    default:
      return `${who} needs the ER now`;
  }
}

const KEEP_UPPER = new Set(["GI", "ER", "DVM", "AKI", "CNS", "GI)", "ER)"]);
const KEEP_AS: Record<string, string> = { METHB: "MetHb" };

/** "SEIZURE / CRITICAL" → "Seizure / critical"; keeps clinical acronyms such as GI and ER. */
export function sentenceCase(label: string): string {
  const words = label.trim().split(/(\s+)/);
  const out = words.map((w) => KEEP_AS[w.toUpperCase()] ?? (KEEP_UPPER.has(w.toUpperCase()) ? w.toUpperCase() : w.toLowerCase())).join("");
  return out.charAt(0).toUpperCase() + out.slice(1);
}

export const TONE_COLOR: Record<"safe" | "caution" | "urgent" | "critical", string> = {
  safe: "#2E9E6B",
  caution: "#E59A24",
  urgent: "#E05A3F",
  critical: "#C0312B",
};

/** Continuous spectrum: one colour stop per band, placed at the band's midpoint (percent of track). */
export function spectrumStops(bands: Band[], max: number): { color: string; at: number }[] {
  const projected = projectBands(bands, max, 0, 100);
  if (projected.length === 0) return [];
  const stops = projected.map((b) => ({ color: TONE_COLOR[TIER_TONE[b.tier]], at: Math.round((b.x + b.width / 2) * 10) / 10 }));
  return [{ color: stops[0].color, at: 0 }, ...stops, { color: stops[stops.length - 1].color, at: 100 }];
}

export function spectrumGradient(bands: Band[], max: number): string {
  const stops = spectrumStops(bands, max);
  return `linear-gradient(90deg, ${stops.map((s) => `${s.color} ${s.at}%`).join(", ")})`;
}

/** Clinic names are always rendered in full; wrapping is allowed, truncation is not. */
export function clinicLabel(c: Pick<Clinic, "name">): string {
  return c.name.trim();
}

export function clinicMeta(c: Clinic): string {
  return [
    c.distance_mi === null ? null : `${c.distance_mi.toFixed(1)} mi`,
    c.wait_min === null ? null : `${c.wait_min} min wait`,
    c.oxygen ? "O₂" : null,
    c.dialysis ? "Dialysis" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Map clinic coordinates (0..1) into the mini-map viewBox, keeping pins inside the frame. */
export function projectClinic(c: Pick<Clinic, "map_x" | "map_y">, w: number, h: number, pad = 10): { x: number; y: number } {
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  return {
    x: Math.round(pad + clamp(c.map_x ?? 0.5) * (w - pad * 2)),
    y: Math.round(pad + clamp(c.map_y ?? 0.5) * (h - pad * 2)),
  };
}
