# VeruSAGE obfuscation prototype

This directory implements certificate-gated VeruSAGE obfuscation. The current
method, **certified Boolean abstraction**, rewrites the complete Boolean
composition of a shared specification function. It accepts bounded JSON
proposals from a model or a deterministic branch-restructuring generator,
freezes the original business predicates, and builds an independent equivalence
certificate for each pair. A 4,863-line AC endpoint passed three sequential
shared-function rewrites. See [the method, examples and commands](BOOLEAN_REWRITES.md).

The original single-rule prototype remains available as a baseline:

```text
P ==> Q  ->  !(P) || (Q)
```

The tool applies the rule to one selected implication inside a `spec fn` body
or an `ensures` expression. It freezes `requires`, proof bodies, executable
bodies, attributes, comments, trusted declarations, and every byte outside the
selected AST span. This is deliberately narrower than full-context identifier
renaming or a general relational equivalence checker.

## Evidence model

Admission has three independent parts:

1. `syn_verus` identifies an eligible implication in a supported spec context.
2. The structural checker reconstructs the output from the source and requires
   exact byte equality outside that expression. Source and output hashes bind
   the certificate to one pair.
3. `validate_pair.py` requires nonzero successful Verus checks for the clean
   endpoint, transformed endpoint, and the assumption-free rule lemma in
   `certificates/implication_equiv.rs`. It rejects a substituted certificate
   even when that file independently verifies.

The lemma proves the rewrite schema over two arbitrary booleans. It does not
import or call either benchmark target. The per-instance structural check then
establishes that the concrete file changed by exactly one instance of that
schema. Effective SMT triggers are currently unobserved and are reported that
way.

The prototype rejects implications in `requires` or proof/exec bodies,
comment-bearing candidates, macro invocations inside the selected implication,
source-observing macros such as `include_str!`/`file!`, unknown attributes,
stale hashes, malformed manifests, failed Verus runs, and verification
summaries with zero checked functions. Macros outside the selected span are
inventoried and frozen byte-for-byte; the tool neither expands nor edits them.

## Local parser setup

The Verus fork of `syn` is not a published dependency. Link it from a matching
local Verus checkout; the machine-local link is ignored by Git:

```bash
python3 obfuscation-verusage/scripts/configure_parser.py \
  --verus-checkout "$VERUS_CHECKOUT"
cargo build --manifest-path obfuscation-verusage/Cargo.toml --offline
```

The tested parser is `syn_verus 2.0.96`, paired here with Verus
`0.2025.09.12.bb1f342`. The manifest records the parser ID, while validation
records the exact Verus executable hash and version.

## Use

List candidates without changing the source:

```bash
obfuscation-verusage/target/debug/verusage-obfuscator \
  inventory verified_endpoint.rs
```

Transform candidate zero into a separate output and create a structural
manifest:

```bash
obfuscation-verusage/target/debug/verusage-obfuscator \
  transform verified_endpoint.rs transformed.rs manifest.json 0
```

Validate the pair. Experiment outputs must be below `VERUS_SKILL_RUN_ROOT`:

```bash
python3 obfuscation-verusage/scripts/validate_pair.py \
  --source verified_endpoint.rs \
  --transformed "$VERUS_SKILL_RUN_ROOT/obfuscation-pilot/transformed.rs" \
  --manifest "$VERUS_SKILL_RUN_ROOT/obfuscation-pilot/manifest.json" \
  --rule-certificate obfuscation-verusage/certificates/implication_equiv.rs \
  --obfuscator-bin obfuscation-verusage/target/debug/verusage-obfuscator \
  --verus-bin "$VERUS_BIN" \
  --output-dir "$VERUS_SKILL_RUN_ROOT/obfuscation-pilot/validation"
```

`--allow-temp-smoke` permits `/tmp` only for non-experiment development smoke
checks.

## Validation performed

The implementation tests cover context restrictions, one-span exact rewriting,
selected-span macro, source-observer, unknown-attribute and comment rejection,
frozen outside macros, unrelated-edit rejection, stale hashes, and nonzero
Verus summary enforcement. A development smoke used the reviewed
AL `original_final.rs` endpoint and obtained one verified function with zero
errors for each of clean, transformed, and rule-certificate runs. Those smoke
outputs remain under `/tmp`; no benchmark source was modified.
