/** Where the vet transfer stands, visible from every tab, with the one-click "Vet presses 1" on simulator calls. */
import { transferLabel, transferPhase, vetControls, type VetAction } from "../lib/transfer";
import type { Handoff } from "../lib/types";

interface Props {
  handoff: Handoff | null;
  mode: string | undefined;
  onVet: (action: VetAction) => void;
  busy?: boolean;
}

export function TransferBar({ handoff, mode, onVet, busy = false }: Props) {
  if (!handoff) return null;
  const phase = transferPhase(handoff.status);
  const primary = vetControls(mode, handoff)[0];
  return (
    <div className={`transfer-bar transfer-${phase}`} data-status={handoff.status}>
      <span className="transfer-dot" aria-hidden />
      <span className="transfer-label" role="status">
        {transferLabel(handoff)}
      </span>
      {primary && (
        <button type="button" className="btn btn-mini transfer-act" disabled={busy} onClick={() => onVet(primary.action)} title="Simulator only: plays the on-call vet">
          {primary.label}
        </button>
      )}
    </div>
  );
}
