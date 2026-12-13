import unittest

from foundry.contracts import CheckOutcome, Evidence, TaskSpec


class ContractTests(unittest.TestCase):
    def test_task_cannot_omit_verification_requirements(self):
        with self.assertRaises(ValueError):
            TaskSpec("task-1", "requirements-v1", "Fix duplicate saves", ())

    def test_task_cannot_repeat_check_ids(self):
        with self.assertRaises(ValueError):
            TaskSpec("task-1", "v1", "Fix duplicate saves", ("acceptance", "acceptance"))

    def test_evidence_requires_source_identity(self):
        with self.assertRaises(ValueError):
            Evidence("task-1", "v1", "", "acceptance", "v1", CheckOutcome.PASSED, "artifact:1")

    def test_failed_and_skipped_results_remain_distinct(self):
        results = [Evidence("task-1", "v1", "snapshot-1", "acceptance", "v1", outcome,
                            "artifact:1") for outcome in CheckOutcome]
        self.assertEqual({r.outcome for r in results}, set(CheckOutcome))

    def test_untyped_success_string_is_rejected(self):
        with self.assertRaises(ValueError):
            Evidence("task-1", "v1", "snapshot-1", "acceptance", "v1", "passed", "artifact:1")


if __name__ == "__main__":
    unittest.main()
