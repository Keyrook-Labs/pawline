import { clinicLabel, clinicMeta, projectClinic } from "../lib/meter";
import type { CaseData, Clinic } from "../lib/types";

export const MAP_W = 116;
export const MAP_H = 176;
const CALLER = { map_x: 0.46, map_y: 0.5 };

interface Props {
  clinics: Clinic[];
  caseData: CaseData | null;
}

export function ErBayMap({ clinics, caseData }: Props) {
  const top3 = clinics.slice(0, 3);
  const recId = caseData?.erClinicId ?? top3.find((c) => c.recommended)?.id ?? null;
  const you = projectClinic(CALLER, MAP_W, MAP_H);
  return (
    <section className="card er" aria-label="Nearest 24 hour veterinary ER">
      <header className="card-head">
        <h2>Nearest 24h Vet ER</h2>
        <span className="card-sub">find_nearest_er_clinics</span>
      </header>
      <div className="er-body">
        <svg className="er-map" viewBox={`0 0 ${MAP_W} ${MAP_H}`} role="img" aria-label="Map of nearby ER clinics">
          <rect x={0.5} y={0.5} width={MAP_W - 1} height={MAP_H - 1} className="map-frame" />
          {[22, 44, 66, 88].map((x) => (
            <line key={`v${x}`} x1={x} x2={x} y1={1} y2={MAP_H - 1} className="street" />
          ))}
          {[30, 60, 90, 120, 150].map((y) => (
            <line key={`h${y}`} x1={1} x2={MAP_W - 1} y1={y} y2={y} className="street" />
          ))}
          <path d={`M 0 ${MAP_H * 0.86} C 30 ${MAP_H * 0.78}, 54 ${MAP_H * 0.98}, ${MAP_W} ${MAP_H * 0.9}`} className="water" />
          <circle cx={you.x} cy={you.y} r={34} className="ring" />
          <circle cx={you.x} cy={you.y} r={64} className="ring" />
          {top3.map((c) => {
            const p = projectClinic(c, MAP_W, MAP_H);
            return <line key={`r-${c.id}`} x1={you.x} y1={you.y} x2={p.x} y2={p.y} className={c.id === recId ? "route route-on" : "route"} />;
          })}
          <rect x={you.x - 4} y={you.y - 4} width={8} height={8} className="you" />
          <text x={you.x + 7} y={you.y + 3} className="map-you">CALLER</text>
          {top3.map((c, i) => {
            const p = projectClinic(c, MAP_W, MAP_H);
            return (
              <g key={c.id}>
                <circle cx={p.x} cy={p.y} r={7} className={c.id === recId ? "pin pin-on" : "pin"} />
                <text x={p.x} y={p.y + 3} textAnchor="middle" className={c.id === recId ? "pin-n pin-n-on" : "pin-n"}>
                  {i + 1}
                </text>
              </g>
            );
          })}
        </svg>
        <ol className="clinics">
          {top3.length === 0 && <li className="muted">Loading clinics…</li>}
          {top3.map((c, i) => {
            const on = c.id === recId;
            return (
              <li key={c.id} className={on ? "clinic clinic-on" : "clinic"} data-testid="clinic">
                <span className={on ? "clinic-n clinic-n-on" : "clinic-n"}>{i + 1}</span>
                <div className="clinic-text">
                  <span className="clinic-name">{clinicLabel(c)}</span>
                  <span className="clinic-meta mono">{clinicMeta(c)}</span>
                  {on && caseData ? (
                    <span className="clinic-bay mono">
                      BAY {caseData.erBayCode} HELD · {caseData.erBayPriority}
                    </span>
                  ) : (
                    <span className="clinic-addr">{c.address}</span>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}
