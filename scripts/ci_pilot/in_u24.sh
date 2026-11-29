#!/bin/bash
# Run a command in an Ubuntu 24.04 container (glibc 2.39, needed by Z3 4.16)
# with the pilot run directory and the Rust toolchain cache mounted at the
# same paths. Docker here is rootless, so container root is the host user.
# Usage: in_u24.sh RUN_DIR WORKDIR CMD...
RUN=$1; WD=$2; shift 2
C=$HOME/.cache/verus-skill
exec docker run --rm --network=host -e HOME="$HOME" \
  -e RUSTUP_HOME=$C/rustup -e CARGO_HOME=$C/cargo -e PATH=$C/cargo/bin:/usr/bin:/bin \
  -v "$RUN:$RUN" -v "$C:$C" -w "$WD" ci-pilot-u24 "$@"
