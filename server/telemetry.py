"""Monotonic, relay-side timings for a single call."""

from dataclasses import dataclass, field
from typing import Callable, Literal

TurnKind = Literal["greeting", "speech", "dtmf", "transferTimeout"]


def elapsed_ms(start: float, end: float) -> float:
    return round(max(0.0, end - start) * 1000, 3)


@dataclass
class TurnTiming:
    kind: TurnKind
    started: float
    clock: Callable[[], float]
    first_token: float | None = None
    agent_entry_id: int | None = None
    tool_spans: list[dict] = field(default_factory=list)

    def record_tool(self, started: float, ended: float) -> None:
        self.tool_spans.append({"offsetMs": elapsed_ms(self.started, started), "durationMs": elapsed_ms(started, ended)})

    def finish(self) -> dict:
        return {
            "kind": self.kind,
            "agentEntryId": self.agent_entry_id,
            "firstTokenMs": self.first_token,
            "speechEndToFirstTokenMs": self.first_token if self.kind == "speech" else None,
            "toolExecMs": round(sum(span["durationMs"] for span in self.tool_spans), 3),
            "toolSpans": self.tool_spans,
            "totalTurnMs": elapsed_ms(self.started, self.clock()),
        }


def percentiles(samples: list[float]) -> dict:
    ordered = sorted(samples)

    def quantile(p: float) -> float | None:
        if not ordered:
            return None
        index = (len(ordered) - 1) * p
        low = int(index)
        high = min(low + 1, len(ordered) - 1)
        return round(ordered[low] + (ordered[high] - ordered[low]) * (index - low), 3)

    return {"count": len(ordered), "p50": quantile(0.50), "p95": quantile(0.95)}


@dataclass
class VoiceTelemetry:
    turns: list[dict] = field(default_factory=list)
    barge_ins: list[dict] = field(default_factory=list)
    error_recoveries: list[dict] = field(default_factory=list)
    silence_reprompts: list[dict] = field(default_factory=list)

    def snapshot(self) -> dict:
        turns, barges, recoveries = self.turns[:], self.barge_ins[:], self.error_recoveries[:]
        summary = {
            metric: percentiles([turn[metric] for turn in turns if turn[metric] is not None])
            for metric in ("speechEndToFirstTokenMs", "toolExecMs", "totalTurnMs")
        }
        summary["bargeInCutoverMs"] = percentiles([barge["bargeInCutoverMs"] for barge in barges])
        return {
            "scope": "relay",
            "turns": turns,
            "bargeIns": barges,
            "heardOnlyRollbackCount": sum(barge["rolledBackChars"] > 0 for barge in barges),
            "errorRecoveryCount": len(recoveries),
            "errorRecoveries": recoveries,
            "silenceRepromptCount": len(self.silence_reprompts),
            "silenceReprompts": self.silence_reprompts[:],
            "summary": summary,
        }
