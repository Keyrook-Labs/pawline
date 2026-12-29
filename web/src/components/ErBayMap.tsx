/**
 * Which emergency clinics the caller may be told about.
 *
 * demo      the seeded Seattle 555 clinics, always labelled as a simulated demo directory
 * verified  clinics the operator configured: listed, never drawn on a map we have no coordinates for
 * none      a phone caller with no verified clinic: no clinic is named; nearest ER and Poison Control instead
 * listening watching for a phone call, before one has connected
 */
import { useState } from "react";
import { clinicLabel, projectClinic } from "../lib/meter";
import type { CaseData, Clinic, DirectoryKind } from "../lib/types";

export const DEMO_DIRECTORY_LABEL = "Demo ER Directory · Seattle 555 (Simulated Hold)";
export const APCC_PHONE = "888-426-4435";

export const MAP_W = 480;
export const MAP_H = 172;
export const MAP_PAD = 28;
const CALLER = { map_x: 0.46, map_y: 0.5 };

interface Props {
  clinics: Clinic[];
  caseData: CaseData | null;
  directory?: DirectoryKind | "listening";
}

const GENERIC = /^(?:\d[\w/]*|24h|animal|vet|veterinary|pet|er|urgent|emergency|specialists?|hospital|clinic|care)$/i;

/** Short pin label: the clinic's place name ("Lake Union", "Harborview", "Metro"). */
export function pinLabel(c: Pick<Clinic, "name">): string {
  const words = clinicLabel(c).split(/\s+/);
  const end = words.findIndex((w, i) => i > 0 && GENERIC.test(w));
  return words.slice(0, end < 0 ? words.length : end).join(" ") || words[0];
}

/** Gentle curved route between two map points (quadratic Bézier bowed to the left of travel). */
export function routePath(a: { x: number; y: number }, b: { x: number; y: number }, bow = 0.22): string {
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const cx = Math.round((mx - dy * bow) * 10) / 10;
  const cy = Math.round((my + dx * bow) * 10) / 10;
  return `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
}

const pct = (v: number, of: number) => `${Math.round((v / of) * 10000) / 100}%`;

const priority = (p: string) => p.replace(/^P/, "");

function Honest({ listening }: { listening: boolean }) {
  return (
    <div className="er-card er-honest">
      {listening ? (
        <>
          <p className="er-honest-lead">Waiting for a phone call</p>
          <p>
            Phone callers only hear clinics you configure. Demo clinics are never read to them: without a verified clinic,
            Pawline sends them to their nearest 24-hour ER.
          </p>
        </>
      ) : (
        <>
          <p className="er-honest-lead">Caller sent to their nearest 24-hour emergency animal hospital</p>
          <ul>
            <li>
              ASPCA Animal Poison Control <span className="num">{APCC_PHONE}</span> (fee may apply)
            </li>
            <li>No clinic or bay is named or reserved for this caller.</li>
            <li>The on-call vet transfer stays available.</li>
          </ul>
          <p className="er-honest-note">
            To name your clinic to callers, set <code>PAWLINE_CLINIC_DIRECTORY_JSON</code>.
          </p>
        </>
      )}
    </div>
  );
}

export function ErBayMap({ clinics, caseData, directory = "demo" }: Props) {
  const kind = caseData?.erDirectory ?? directory;
  const top3 = kind === "none" || kind === "listening" ? [] : clinics.slice(0, 3);
  const recId = caseData?.erClinicId ?? top3.find((c) => c.recommended)?.id ?? null;
  const [focus, setFocus] = useState<string | null>(null);
  const you = projectClinic(CALLER, MAP_W, MAP_H, MAP_PAD);
  const rec = top3.find((c) => c.id === recId) ?? null;
  const recPt = rec ? projectClinic(rec, MAP_W, MAP_H, MAP_PAD) : null;
  const demo = kind === "demo";

  const head = {
    demo: { title: "Demo ER Directory", sub: "Seattle 555 (Simulated Hold)", label: DEMO_DIRECTORY_LABEL },
    verified: { title: "Configured emergency clinics", sub: "No bay reserved · call ahead", label: "Configured clinic directory" },
    none: { title: "No verified clinic", sub: "Live caller · nothing reserved", label: "No verified clinic for this caller" },
    listening: { title: "Phone callers", sub: "Verified clinics only", label: "Clinic directory for phone callers" },
  }[kind];

  return (
    <section className="er" aria-label={head.label} data-directory={kind}>
      <div className="section-head">
        <h2>{head.title}</h2>
        <span className="section-sub">{head.sub}</span>
      </div>
      {kind === "none" || kind === "listening" ? (
        <Honest listening={kind === "listening"} />
      ) : (
        <div className="er-card">
          {demo && (
            <div className="map" style={{ aspectRatio: `${MAP_W} / ${MAP_H}` }}>
              <svg viewBox={`0 0 ${MAP_W} ${MAP_H}`} role="img" aria-label="Illustrative map of the demo caller and demo ER clinics" preserveAspectRatio="xMidYMid slice">
                <rect width={MAP_W} height={MAP_H} className="m-land" />
                {/* neighbourhood street grid */}
                <g className="m-street">
                  {Array.from({ length: 19 }, (_, i) => 58 + i * 23).map((x) => (
                    <line key={`v${x}`} x1={x} x2={x - 6} y1={0} y2={MAP_H} />
                  ))}
                  {Array.from({ length: 9 }, (_, i) => 12 + i * 22).map((y) => (
                    <line key={`h${y}`} x1={40} x2={MAP_W} y1={y} y2={y + 3} />
                  ))}
                </g>
                {/* parks */}
                <g className="m-park">
                  <path d="M404 16 C430 10 462 16 466 34 C470 52 448 62 424 60 C404 58 394 46 396 32 C397 24 399 18 404 16 Z" />
                  <rect x="246" y="130" width="44" height="34" rx="8" />
                  <path d="M62 140 C80 134 104 140 106 154 C108 168 88 174 70 172 C56 170 50 160 52 152 C53 145 56 142 62 140 Z" />
                </g>
                {/* arterials */}
                <g className="m-arterial-case">
                  <path d="M40 62 C140 58 300 66 480 56" />
                  <path d="M262 0 C258 60 266 130 258 190" />
                  <path d="M40 120 C160 116 330 126 480 112" />
                </g>
                <g className="m-arterial">
                  <path d="M40 62 C140 58 300 66 480 56" />
                  <path d="M262 0 C258 60 266 130 258 190" />
                  <path d="M40 120 C160 116 330 126 480 112" />
                </g>
                <path d="M356 0 C340 52 316 104 300 190" className="m-highway-case" />
                <path d="M356 0 C340 52 316 104 300 190" className="m-highway" />
                {/* Puget Sound, ship canal and Lake Union */}
                <g className="m-water">
                  <path d="M0 0 H50 C42 30 56 54 46 82 C36 112 52 140 42 168 C38 180 40 190 42 190 H0 Z" />
                  <path d="M44 40 C76 34 104 44 146 32" className="m-canal" />
                  <path d="M142 16 C162 4 198 8 206 26 C214 44 198 64 180 68 C164 72 152 60 148 48 C144 38 132 28 142 16 Z" />
                </g>
                <path d="M120 40 L124 30" className="m-bridge" />
                <text x="176" y="40" className="m-water-label">Lake Union</text>
                <text x="12" y="120" className="m-water-label" transform="rotate(-90 12 120)">Puget Sound</text>
                <text x="422" y="40" className="m-park-label">Volunteer Park</text>

                {recPt && (
                  <g>
                    <path d={routePath(you, recPt)} className="m-route-case" />
                    <path d={routePath(you, recPt)} className="m-route" data-testid="route" />
                  </g>
                )}
                <circle cx={you.x} cy={you.y} r={15} className="m-you-halo" />
                <circle cx={you.x} cy={you.y} r={6.5} className="m-you-ring" />
                <circle cx={you.x} cy={you.y} r={4.6} className="m-you" />
              </svg>

              <span className="you-label" style={{ left: pct(you.x, MAP_W), top: pct(you.y, MAP_H) }}>
                Demo caller
              </span>
              {top3.map((c, i) => {
                const pt = projectClinic(c, MAP_W, MAP_H, MAP_PAD);
                const on = c.id === recId;
                return (
                  <span
                    key={c.id}
                    className={`map-pin${on ? " on" : ""}${focus === c.id ? " focus" : ""}`}
                    style={{ left: pct(pt.x, MAP_W), top: pct(pt.y, MAP_H) }}
                    data-testid="pin"
                  >
                    <b>{i + 1}</b>
                    {pinLabel(c)}
                    {on && c.wait_min !== null && <em>{c.wait_min} min</em>}
                  </span>
                );
              })}
            </div>
          )}

          <ol className="clinics">
            {top3.length === 0 && <li className="muted clinic-empty">Loading clinics…</li>}
            {top3.map((c, i) => {
              const on = c.id === recId;
              const meta = [c.distance_mi !== null ? `${c.distance_mi.toFixed(1)} mi` : null, c.address, demo ? null : c.phone].filter(Boolean);
              return (
                <li key={c.id} data-testid="clinic">
                  <button
                    className={`clinic${on ? " clinic-on" : ""}`}
                    onMouseEnter={() => setFocus(c.id)}
                    onMouseLeave={() => setFocus(null)}
                    onFocus={() => setFocus(c.id)}
                    onBlur={() => setFocus(null)}
                    aria-label={`${c.name}${demo ? ", demo clinic" : ""}, ${meta.join(", ")}`}
                  >
                    <span className="clinic-n">{i + 1}</span>
                    <span className="clinic-text">
                      <span className="clinic-line">
                        <span className="clinic-name">{clinicLabel(c)}</span>
                        {c.wait_min !== null && <span className="clinic-wait num">{c.wait_min} min wait</span>}
                      </span>
                      <span className="clinic-line clinic-sub">
                        <span className="clinic-meta">{meta.join(" · ")}</span>
                        <span className="clinic-tags">
                          {c.oxygen && <span className="tag">O₂</span>}
                          {c.dialysis && <span className="tag">Dialysis</span>}
                          {on && caseData && (
                            <span className="tag tag-bay">
                              {demo && caseData.erBayCode
                                ? `Sim. bay ${caseData.erBayCode} · P${priority(caseData.erBayPriority)}`
                                : `Recommended · P${priority(caseData.erBayPriority)}`}
                            </span>
                          )}
                        </span>
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </section>
  );
}
