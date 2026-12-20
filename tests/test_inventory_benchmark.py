"""Offline checks of the inventory benchmark's seed, scoring and budgets."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class InventoryBenchmarkTests(unittest.TestCase):
    def test_seed_rejects_new_contract_and_protects_previous_run(self):
        script = Path(__file__).resolve().parents[1] / "scripts/benchmarks/inventory.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "study"
            cmd = [sys.executable, script, "prepare", "--root", root]
            subprocess.run(cmd, check=True, capture_output=True, timeout=20)
            normal = json.loads((root / "control/task.json").read_text())
            fault = json.loads((root / "interrupted/task.json").read_text())
            self.assertEqual(normal.pop("max_attempts"), 1)
            self.assertEqual(fault.pop("max_attempts"), 2)
            self.assertEqual(normal, fault)
            original = (root / "prompt").read_text()
            self.assertEqual(normal["instructions"], original)
            self.assertEqual(len(normal["checks"]), 5)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual((root / "prompt").read_text(), original)
            self.assertNotEqual(
                subprocess.run(
                    [sys.executable, script, "recover", "--root", root, "--live"],
                    capture_output=True,
                ).returncode,
                0,
            )
            self.assertFalse(list(root.rglob("*.started")))
            (root / "prompt").write_text("different prompt")
            result = subprocess.run(
                [sys.executable, script, "audit", "--root", root], capture_output=True
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Prompt changed", result.stderr)
