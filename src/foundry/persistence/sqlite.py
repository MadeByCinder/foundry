"""SQLite event log with serialized writes and explicit retry semantics."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ..contracts import SessionEvent, StoredEvent
from ..errors import ConcurrentWrite, EventConflict


def _identifier(value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Event identifiers and kind must be nonempty strings")


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _payload(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("Payload must be a JSON object encoded as a string")
    value = json.loads(raw, parse_constant=_reject_constant, object_pairs_hook=_object)
    if not isinstance(value, dict):
        raise ValueError("Payload must be a JSON object")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class SQLiteSessionStore:
    """One connection per operation, so instances may be shared across threads.

    Parent directory must exist. Use a local disk, not a shared network filesystem.
    A busy database raises sqlite3.OperationalError after timeout; callers may
    safely retry append with the same identities. This does not deduplicate
    external actions performed before or after an append.
    """

    def __init__(self, path: str | Path, timeout: float = 10.0):
        if str(path) == ":memory:":
            raise ValueError("A durable on-disk database is required")
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self.path = Path(path).resolve()
        self.timeout = timeout
        with closing(self._connect()) as connection:
            # Preserve unknown databases rather than initializing over them.
            connection.execute("BEGIN IMMEDIATE")
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise ValueError(f"Unsupported event-store schema version: {version}")
                if version == 0:
                    tables = connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                    if tables:
                        raise ValueError("Refusing to initialize an unrecognized database")
                    connection.execute("""
                        CREATE TABLE events (
                            session_id TEXT NOT NULL,
                            sequence INTEGER NOT NULL CHECK(sequence > 0),
                            event_id TEXT NOT NULL UNIQUE,
                            operation_id TEXT NOT NULL,
                            kind TEXT NOT NULL,
                            payload_json TEXT NOT NULL,
                            recorded_at TEXT NOT NULL,
                            PRIMARY KEY(session_id, sequence),
                            UNIQUE(session_id, operation_id, kind)
                        )
                    """)
                    for action in ("UPDATE", "DELETE"):
                        connection.execute(f"""
                            CREATE TRIGGER events_no_{action.lower()}
                            BEFORE {action} ON events
                            BEGIN SELECT RAISE(ABORT, 'Events are append-only'); END
                        """)
                    connection.execute("PRAGMA user_version=1")
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode.lower() != "wal":
                raise RuntimeError("Event store requires WAL journal mode")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    def append(self, event: SessionEvent, expected_sequence: int | None = None) -> int:
        if expected_sequence is not None and (
            type(expected_sequence) is not int or expected_sequence < 0
        ):
            raise ValueError("Expected sequence must be a nonnegative integer")
        for value in (event.event_id, event.session_id, event.operation_id, event.kind):
            _identifier(value)
        payload = _payload(event.payload_json)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                matches = connection.execute(
                    """SELECT * FROM events WHERE event_id=? OR
                       (session_id=? AND operation_id=? AND kind=?)""",
                    (event.event_id, event.session_id, event.operation_id, event.kind),
                ).fetchall()
                if matches:
                    row = matches[0]
                    same = (len(matches) == 1 and row["session_id"] == event.session_id
                            and row["operation_id"] == event.operation_id
                            and row["kind"] == event.kind and row["payload_json"] == payload)
                    if not same:
                        raise EventConflict("Event or operation identity conflicts with saved content")
                    sequence = row["sequence"]
                else:
                    sequence = connection.execute(
                        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM events WHERE session_id=?",
                        (event.session_id,),
                    ).fetchone()[0]
                    if expected_sequence is not None and sequence - 1 != expected_sequence:
                        raise ConcurrentWrite("Session changed; reload before issuing a new command")
                    connection.execute(
                        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (event.session_id, sequence, event.event_id, event.operation_id,
                         event.kind, payload, datetime.now(timezone.utc).isoformat()),
                    )
                connection.commit()
                return sequence
            except BaseException:
                connection.rollback()
                raise

    def read(self, session_id: str, after_sequence: int = 0) -> list[StoredEvent]:
        _identifier(session_id)
        if type(after_sequence) is not int or after_sequence < 0:
            raise ValueError("Cursor must be a nonnegative integer")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE session_id=? AND sequence>? ORDER BY sequence",
                (session_id, after_sequence),
            ).fetchall()
        return [StoredEvent(row["sequence"], row["recorded_at"], SessionEvent(
            row["event_id"], row["session_id"], row["operation_id"], row["kind"],
            row["payload_json"])) for row in rows]
