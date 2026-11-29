# Agent handoff (2026-11-28)

Read this first when continuing this repository on a new machine or in a new
agent session. Repository rules stay in `AGENTS.md`; research state stays in
`research_memory/CURRENT.md`. This file adds what so far lived only in a
local agent memory: the user's original requests (verbatim), standing goals
and constraints, where each line of work is, and the environment facts that
took long to find.

## 1. The original requests (verbatim, the starting point of each line)

Keep these in view; they define what the work is for. Secrets in the
original messages are redacted.

### 1a. Proof time as a skill-learning reward (2026-11-06)

> proof time 作为 skill learning 的奖励信号 这个是我需要你做的，你现在将我们meeting中讨论的一些点整理为memory，然后你尝试调研一下proof time相关的方向，看看到底什么样的行为会影响proof time 以及一些优化方式？调研时你可以从网上找一下稍微大一些的repo，贴近真实使用场景的，然后你再研究一些方法能否让agent learn到如何写更快的proof？你使用的agent应该是deepseek，[API key redacted]，自己配置一下，不需要让我配置

Follow-up that fixes the purpose (2026-11-07):

> 另外我们目前这个项目的目标还是尝试将可迁移的信息skill的，你下一步想干什么吗？

Advisor direction (2026-11-09, summarized in the meeting entry
`research_memory/projects/verus_self_evolving/meetings/20261109-001634-*`):
self-evolve existing proofs AlphaEvolve-style (OpenEvolve), keep rewrites that
still verify, and learn skills from attributable before/after pairs; the
program and spec stay fixed, so the proof may be transformed arbitrarily as
long as the verifier passes.

### 1b. Verus verification speed, "AXLE for Verus" (2026-11-22)

> https://arxiv.org/pdf/2606.26442 请你获取一下他们工作的最新版本，github版本，尝试搞明白他们的performance的提升来自于多少的方面。我们在verus上也遇到同样的速度优化问题，请你尝试像AXLE一样，尝试获取Verus上的编译baseline，并尝试参考他们的思想，以及更多Verus社区的小优化，尝试融合，或者你自己去发现问题，最终目标是使我们最终编译Verus速度变快，我觉得你可以参考我们本地已有的Verusage，以及Severus https://arxiv.org/pdf/2611.07194 （如果他们没有开源也可以使用他们对应的那些verus repo）。总之目标是加速证明，最好还能有一些对于LLM写证明时如何写的更快的指导（必要的话）当然如果你能够直接对LLM的证明编译时自动改写并证明就更好了。最好新建一个文件夹，建立的时候要经过我批准。

Steering that followed (2026-11-23):

> 你有正在做的问题吗？所以结论是不值得做是吗？结果缓存是什么意思？这是否是由于我们考虑的verus证明太简单了，都是file级别的，还没有到10k+repo那种

> 你试一下大规模仓库的，我之前给你说了severus中或者verusage所对应的完整verus仓库

> 所以你明白我的意思了吗？为什么你之前做思考的时候这么表层，这些信息都没有仔细调研过

> 请你参考相关的research skill 比如aris，自己去按照这个方向anto research一下，evaluation可能不局限于目前的两个repo，可以找找更多的verus可以跑的repo

> 我觉得我们现在不需要LLM agent 端到端实验吧，我们现在还是对比一下朴素的verus证明速度，verus版本这个，按照你的推荐来就行，提交我觉得你可以自己建立一个新的分支，做好commit规划，不要commit太多次（20+那种），补丁先不要对外，目前都不允许对外pr

> 我的意思是你不要提交到verus仓库，提交到我们自己的仓库是可以的

### 1c. CI/CD verification, release-to-release proof maintenance (2026-11-22)

> 我有个想法，我们能否做CICD的verification，这个一方面是维护repo的某些安全性质，也可以是证明对于大型ai infra的优化是保持等价性的。这只是一些引子，请你尝试找找相关做论文研究的skill，看看这个想法能否产出不错的论文？以及做一些前期的调研，确定我们大概的研究范围，记得一定要做充分的文献调研。在最后idea生成的时候，不能将问题范围限制的太小了，我们要做具有泛化性，一定程度能够解决github 反复merge的问题，我觉得目前或许可以从https://www.anthropic.com/research/formal-verification 这个工作依赖的linux的semantic model试试，或者参考https://www.zellic.io/blog/x86-formal-verification-intro/，总之只是给你提供一点想法，我们尽量做靠谱的研究，不要自己去尝试新建一套IR或者什么，这样会很难扩展

The user's vision, which defines the problem (2026-11-23):

> 这里我的愿景其实是，我们维护一个软件的某些安全属性，然后查看每次pr的修改是否违背的这些安全属性？这里我们规定什么是一个step可能有所考究，因为按照我的理解这个verus 仓库并没有被要求每次提交之后都必须通过验证。但是软件release或者目前使用的当前版本是要求时刻不能有明显漏洞的，所以这里我想的是，在这种情况下，我们去可以先构建一个benchmark，尝试验证软件的一些安全性质。以及软件更新带来的很多pr，对于这些pr，我们可以每个增量的在之前已有的证明上做修改，然后再编译，而我们研究的主题就是如何让这个修改和编译更可规模化。你可能需要找一下更典型的例子，另外，我觉得目前https://riemann.verifytask.cn/可能和这个相关，你可以按照我的研究方向，使用目前已有的一些研究skill把问题和evaluation做具体

> 反正数据集肯定可以丰富丰富，verusweave要是有能用的也可以啊

## 2. Standing goals and working rules (paraphrased from the user)

- Both the Verus speed line and the proof-maintenance line have a standing
  goal set on 2026-11-23: research the problem to the end, with a mature
  evaluation, real novelty, measured gains and a possible paper. Done
  criteria are at the top of `research_memory/CURRENT.md`.
- Run the next experiment without asking; performance first. Still ask
  before paid API runs, before commits and pushes, and before creating new
  top-level folders.
- Read primary sources (paper body, docs per feature, code) before framing a
  direction; never state "X does not do Y" without checking. The user called
  skimmed framing "表层" once (AXLE does rewrite proofs).
- Never submit anything to the upstream verus-lang/verus repository (no PRs,
  no issues with our patches). Pushing to the user's own repositories is
  fine.
- Since 2026-11-23 the group may not use the old server's CPU/GPU. Ask
  before restarting any compute there. A new machine may lift this; confirm
  with the user.
- Reply to the user in Chinese. When editing the user's own text (emails,
  messages), change as little as possible.
- No Claude/AI attribution trailers in commits or PR descriptions.

## 3. Where each line of work is

| Line | Code and report | State (2026-11-28) |
|---|---|---|
| Proof time / evolution / cards | `scripts/proof_time/` (incl. `evolve/`, `skills/`), entries under `research_memory/projects/verus_self_evolving/experiments/20261106-*` and `20261109-001911-*` | Evolution beats pruning (cost 0.42x vs 0.73x of human proofs on 12 heavy tasks); learned cards did not transfer end to end (1.29x); classic-idea cards 0.94x (n.s.); extended pruning 0.68x. Details and caveats in the `20261109-001911` entry. |
| Verus speed (AXLE for Verus) | branch `feat/verus-speed-20261123`, folder `verus-speed/` (`README.md`, `RESEARCH_PLAN.md`, `AXLE_FOR_VERUS.md`, `patches/`) | Resident verifier 0.35-0.53x per file with 0 verdict mismatches; repo single-function slice 0.25-0.52x on 7 projects; trusted acceptance check. Open: newer-Verus phase breakdown, concurrency sweep, larger cheat set. |
| Proof maintenance (CI/CD) | private repo `Etha-Sun/CI-CD-Verification` (benchmark of 118 tasks, replay scripts, compact results, docs); proposal entry `research_memory/projects/verus_self_evolving/ideas/20261122-220447-*` | Benchmark and characterization exist; the repair method is not evaluated yet. |

Not in any repository (by rule): raw verifier logs and complete run
directories, the DeepSeek key, chat archives, machine-local context.

## 4. Environment facts worth not rediscovering

- Verus 0.2025.09.12 is the main benchmark version. 0.2026.11.02 verifies
  only 461 of 849 VeruSAGE files unchanged (old: 802) and is about 2.1x
  slower per file; on a host with GLIBC < 2.38 it runs only through a
  launcher rebuilt from source with PyPI Z3 4.16.0 (`VERUS_Z3_PATH`).
- Verus 0.2025.09.12 builds from source in about 2 minutes with `vargo`
  (needs a `z3` binary in `source/`); the resident-mode patches are in
  `verus-speed/patches/` on the speed branch.
- Upstream Verus projects for repository-scale runs are cloned at pinned
  commits listed in `verus-speed/README.md` section 5. Anvil needs commit
  `a65d68c1` or later and `cargo +1.88.0 build` in `src/deps_hack` first.
  Atmosphere `17ceb4d` does not verify cleanly with 0.2025.09.12.
- Exact proof cost: Z3 `rlimit` from SMT-log replay
  (`scripts/proof_time/smt_replay.py`, `verus-speed/fast_cost.py`). It is
  deterministic for a fixed seed but changes with the Z3 seed; check small
  effects on several seeds (single-seed ablation overstated some gains).
  Seconds are unreliable on a shared host; compare whole-repo versions with
  `verus-speed/repo_rlimit.py`.
- A run with a tiny `--rlimit` writes the same SMT log as a normal run
  (except the rlimit value), so verdict and exact cost come from one replay;
  `by (compute)` obeys the same limit.
- Batching files as modules of one crate saves CPU only on light passing
  files; a batch failure must be re-run alone.
- Do not kill or wait for processes with `pkill -f` / `pgrep -f` /
  `ps | grep` when the pattern also appears in the same shell command (it
  matches its own shell); kill by pid.
- End-to-end agent episodes: `scripts/proof_time/e2e_codex.py` (Codex CLI
  driving DeepSeek V4 Pro inside bwrap). Load the API key from a local env
  file before launching; a missing key fails every episode instantly and the
  failed `result.json` files are cached, so delete them before relaunching.
- `lynette compare` ignores proof functions; use `lynette additions`.

## 5. On a new machine

1. Create `.agent-context.local.md` (ignored) with `VERUS_SKILL_DATA_ROOT`,
   `VERUS_SKILL_RUN_ROOT`, the Verus toolchain path and the key file path.
2. Rebuild the Verus toolchains (section 4) and re-clone the pinned
   upstream projects; check one single-file task and one repository
   (IronKV) before any experiment.
3. Run outputs referenced by the entries (`proof-time-study-20261106/`,
   `verus-speed-20261122/`, `ci-verification-pilot-20261122/`) are not in
   git; copy them from the old run root if the numbers must be re-analyzed.
