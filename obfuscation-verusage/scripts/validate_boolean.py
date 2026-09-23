#!/usr/bin/env python3
"""Replay a source-bound Boolean rewrite, then verify four independent artifacts."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from validate_pair import checked_verus, require_executable, require_output_root, sha256, write_log


ARTIFACTS = ("proposal.json", "manifest.json", "transformed.rs", "typed_source.rs", "certificate.rs")


def identities(source: Path, bundle: Path, obfuscator: Path, verus: Path) -> dict[str, str]:
    """Include the verifier's shipped libraries and solver, not only its launcher."""
    paths = {"source": source, "obfuscator": obfuscator, "validator": Path(__file__),
             "validation_helpers": Path(__file__).with_name("validate_pair.py")}
    paths.update({name: bundle / name for name in ARTIFACTS})
    required = ("verus", "rust_verify", "z3", "vstd.vir", "libvstd.rlib")
    for name in required:
        if not (verus.parent / name).is_file():
            raise ValueError(f"expected standalone Verus distribution component: {name}")
    paths.update({"toolchain/" + p.name: p for p in verus.parent.iterdir()
                  if p.is_file() and (p.name in required or p.suffix in {".so", ".rlib", ".vir"})})
    return {name: sha256(path) for name, path in sorted(paths.items())}


def fresh_output(path: Path) -> Path:
    result = require_output_root(path, False)
    if not result.parent.is_dir():
        raise ValueError("output parent must already exist")
    # Exclusive creation prevents a failed rerun from leaving a stale admission.
    result.mkdir(exist_ok=False)
    return result


def run_logged(command: list[str], output: Path, label: str, timeout: int,
               env: dict[str, str]) -> dict:
    start = time.monotonic()
    try:
        completed = subprocess.run(command, cwd=output, env=env, text=True,
                                   capture_output=True, timeout=timeout, check=False)
        result = {"command": command, "returncode": completed.returncode,
                  "stdout": completed.stdout, "stderr": completed.stderr}
    except subprocess.TimeoutExpired as error:
        def decode(value):
            return value.decode(errors="replace") if isinstance(value, bytes) else (value or "")
        result = {"command": command, "returncode": -1, "stdout": decode(error.stdout),
                  "stderr": decode(error.stderr) + "\nTIMEOUT"}
    result["wall_seconds"] = round(time.monotonic() - start, 4)
    write_log(output / f"{label}.log", result)
    return result


def validate(source: Path, bundle: Path, obfuscator: Path, verus: Path,
             output: Path, timeout: int) -> dict:
    record = {"schema_version": "verusage-boolean-validation-v1", "status": "rejected",
              "checks": {}, "phase": "identity"}
    try:
        before = identities(source, bundle, obfuscator, verus)
        record["input_hashes"] = before
        env = dict(os.environ, VERUS_Z3_PATH=str(verus.parent / "z3"))
        record["phase"] = "structural"
        structural = run_logged([str(obfuscator), "bool-check", str(source), str(bundle)],
                                output, "structural", timeout, env)
        if structural["returncode"] != 0 or "PASS:" not in structural["stdout"]:
            raise RuntimeError("source-bound artifact reconstruction failed")
        version = run_logged([str(verus), "--version"], output, "verus-version", timeout, env)
        if version["returncode"] != 0:
            raise RuntimeError("cannot identify Verus version")
        record["verus_version"] = (version["stdout"] + version["stderr"]).strip()
        for label, path in (("clean_endpoint", source),
                            ("typed_atoms", bundle / "typed_source.rs"),
                            ("equivalence_certificate", bundle / "certificate.rs"),
                            ("transformed_endpoint", bundle / "transformed.rs")):
            record["phase"] = label
            snapshot = output / f"{label}.rs"
            shutil.copyfile(path, snapshot)
            result = run_logged([str(verus), str(snapshot)], output, label, timeout, env)
            record["checks"][label] = {**checked_verus(result, label),
                                       "sha256": sha256(snapshot),
                                       "wall_seconds": result["wall_seconds"]}
        record["phase"] = "final_identity"
        if before != identities(source, bundle, obfuscator, verus):
            raise RuntimeError("input or toolchain changed during validation")
        expected = {"clean_endpoint": before["source"], "typed_atoms": before["typed_source.rs"],
                    "equivalence_certificate": before["certificate.rs"],
                    "transformed_endpoint": before["transformed.rs"]}
        for label, digest in expected.items():
            if record["checks"][label]["sha256"] != digest:
                raise RuntimeError("verified snapshot differs from bound input")
        record.update(status="admitted_offline_boolean_rewrite", phase="complete",
                      effective_triggers="unobserved",
                      claim_boundary="Pure Boolean composition of frozen, bool-typed atoms; "
                      "trusted AST adapter plus Verus/SMT, not a kernel proof of arbitrary Rust equivalence; "
                      "endpoint trust remains the frozen benchmark trust; no proof-hardness claim.")
    except (OSError, ValueError, RuntimeError) as error:
        record["error"] = str(error)
    (output / "validation.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--obfuscator-bin", type=Path, required=True)
    parser.add_argument("--verus-bin", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=180)
    args = parser.parse_args()
    if args.timeout_seconds <= 0:
        raise ValueError("timeout must be positive")
    obfuscator = require_executable(args.obfuscator_bin, "obfuscator")
    verus = require_executable(args.verus_bin, "Verus")
    output = fresh_output(args.output_dir)
    record = validate(args.source.resolve(), args.bundle.resolve(), obfuscator, verus,
                      output, args.timeout_seconds)
    print(output / "validation.json")
    if record["status"] == "rejected":
        print(f"ERROR [{record['phase']}]: {record['error']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
