# Classic SMT-cost ideas vs. what evolution found (2026-11-19)

Prompted by Kexin's hints (symmetry breaking, SMT optimization, case
splitting such as `a < 10` / `a >= 10`). Literature survey by a subagent;
citations checked against ACM DL / Springer / dblp / arXiv. Items marked
UNVERIFIED were not checked.

## 1. Classic ideas, ranked by "classic status x maps to a Verus proof edit"

| # | Idea (lineage) | Verus proof edit | Evidence in literature |
|---|---|---|---|
| 1 | Context / premise selection (MePo 2009, SInE 2011, MaSh 2013 -> Shake FMCAD'24) | delete unused lemma calls / requires / asserts; narrow `broadcast use` scope; pass facts via lemma `requires` | Shake: 96-99% of query assertions are outside the unsat core; irrelevant context explains 78% of instability; Verus SOSP'24: IronKV queries 95% smaller, 10x faster |
| 2 | Quantifier-instantiation control (Simplify e-matching 2005; Leino & Pit-Claudel CAV'16; Axiom Profiler TACAS'19) | explicit narrow `#[trigger]`, avoid matching loops, replace ambient forall with explicit lemma calls | Verus picks minimal triggers by design (SOSP'24 s3.1) |
| 3 | Divide and conquer / VC splitting (cube-and-conquer HVC'11; Boogie VC splitting 2008; Dafny `{:split_here}`, `--isolate-assertions`) | `#[verifier::spinoff_prover]` helper lemmas, `assert ... by`, per-case lemmas (`if x < 10 {..} else {..}`) | Dafny documents splitting as a stability/time tool |
| 4 | Abstraction of definitions + CEGAR workflow (IronFleet SOSP'15 opaque/reveal/fuel; CEGAR CAV'00) | `#[verifier::opaque]`, local `reveal`, `reveal_with_fuel(f, n)`; "opaque by default, reveal on demand" | IronFleet: opaque/reveal used "to keep verification time manageable" |
| 5 | Theory isolation (Nelson-Oppen TOPLAS'79) | `by(nonlinear_arith)`, `by(bit_vector)`, `by(integer_ring)` give small context-free queries | Verus SOSP'24 s3.3 |

Lower applicability: symmetry breaking (Crawford KR'96, Shatter DAC'03,
Deharbe CADE'11) maps only to hand-written WLOG lemmas (Harrison TPHOLs'09),
rare in systems proofs. Interpolation (McMillan CAV'03) ~ a lemma whose
statement uses only interface symbols (overlaps #1/#3). IC3/PDR, k-induction,
CDCL, DPLL(T) are solver/model-checker internals; only analogies.

Gap (agent's claim, UNVERIFIED that none exists): no peer-reviewed work on
LLM-driven proof-time optimization for Verus. Closest: Shake/Cazamariposas
(automatic, instability-focused), arXiv 2601.12845 (time-preserving pruning
of LLM Dafny proofs), Tunable Automation arXiv 2512.03926 (broadcast scope).

## 2. Our 52 card-learning edits, tagged by classic idea

Keyword tagging of `evo_cards/examples.json` (rough, by regex on the edit):

| classic idea | helpful | structural (all-or-nothing, helpful) | harmful |
|---|---|---|---|
| #3 split / lemma extraction (spinoff helper per Step kind) | 7 | 8 | 0 |
| #2 trigger control | 10 | 1 | 2 |
| #1 context pruning (pure deletes) | 5 | 0 | 2 |
| #1 drop irrelevant `Step` case | 2 | 0 | 0 |
| #1/#4 reveal / broadcast scoping | 1 | 0 | 1 |
| "targeted fact" (add an exact assert; manual instantiation / cut) | 2 | 0 | 4 |
| other rewrites | 4 | 0 | 3 |

Card <-> idea: card 1 = #3 (case split on the step constructor, each case in
its own query: cube-and-conquer at proof level); card 2 = #1 + case pruning;
card 3 = #1 (premise selection); card 4 = encoding choice (avoid set
subtraction / expanded forall); card 5 = manual instantiation (the only kind
with more harmful than helpful examples); card 6 = #1/#4 scoping; card 7 = #2.

Not found by evolution: value-range case splits (`x < 10` style; no improving
edit adds a value-range split), theory isolation (`by(nonlinear_arith)` /
`by(bit_vector)`: 0 edits; our heavy tasks are quantifier/state-machine
heavy, not arithmetic), symmetry / WLOG lemmas (0).

## 3. Reading

- Evolution, with only a cost signal and no technique names in the prompt,
  produced measured, ablation-attributable instances of ideas #1, #2, #3
  (and #4 partially). That is the "self-evolution rediscovers classics"
  story. Caveat: the LLM may know these from the Verus guide (spinoff_prover,
  triggers); what evolution adds is *which* instance helps *where*, with
  measured effect, and the harmful counter-examples.
- The e2e A/B (1.29x, same entry) says the concrete cards do not yet
  transfer to writing proofs from scratch. The idea-level view suggests
  why: the helpful kinds (#1-#3) are about removing or isolating context in
  an existing proof; the card that adds facts (card 5) is the one with mixed
  evidence and is the likely source of padding.

## 4. Possible next steps (not started)

1. Idea-level cards: one card per classic idea, phrased as a procedure with
   a measurement step (CEGAR-style: start minimal, add a fact / reveal only
   on a verifier failure; after verifying, try deleting each lemma call and
   broadcast; split per match arm when one function dominates the profile).
2. Non-LLM operators from the classics, added to the pruning search: Shake /
   unsat-core pruning of lemma calls and `broadcast use` (our pruning misses
   lemma-call and match-arm deletions), automatic per-arm `spinoff_prover`
   split, value-range split search.
3. Test whether naming the classic ideas in the evolution prompt changes
   which edits are found (diversity vs. rediscovery).
