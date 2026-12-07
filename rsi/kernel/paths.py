"""Machine paths. Everything is derived from env vars so that no personal
absolute path is committed:
  VSL_HOME      home whose .cache/verus-skill holds toolchains and sources
  VSL_RUN       run directory of this study
  VSL_NODE      node install that provides the codex CLI
  VSL_SECRETS   env file with DEEPSEEK_API_KEY (never printed)
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get("VSL_HOME", str(Path.home())))
CACHE = HOME / ".cache/verus-skill"
TOOLCHAIN = CACHE / "toolchains/bb1f342"
VERUS = TOOLCHAIN / "verus-release/verus"
Z3 = TOOLCHAIN / "verus-release/z3"
RUN = Path(os.environ.get("VSL_RUN", str(HOME / "verus-skill-runs/proof-superopt-rsi-20261207")))
NODE = Path(os.environ.get("VSL_NODE", str(Path.home() / ".local/opt/node")))
SECRETS = Path(os.environ.get("VSL_SECRETS", str(HOME / "verus-skill-private/deepseek.env")))
STUDY = HOME / "verus-skill-runs/proof-time-study-20261106"
BENCH = CACHE / "src/verus-proof-synthesis/benchmarks/VeruSAGE-Bench"


def codex_native() -> Path:
    for p in (NODE / "lib/node_modules/@openai/codex/node_modules/@openai").glob(
            "codex-linux-*/vendor/*/bin/codex"):
        return p
    raise FileNotFoundError("native codex binary not found under VSL_NODE")


def verus_env() -> dict:
    """Environment for running Verus on untrusted input: whitelisted host variables only."""
    keep = ("USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "PATH", "HOME", "TMPDIR", "VERUS_Z3_PATH")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.update(RUSTUP_HOME=str(CACHE / "rustup"), CARGO_HOME=str(CACHE / "cargo"))
    env["PATH"] = f"{CACHE / 'cargo/bin'}:{env.get('PATH', '')}"
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONPYCACHEPREFIX="/proc/vsl-no-pycache")  # R4 F1
    return env
