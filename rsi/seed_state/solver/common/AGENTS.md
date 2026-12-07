Repair the Verus proof in candidate.rs.

Rules:
- Read VERUS_BASICS.md and SKILL.md first.
- input.rs is immutable and candidate.rs is the only file you may edit.
- Do not use assume, admit, newly introduced external_body, axioms, or
  unimplemented trusted helpers. Do not weaken or remove requires, ensures,
  recommends, signatures, executable code, or intended specifications.
- Diagnose with ./tools/run_verus.sh candidate.rs and iterate on the smallest proof-only edit.
- Before finishing, require both ./tools/run_verus.sh candidate.rs and
  ./tools/check_proof_only.sh to exit successfully.
- Do not search for trajectories, verified solutions, sibling task outputs, or
  validation/test metadata. Work only from this task, local Verus/vstd
  documentation, verifier diagnostics, and the supplied skill files.
- Finish only after both checks pass. Otherwise leave the best candidate.rs and
  state the precise blocker.
