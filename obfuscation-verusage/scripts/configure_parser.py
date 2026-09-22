#!/usr/bin/env python3
"""Link a local Verus checkout's parser crates into the ignored vendor directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re


EXPECTED_SYN_VERSION = "2.0.96"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--verus-checkout",
        type=Path,
        required=True,
        help="Verus checkout root containing dependencies/syn and dependencies/prettyplease",
    )
    args = parser.parse_args()

    checkout = args.verus_checkout.resolve()
    dependencies = checkout / "dependencies"
    expected = {"syn": dependencies / "syn"}
    for name, source in expected.items():
        if not (source / "Cargo.toml").is_file():
            parser.error(f"missing {name} crate: {source}")
    syn_manifest = (expected["syn"] / "Cargo.toml").read_text(encoding="utf-8")
    version_match = re.search(r'^version\s*=\s*"([^"]+)"', syn_manifest, re.MULTILINE)
    if not version_match or version_match.group(1) != EXPECTED_SYN_VERSION:
        found = version_match.group(1) if version_match else "unknown"
        parser.error(
            f"unsupported syn_verus version {found}; expected {EXPECTED_SYN_VERSION}"
        )

    vendor = Path(__file__).resolve().parents[1] / "vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    for name, source in expected.items():
        destination = vendor / name
        if destination.is_symlink() and destination.resolve() == source:
            continue
        if destination.exists() or destination.is_symlink():
            parser.error(f"refusing to replace existing path: {destination}")
        destination.symlink_to(source, target_is_directory=True)
        print(f"linked {destination} -> {source}")

    marker = vendor / "SOURCE"
    marker.write_text(
        f"verus_checkout={checkout}\n"
        f"syn={expected['syn']}\n"
        f"parser=syn_verus-{EXPECTED_SYN_VERSION}\n",
        encoding="utf-8",
    )
    os.chmod(marker, 0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
