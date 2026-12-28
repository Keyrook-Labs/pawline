import type { CaseData, Pet } from "../lib/types";
import { PetPortrait } from "./PetPortrait";

interface Props {
  pet: Pet | null;
  caseData: CaseData | null;
}

function ageShort(age: string): string {
  return age.replace(/\s*months?/, " mo").replace(/\s*years?/, " yr");
}

export function PatientCard({ pet, caseData: c }: Props) {
  if (pet) {
    const flag = pet.allergies ? `Allergy: ${pet.allergies}` : pet.chronic ? pet.chronic : null;
    return (
      <section className="patient" aria-label="Patient profile">
        <PetPortrait species={pet.species} size={64} />
        <div className="patient-text">
          <h2 className="patient-name">
            {pet.name} <span className="patient-breed">· {pet.breed}</span>
          </h2>
          <p className="patient-owner">
            {pet.sex === "female" ? "Female" : pet.sex === "male" ? "Male" : pet.sex} · Owner {pet.owner}
          </p>
        </div>
        <p className="patient-meta">
          <span className="num">{pet.weightLb} lb</span> · {ageShort(pet.age)}
          {flag && (
            <>
              {" · "}
              <span className="patient-flag">{flag}</span>
            </>
          )}
        </p>
      </section>
    );
  }
  if (c) {
    return (
      <section className="patient" aria-label="Patient profile">
        <PetPortrait species={c.species === "cat" ? "cat" : "dog"} size={64} />
        <div className="patient-text">
          <h2 className="patient-name">Unverified {c.species}</h2>
          <p className="patient-owner">No clinic record on file</p>
        </div>
        <p className="patient-meta">
          {c.weightLb === null ? (
            "Weight not reported"
          ) : (
            <>
              <span className="num">{c.weightLb.toFixed(1)} lb</span> · weight reported by caller
            </>
          )}
        </p>
      </section>
    );
  }
  return (
    <section className="patient patient-idle" aria-label="Patient profile">
      <div className="portrait-pair" aria-hidden>
        <PetPortrait species="dog" size={52} title="Biscuit" />
        <PetPortrait species="cat" size={52} title="Mochi" />
      </div>
      <div className="patient-text">
        <h2 className="patient-name">No patient open</h2>
        <p className="patient-owner">Enter a clinic PIN</p>
        <p className="patient-meta">
          Biscuit <span className="num">2409</span> · Mochi <span className="num">6280</span>
        </p>
      </div>
    </section>
  );
}
