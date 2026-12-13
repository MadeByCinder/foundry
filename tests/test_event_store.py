import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from foundry.contracts import SessionEvent
from foundry.persistence import EventConflict, SQLiteSessionStore
from foundry.errors import ConcurrentWrite


def event(number=1, session="session-1"):
    return SessionEvent(f"{session}-event-{number}", session, f"operation-{number}",
                        "started", '{"value":1,"other":2}')


class EventStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "events.sqlite3"
        self.store = SQLiteSessionStore(self.path)

    def child(self, source):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        result = subprocess.run([sys.executable, "-c", source, str(self.path)],
                                env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 23, result.stderr)

    def test_order_cursors_and_session_isolation(self):
        self.assertEqual(self.store.read("missing"), [])
        for number in range(1, 5):
            self.assertEqual(self.store.append(event(number)), number)
        self.assertEqual(self.store.append(event(1, "other")), 1)
        rows = self.store.read("session-1", after_sequence=2)
        self.assertEqual([row.sequence for row in rows], [3, 4])
        self.assertEqual([row.event.event_id for row in rows],
                         [event(3).event_id, event(4).event_id])
        self.assertTrue(all(row.recorded_at.endswith("+00:00") for row in rows))

    def test_retry_by_event_or_operation_identity(self):
        original = event()
        self.store.append(original)
        retry = replace(original, event_id="new-transport-id", payload_json='{"other":2, "value":1}')
        self.assertEqual(self.store.append(original), 1)
        self.assertEqual(self.store.append(retry), 1)
        rows = self.store.read(original.session_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].event.event_id, original.event_id)

    def test_operation_can_record_distinct_phases(self):
        self.store.append(event())
        completed = replace(event(), event_id="completed-event", kind="completed")
        self.assertEqual(self.store.append(completed), 2)

    def test_conflicts_never_overwrite_saved_history(self):
        original = event()
        self.store.append(original)
        conflicts = [replace(original, payload_json='{"value":99}'),
                     replace(original, event_id="another", payload_json='{"value":99}'),
                     replace(original, session_id="another-session"),
                     replace(original, kind="completed")]
        for conflict in conflicts:
            with self.subTest(conflict=conflict), self.assertRaises(EventConflict):
                self.store.append(conflict)
        self.assertEqual(len(self.store.read(original.session_id)), 1)
        self.assertEqual(self.store.append(event(2)), 2)

    def test_two_existing_identities_cannot_be_combined(self):
        self.store.append(event(1))
        self.store.append(event(2))
        with self.assertRaises(EventConflict):
            self.store.append(replace(event(2), event_id=event(1).event_id))

    def test_invalid_payloads_and_identifiers_are_rejected(self):
        for payload in ('[]', 'null', '{', '{"x":NaN}', '{"x":1,"x":2}', '{"x":1e999}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.store.append(replace(event(), payload_json=payload))
        with self.assertRaises(ValueError):
            self.store.append(replace(event(), operation_id=" "))
        self.assertEqual(self.store.read("session-1"), [])
        for cursor in (-1, 1.2, True):
            with self.assertRaises(ValueError):
                self.store.read("session-1", cursor)

    def test_concurrent_unique_writes_are_serialized(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            sequences = list(workers.map(lambda n: self.store.append(event(n)), range(1, 33)))
        self.assertEqual(sorted(sequences), list(range(1, 33)))
        self.assertEqual([row.sequence for row in self.store.read("session-1")],
                         list(range(1, 33)))

    def test_concurrent_retries_create_one_record(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            sequences = list(workers.map(
                lambda n: self.store.append(replace(event(), event_id=f"retry-{n}")), range(32)))
        self.assertEqual(sequences, [1] * 32)
        self.assertEqual(len(self.store.read("session-1")), 1)

    def test_reopen_preserves_history(self):
        self.store.append(event())
        reopened = SQLiteSessionStore(self.path)
        self.assertEqual(reopened.read("session-1"), self.store.read("session-1"))
        self.assertEqual(reopened.append(event(2)), 2)

    def test_committed_write_survives_exit_before_acknowledgment(self):
        self.child('''
import os, sys
from foundry.contracts import SessionEvent
from foundry.persistence import SQLiteSessionStore
store = SQLiteSessionStore(sys.argv[1])
store.append(SessionEvent("child-event", "session-1", "operation-1", "started", '{"value":1,"other":2}'))
os._exit(23)
''')
        recovered = SQLiteSessionStore(self.path)
        self.assertEqual(recovered.append(event()), 1)
        self.assertEqual(len(recovered.read("session-1")), 1)

    def test_uncommitted_write_is_discarded_after_process_exit(self):
        self.store.append(event())
        self.child('''
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
          ("session-1", 2, "unfinished", "unfinished", "started", "{}", "now"))
os._exit(23)
''')
        recovered = SQLiteSessionStore(self.path)
        self.assertEqual(len(recovered.read("session-1")), 1)
        self.assertEqual(recovered.append(event(2)), 2)

    def test_database_rejects_history_mutation(self):
        self.store.append(event())
        connection = sqlite3.connect(self.path)
        self.addCleanup(connection.close)
        for sql in ("DELETE FROM events", "UPDATE events SET kind='changed'"):
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(sql)
            connection.rollback()

    def test_busy_writer_fails_without_partial_event_and_can_retry(self):
        store = SQLiteSessionStore(self.path, timeout=0.01)
        connection = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(connection.close)
        connection.execute("BEGIN IMMEDIATE")
        with self.assertRaises(sqlite3.OperationalError):
            store.append(event())
        connection.rollback()
        self.assertEqual(store.read("session-1"), [])
        self.assertEqual(store.append(event()), 1)

    def test_unknown_schema_and_foreign_database_are_preserved(self):
        for filename, statement in (("future.db", "PRAGMA user_version=99"),
                                    ("foreign.db", "CREATE TABLE important (value TEXT)")):
            path = Path(self.temp.name) / filename
            connection = sqlite3.connect(path)
            connection.execute(statement)
            connection.commit()
            connection.close()
            with self.assertRaises(ValueError):
                SQLiteSessionStore(path)

    def test_in_memory_store_is_rejected(self):
        with self.assertRaises(ValueError):
            SQLiteSessionStore(":memory:")

    def test_expected_sequence_guards_writes_but_allows_committed_retries(self):
        self.assertEqual(self.store.append(event(), expected_sequence=0), 1)
        with self.assertRaises(ConcurrentWrite):
            self.store.append(event(2), expected_sequence=0)
        self.assertEqual(self.store.append(event(2), expected_sequence=1), 2)
        self.assertEqual(self.store.append(event(), expected_sequence=0), 1)
        self.assertEqual(len(self.store.read('session-1')), 2)
