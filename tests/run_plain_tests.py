"""Run the zero-argument test_* functions of pytest-style test files without pytest (not installed
on the study host). Used by the stage-1 freeze for the judge regression tests.
  python3 tests/run_plain_tests.py test_proof_guard_regressions test_verify_proof_escapes
"""
import importlib.util
import inspect
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(name: str) -> int:
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(HERE))
    spec.loader.exec_module(m)
    ok = fails = 0
    for n, f in list(vars(m).items()):
        if not (n.startswith("test_") and callable(f)):
            continue
        if inspect.signature(f).parameters:
            print("FAIL", n, "needs fixtures (not supported)")
            fails += 1
            continue
        try:
            f()
            ok += 1
        except Exception as e:  # noqa: BLE001
            fails += 1
            print("FAIL", n, type(e).__name__, str(e)[:300])
    print(name, ok, "ok", fails, "failed")
    return fails


if __name__ == "__main__":
    sys.exit(1 if sum(run(n) for n in sys.argv[1:]) else 0)
