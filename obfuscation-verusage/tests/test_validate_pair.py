from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest


MODULE_PATH = Path(__file__).parents[1] / "scripts" / "validate_pair.py"
SPEC = importlib.util.spec_from_file_location("validate_pair", MODULE_PATH)
assert SPEC and SPEC.loader
validate_pair = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_pair)


class VerusSummaryTests(unittest.TestCase):
    def result(self, *, returncode: int = 0, stdout: str = "") -> dict[str, object]:
        return {
            "command": ["verus", "sample.rs"],
            "returncode": returncode,
            "stdout": stdout,
            "stderr": "",
        }

    def test_accepts_nonzero_successful_verification(self) -> None:
        summary = validate_pair.checked_verus(
            self.result(stdout="verification results:: 2 verified, 0 errors\n"),
            "sample",
        )
        self.assertEqual(summary, {"verified": 2, "errors": 0})

    def test_rejects_zero_checked_functions(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "nonzero proof set"):
            validate_pair.checked_verus(
                self.result(stdout="verification results:: 0 verified, 0 errors\n"),
                "sample",
            )

    def test_rejects_missing_summary(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "no verification summary"):
            validate_pair.checked_verus(self.result(stdout="ok\n"), "sample")

    def test_rejects_nonzero_return_code(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "return code"):
            validate_pair.checked_verus(
                self.result(
                    returncode=1,
                    stdout="verification results:: 1 verified, 0 errors\n",
                ),
                "sample",
            )

    def test_rejects_unrelated_rule_certificate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            unrelated = Path(directory) / "unrelated.rs"
            unrelated.write_text("fn main() {}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "canonical certificate"):
                validate_pair.require_rule_certificate(unrelated)


if __name__ == "__main__":
    unittest.main()
