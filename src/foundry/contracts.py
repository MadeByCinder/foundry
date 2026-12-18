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


@dataclass(frozen=True)
class CheckSpec:
    """Host-approved command definition. Version identifies its entire configuration."""

    check_id: str
    argv: tuple[str, ...]
    tool_version: str
    executable_sha256: str
    timeout_seconds: float = 30.0
    environment: tuple[tuple[str, str], ...] = ()
    trusted_files: tuple[tuple[str, str], ...] = ()
    skip_reason: str | None = None

    def __post_init__(self) -> None:
        import math
        import re
        if not self.check_id.strip() or not self.tool_version.strip():
            raise ValueError('Check and tool identities are required')
        if not isinstance(self.argv, tuple) or not self.argv or any(not isinstance(x, str) or '\0' in x for x in self.argv):
            raise ValueError('Command must be a nonempty immutable argv tuple')
        if not self.argv[0].startswith('/') or not re.fullmatch('[0-9a-f]{64}', self.executable_sha256):
            raise ValueError('Pin an absolute executable and SHA-256 digest')
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError('Timeout must be positive and finite')
        for pairs in (self.environment, self.trusted_files):
            if not isinstance(pairs, tuple) or any(not isinstance(p, tuple) or len(p) != 2 for p in pairs):
                raise ValueError('Configuration pairs must be immutable')
            if len({p[0] for p in pairs}) != len(pairs):
                raise ValueError('Duplicate configuration keys')
            if any(not isinstance(x, str) or '\0' in x for pair in pairs for x in pair):
                raise ValueError('Invalid configuration string')
        if any(not key or '=' in key for key, _ in self.environment):
            raise ValueError('Invalid environment key')
        if any(not path.startswith('/') or not re.fullmatch('[0-9a-f]{64}', digest)
               for path, digest in self.trusted_files):
            raise ValueError('Trusted inputs require absolute paths and SHA-256 digests')
        if self.skip_reason is not None and not self.skip_reason.strip():
            raise ValueError('Skip reason must be explicit')

    @property
    def version(self) -> str:
        from dataclasses import asdict
        import hashlib
        import json
        raw = json.dumps(asdict(self), sort_keys=True, separators=(',', ':'), allow_nan=False)
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class VerificationReport:
    run_id: str
    manifest_uri: str
    evidence: tuple[Evidence, ...]
    needs_reconciliation: bool = False
