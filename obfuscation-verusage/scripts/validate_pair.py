#!/usr/bin/env python3
"""Fail-closed structural and Verus validation for one obfuscation pair."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


RESULT_RE = re.compile(r"verification results::\s*(\d+) verified,\s*(\d+) errors")
CANONICAL_RULE_CERTIFICATE = (
    Path(__file__).resolve().parents[1] / "certificates" / "implication_equiv.rs"
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require_executable(path: Path, label: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise ValueError(f"{label} is not executable: {resolved}")
    return resolved


def require_rule_certificate(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"rule certificate is missing: {resolved}")
    if sha256(resolved) != sha256(CANONICAL_RULE_CERTIFICATE):
        raise ValueError(
            "rule certificate does not match the canonical certificate for this rule"
        )
    return resolved


def require_output_root(path: Path, allow_temp_smoke: bool) -> Path:
    resolved = path.resolve()
    run_root_text = os.environ.get("VERUS_SKILL_RUN_ROOT")
    if run_root_text:
        run_root = Path(run_root_text).resolve()
        if resolved == run_root or run_root in resolved.parents:
            return resolved
    if allow_temp_smoke and (resolved == Path("/tmp") or Path("/tmp") in resolved.parents):
        return resolved
    if run_root_text:
        raise ValueError(f"output directory must be below VERUS_SKILL_RUN_ROOT={run_root_text}")
    raise ValueError(
        "VERUS_SKILL_RUN_ROOT is unset; use --allow-temp-smoke only for non-experiment /tmp validation"
    )


def run(command: list[str], timeout: int) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return {
        "command": [Path(command[0]).name, *command[1:]],
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def checked_verus(result: dict[str, Any], label: str) -> dict[str, Any]:
    combined = result["stdout"] + result["stderr"]
    matches = RESULT_RE.findall(combined)
    if result["returncode"] != 0:
        raise RuntimeError(f"{label} Verus run failed with return code {result['returncode']}")
    if not matches:
        raise RuntimeError(f"{label} Verus output has no verification summary")
    verified, errors = (int(value) for value in matches[-1])
    if verified <= 0 or errors != 0:
        raise RuntimeError(
            f"{label} did not discharge a nonzero proof set: verified={verified}, errors={errors}"
        )
    return {"verified": verified, "errors": errors}


def write_log(path: Path, result: dict[str, Any]) -> None:
    text = (
        f"command: {' '.join(result['command'])}\n"
        f"returncode: {result['returncode']}\n"
        f"stdout:\n{result['stdout']}\n"
        f"stderr:\n{result['stderr']}\n"
    )
    path.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--transformed", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--rule-certificate", type=Path, required=True)
    parser.add_argument("--obfuscator-bin", type=Path, required=True)
    parser.add_argument("--verus-bin", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--allow-temp-smoke", action="store_true")
    args = parser.parse_args()

    output_dir = require_output_root(args.output_dir, args.allow_temp_smoke)
    output_dir.mkdir(parents=True, exist_ok=True)
    source = args.source.resolve()
    transformed = args.transformed.resolve()
    manifest = args.manifest.resolve()
    certificate = require_rule_certificate(args.rule_certificate)
    obfuscator = require_executable(args.obfuscator_bin, "obfuscator")
    verus = require_executable(args.verus_bin, "Verus")

    for label, path in (
        ("source", source),
        ("transformed", transformed),
        ("manifest", manifest),
    ):
        if not path.is_file():
            raise ValueError(f"missing {label}: {path}")

    structural = run(
        [str(obfuscator), "check", str(source), str(transformed), str(manifest)],
        args.timeout_seconds,
    )
    write_log(output_dir / "structural.log", structural)
    if structural["returncode"] != 0 or "PASS:" not in structural["stdout"]:
        raise RuntimeError("structural certificate failed")
    manifest_record = json.loads(manifest.read_text(encoding="utf-8"))
    if manifest_record.get("rule_certificate") != "certificates/implication_equiv.rs":
        raise RuntimeError("manifest rule certificate does not match the selected rule")

    version = run([str(verus), "--version"], args.timeout_seconds)
    write_log(output_dir / "verus-version.log", version)
    if version["returncode"] != 0:
        raise RuntimeError("cannot identify Verus toolchain")

    runs: dict[str, dict[str, Any]] = {}
    summaries: dict[str, dict[str, int]] = {}
    for label, path in (
        ("clean_endpoint", source),
        ("transformed_endpoint", transformed),
        ("rule_certificate", certificate),
    ):
        result = run([str(verus), str(path)], args.timeout_seconds)
        write_log(output_dir / f"{label}.log", result)
        summaries[label] = checked_verus(result, label)
        runs[label] = {
            "file": path.name,
            "sha256": sha256(path),
            **summaries[label],
        }

    record = {
        "schema_version": "verusage-obfuscation-validation-v1",
        "status": "admitted_offline_prototype",
        "manifest_file": manifest.name,
        "manifest_sha256": sha256(manifest),
        "obfuscator": {"sha256": sha256(obfuscator)},
        "verus": {
            "sha256": sha256(verus),
            "version": (version["stdout"] + version["stderr"]).strip(),
        },
        "checks": runs,
        "effective_triggers": "unobserved",
        "claim_boundary": (
            "rule proof plus per-instance exact structural certificate; "
            "not a general relational validator"
        ),
    }
    (output_dir / "validation.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(output_dir / "validation.json")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
