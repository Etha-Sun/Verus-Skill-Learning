#!/usr/bin/env python3
"""Train-only inventory plus a reproducible large-file certified rewrite chain.

No provider calls. The small custom proposal exercises the same JSON boundary
an LLM uses. Full sources, inventories, certificates and logs stay in RUN_ROOT.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import subprocess

from validate_boolean import fresh_output, validate
from validate_pair import require_executable, sha256


ROOT = Path(__file__).resolve().parents[1]
TASK = "AC__vreplicaset_controller__proof__liveness__spec__stable_spec_and_assumption_and_invariants_of_all_phases_is_stable"
FIXTURE_HASH = "e41f6d57344623cb6744789abf81718320557ebed40419795aff2cec30fab400"


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def command(executable, *args):
    result = subprocess.run([str(executable), *map(str, args)], text=True, capture_output=True,
                            timeout=120, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def make_bundle(exe, source, site, folder, formula=None):
    if formula is None:
        proposal = json.loads(command(exe, "bool-propose", source, site["site"], 2))
    else:
        proposal = {key: site[key] for key in ("schema_version", "source_sha256", "site")}
        proposal["formula"] = formula
    write_json(folder / "proposal.json", proposal)
    bundle = folder / "bundle"
    command(exe, "bool-bundle", source, folder / "proposal.json", bundle)
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-root", type=Path, default=ROOT.parent / "fixed-claude-stratified-80-seed20260814")
    parser.add_argument("--obfuscator-bin", type=Path, required=True)
    parser.add_argument("--verus-bin", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    exe = require_executable(args.obfuscator_bin, "obfuscator")
    verus = require_executable(args.verus_bin, "Verus")
    output = fresh_output(args.output_dir)
    fixture = args.fixture_root.resolve()
    rows = list(csv.DictReader((fixture / "split_tasks.csv").open()))
    train = [row for row in rows if row["split"] == "train"]
    sources = {p.stem: p for p in (fixture / "sources").rglob("*.rs")}
    before = {row["task_id"]: sha256(sources[row["task_id"]]) for row in train}
    inventory = []
    for row in train:
        source = sources[row["task_id"]]
        result = subprocess.run([str(exe), "bool-inventory", str(source)], capture_output=True,
                                text=True, timeout=120, check=False)
        entry = {"task": row["task_id"], "project": row["project_code"],
                 "source_sha256": before[row["task_id"]]}
        if result.returncode:
            entry.update(sites=[], rejection=result.stderr.strip())
        else:
            entry.update(json.loads(result.stdout))
        inventory.append(entry)
    write_json(output / "train_inventory.json", inventory)

    original = sources[TASK]
    if TASK not in before or before[TASK] != FIXTURE_HASH:
        raise RuntimeError("pilot endpoint requires the unchanged reviewed train fixture")
    source_text = original.read_text()
    target_start = source_text.index("pub proof fn stable_spec_and_assumption_and_invariants_of_all_phases_is_stable(")
    tail = source_text[target_start:]
    if tail.count("\n{\n}\n") != 1:
        raise RuntimeError("unexpected target proof shape")
    proof = (ROOT / "fixtures/ac_stability.proof").read_text()
    source = output / "ac_clean.rs"
    source.write_text(source_text[:target_start] + tail.replace("\n{\n}\n", "\n{\n" + proof + "}\n"))
    steps = []
    for index, name in enumerate(("request_sent_by_controller_with_key", "resp_msg_matches_req_msg", "has_pending_req_msg")):
        folder = output / f"step_{index + 1}"
        folder.mkdir()
        sites = json.loads(command(exe, "bool-inventory", source))["sites"]
        site = next(s for s in sites if s["function"].split("::")[-1] == name)
        write_json(folder / "model_packet.json", site)
        bundle = make_bundle(exe, source, site, folder)
        validation = fresh_output(folder / "validation")
        result = validate(source.resolve(), bundle, exe, verus, validation, 180)
        if result["status"] == "rejected":
            raise RuntimeError(f"step {index + 1}: {result['error']}")
        manifest = json.loads((bundle / "manifest.json").read_text())
        steps.append({"function": name, "atoms": len(site["atoms"]),
                      "source_sha256": manifest["source_sha256"],
                      "output_sha256": manifest["output_sha256"],
                      "certificate_sha256": manifest["certificate_sha256"],
                      "valuations": manifest["valuations_checked"],
                      "expression_bytes_before": manifest["source_expression_bytes"],
                      "expression_bytes_after": manifest["candidate_expression_bytes"],
                      "checks": result["checks"]})
        source = bundle / "transformed.rs"

    # Exercise a non-Shannon proposal without invoking an external model.
    folder = output / "custom_proposal"
    folder.mkdir()
    small = ROOT / "fixtures/shared_predicate.rs"
    site = json.loads(command(exe, "bool-inventory", small))["sites"][0]
    a = lambda i: ["atom", i]
    formula = ["not", ["not", ["or", ["and", ["and", a(0), a(1)], a(2)],
                               ["and", ["and", a(0), ["not", a(1)]], a(3)]]]]
    bundle = make_bundle(exe, small, site, folder, formula)
    small_result = validate(small, bundle, exe, verus, fresh_output(folder / "validation"), 180)
    if small_result["status"] == "rejected":
        raise RuntimeError(small_result["error"])
    negative = dict(site, formula=True)
    write_json(output / "wrong_proposal.json", negative)
    bad = subprocess.run([str(exe), "bool-bundle", str(small), str(output / "wrong_proposal.json"),
                          str(output / "rejected_bundle")], capture_output=True, text=True)
    if not bad.returncode or "not equivalent" not in bad.stderr or (output / "rejected_bundle").exists():
        raise RuntimeError("non-equivalent negative control was not rejected")
    if before != {task: sha256(sources[task]) for task in before}:
        raise RuntimeError("train source changed during pilot")
    summary = {"status": "passed", "method": "certified_boolean_abstraction",
               "train_inventory": {project: {"files": sum(e["project"] == project for e in inventory),
                                              "eligible_files": sum(e["project"] == project and bool(e["sites"]) for e in inventory),
                                              "sites": sum(len(e["sites"]) for e in inventory if e["project"] == project)}
                                   for project in ("AC", "AL", "IR")},
               "original_fixture_sha256": FIXTURE_HASH,
               "clean_endpoint_lines": len((output / "ac_clean.rs").read_text().splitlines()),
               "steps": steps, "custom_proposal_checks": small_result["checks"],
               "wrong_formula_rejected": True, "raw_sources_unchanged": True,
               "external_model_calls": 0, "proof_difficulty": "unmeasured"}
    write_json(output / "summary.json", summary)
    print(output / "summary.json")


if __name__ == "__main__":
    main()
