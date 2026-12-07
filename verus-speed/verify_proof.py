#!/usr/bin/env python3
"""Trusted verification of a candidate proof against the original task (AXLE `verify_proof` for Verus).

A candidate is accepted only if
1. Verus verifies it, and
2. it is the original task with proof code added (lynette `additions` or the
   repository proof guard: exec code, signatures and specs unchanged), and
3. it adds no trust escape and no scope trick (`proof_guard.escape_problems`,
   always applied): the scan runs on a lexed token stream (comments, string and
   char literals blanked, raw identifiers and Unicode normalized like rustc), so
   neither `assume (`, `"//"; assume(false)`, `#[verifier::r#external_body]`,
   `use ..::admit as ok`, `axiom fn`, `#[cfg(..)]`, `include!`, `macro_rules!`
   nor a new `impl`/`mod` slips past it. Escape identifiers are counted per fn,
   so an original that already contains escapes (dependency stubs) still works,
   but a candidate may not add one or move one to another fn. New definitions
   and imports may not shadow a name the original uses, and the original's
   imports must stay.

The structural check takes about 0.1 s and runs in parallel with Verus.

  python3 verus-speed/verify_proof.py ORIGINAL.rs CANDIDATE.rs
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/proof_time"))
from proof_guard import check as guard_check, escape_problems  # noqa: E402

CACHE = Path.home() / ".cache/verus-skill"
LYNETTE = Path(os.environ.get("LYNETTE", CACHE / "build/lynette/release/lynette"))
VERUS = CACHE / "toolchains/bb1f342/verus-release/verus"


def structure(original: str, candidate: str) -> list[str]:
    """Problems that make the candidate not a proof-only change of the original.

    Two structural checks with different blind spots are combined: lynette
    `additions` (AST level) and the repository's proof guard
    (scripts/proof_time/proof_guard.py: headers, spec bodies and proof-stripped
    exec bodies unchanged). The candidate passes if either accepts it; trust
    escapes and scope tricks are checked separately and always apply."""
    problems = escape_problems(original, candidate)
    with tempfile.TemporaryDirectory(prefix="vproof_") as d:
        o, c = Path(d) / "orig.rs", Path(d) / "cand.rs"
        o.write_text(original)
        c.write_text(candidate)
        # `additions`, not `compare`: compare extracts pure Rust and so drops proof
        # functions, including their requires/ensures.
        p = subprocess.run([str(LYNETTE), "additions", str(o), str(c)], capture_output=True, text=True)
    if p.returncode != 0:
        guard_errors = guard_check(original, candidate, scan=False)
        if guard_errors:
            out = (p.stdout + p.stderr).strip()[-160:]
            problems.append(f"not a proof-only change (lynette: {out}; guard: {guard_errors[:2]})")
    return problems


def verify(candidate: str, timeout: int = 900, extra_args: list[str] | None = None) -> dict:
    d = Path(tempfile.mkdtemp(prefix="vproofv_"))
    try:
        (d / "candidate.rs").write_text(candidate)
        env = dict(os.environ, RUSTUP_HOME=str(CACHE / "rustup"), CARGO_HOME=str(CACHE / "cargo"))
        env["PATH"] = f"{CACHE / 'cargo/bin'}:{env.get('PATH', '')}"
        try:
            p = subprocess.run([str(VERUS), "candidate.rs", "--output-json", *(extra_args or [])], cwd=d,
                               env=env, capture_output=True, text=True, timeout=timeout)
            res = json.loads(p.stdout).get("verification-results", {})
        except (subprocess.TimeoutExpired, json.JSONDecodeError):
            res = {}
        return {"verified": bool(res.get("success")), "errors": res.get("errors")}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def verify_proof(original: str, candidate: str, timeout: int = 900) -> dict:
    with ThreadPoolExecutor(2) as ex:
        s = ex.submit(structure, original, candidate)
        v = ex.submit(verify, candidate, timeout)
        problems, ver = s.result(), v.result()
    return {"okay": ver["verified"] and not problems, "verified": ver["verified"], "problems": problems}


def main() -> None:
    orig, cand = (Path(p).read_text() for p in sys.argv[1:3])
    print(json.dumps(verify_proof(orig, cand), indent=1))


if __name__ == "__main__":
    main()
