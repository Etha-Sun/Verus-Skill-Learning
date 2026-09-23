"""Boundary and tamper regressions against the actual Rust executable."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_boolean as validator

BIN = Path(os.environ.get("OBFUSCATOR_BIN", ROOT / "target/debug/verusage-obfuscator"))


@unittest.skipUnless(BIN.is_file(), "build the Rust binary before CLI regressions")
class BooleanCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = dict(os.environ, VERUS_SKILL_RUN_ROOT=str(self.root))
        self.source = self.root / "source.rs"
        self.source.write_text((ROOT / "fixtures/shared_predicate.rs").read_text())

    def command(self, *args, succeeds=True):
        result = subprocess.run([str(BIN), *map(str, args)], env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
        return result

    def packet(self):
        return json.loads(self.command("bool-inventory", self.source).stdout)["sites"][0]

    def bundle(self, formula=None):
        packet = self.packet()
        if formula is None:
            proposal = json.loads(self.command("bool-propose", self.source, packet["site"], 1).stdout)
        else:
            proposal = dict(packet, formula=formula)
        path = self.root / "proposal.json"
        path.write_text(json.dumps(proposal))
        self.command("bool-bundle", self.source, path, self.root / "bundle")
        return self.root / "bundle"

    def test_model_formula_outside_generator_family_is_accepted(self):
        # Double negation of a distributed conjunction: no raw model code.
        a = lambda i: ["atom", i]
        formula = ["not", ["not", ["or", ["and", ["and", a(0), a(1)], a(2)],
                                   ["and", ["and", a(0), ["not", a(1)]], a(3)]]]]
        bundle = self.bundle(formula)
        self.command("bool-check", self.source, bundle)

    def test_rejects_each_substituted_artifact_and_stale_source(self):
        bundle = self.bundle()
        for name in ("transformed.rs", "typed_source.rs", "certificate.rs", "manifest.json"):
            path = bundle / name
            original = path.read_bytes()
            path.write_bytes(original + b"\n")
            self.command("bool-check", self.source, bundle, succeeds=False)
            path.write_bytes(original)
        self.source.write_text(self.source.read_text() + "\n")
        self.command("bool-check", self.source, bundle, succeeds=False)

    def test_wrong_formula_rejected_before_any_bundle_exists(self):
        packet = dict(self.packet(), formula=True)
        proposal = self.root / "wrong.json"
        proposal.write_text(json.dumps(packet))
        result = self.command("bool-bundle", self.source, proposal, self.root / "bad", succeeds=False)
        self.assertIn("not equivalent", result.stderr)
        self.assertFalse((self.root / "bad").exists())

    def test_conditional_compilation_and_external_modules_rejected(self):
        for prefix in ("#[cfg(any())] ", "mod missing; "):
            self.source.write_text(prefix + "verus! { spec fn f(p:bool,q:bool)->bool {p && q} }")
            self.command("bool-inventory", self.source, succeeds=False)

    def test_bound_patterns_and_trusted_definitions_excluded(self):
        for body in ("(p matches Some(x)) && x", "(choose |x: bool| x) && q"):
            self.source.write_text("verus! { spec fn f(p:Option<bool>,q:bool,x:bool)->bool {" + body + "} }")
            result = json.loads(self.command("bool-inventory", self.source).stdout)
            self.assertFalse(result["sites"])
        for attribute in ("#[verifier::external_body]", "#[verifier::external]"):
            self.source.write_text("verus! {" + attribute + "spec fn f(p:bool,q:bool)->bool {p && q} }")
            self.assertFalse(json.loads(self.command("bool-inventory", self.source).stdout)["sites"])

    def test_formula_resource_limits_and_code_injection(self):
        deep = ["atom", 0]
        for _ in range(40):
            deep = ["not", deep]
        for formula in (["assume", True], ["atom", 100], deep):
            path = self.root / "proposal.json"
            path.write_text(json.dumps(dict(self.packet(), formula=formula)))
            self.command("bool-bundle", self.source, path, self.root / "bad", succeeds=False)


class ValidationFailureTests(unittest.TestCase):
    def test_failed_certificate_never_admits_and_records_phase(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("source.rs", "typed_source.rs", "certificate.rs", "transformed.rs"):
                (root / name).write_text("test")
            calls = []
            def fake(command, output, label, timeout, env):
                calls.append(label)
                return {"returncode": 1 if label == "equivalence_certificate" else 0,
                        "stdout": "PASS: ok\nverification results:: 1 verified, 0 errors",
                        "stderr": "", "wall_seconds": 0.1}
            with patch.object(validator, "identities", return_value={}), patch.object(validator, "run_logged", side_effect=fake):
                result = validator.validate(root / "source.rs", root, root / "bin", root / "verus", root, 1)
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["phase"], "equivalence_certificate")
            self.assertNotIn("transformed_endpoint", calls)
            self.assertEqual(json.loads((root / "validation.json").read_text())["status"], "rejected")

    def test_output_is_exclusive_and_within_run_root(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, VERUS_SKILL_RUN_ROOT=temp):
            path = Path(temp) / "validation"
            validator.fresh_output(path)
            with self.assertRaises(FileExistsError):
                validator.fresh_output(path)
            with self.assertRaises(ValueError):
                validator.fresh_output(Path(temp).parent / "outside-output")


if __name__ == "__main__":
    unittest.main()
