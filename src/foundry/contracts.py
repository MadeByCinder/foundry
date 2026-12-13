"""Provider-independent records; no execution or completion policy lives here."""

from dataclasses import dataclass
from enum import Enum


class CheckOutcome(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    requirement_version: str
    instructions: str
    required_check_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.task_id.strip() or not self.requirement_version.strip():
            raise ValueError("Task and requirement version must be explicit")
        if not self.instructions.strip():
            raise ValueError("Task instructions must not be empty")
        if not self.required_check_ids or any(not x.strip() for x in self.required_check_ids):
            raise ValueError("At least one explicit verification check is required")
        if len(set(self.required_check_ids)) != len(self.required_check_ids):
            raise ValueError("Required check IDs must be unique")


@dataclass(frozen=True)
class Evidence:
    task_id: str
    requirement_version: str
    source_snapshot: str
    check_id: str
    check_version: str
    outcome: CheckOutcome
    artifact_uri: str

    def __post_init__(self) -> None:
        values = (self.task_id, self.requirement_version, self.source_snapshot,
                  self.check_id, self.check_version, self.artifact_uri)
        if any(not value.strip() for value in values):
            raise ValueError("Evidence requires versioned identity and an artifact reference")
        if not isinstance(self.outcome, CheckOutcome):
            raise ValueError("Evidence outcome must be a CheckOutcome")


@dataclass(frozen=True)
class RunProposal:
    """A runtime report, never a grant of verified completion."""

    task_id: str
    source_snapshot: str
    summary: str


@dataclass(frozen=True)
class SessionEvent:
    """Public execution metadata only; payload is a serialized JSON object."""

    event_id: str
    session_id: str
    operation_id: str
    kind: str
    payload_json: str


@dataclass(frozen=True)
class StoredEvent:
    """An event plus its durable, session-local cursor and UTC receipt time."""

    sequence: int
    recorded_at: str
    event: SessionEvent
