# HANDOFF：证明超优化 + 递归自我改进（2026-12-07 起）

任务说明：`tools/PROMPT_rsi_verus_agent_20261207.md`。代码在分支 `feat/proof-superopt-rsi-20261207`，目录 `rsi/`。
实验产物放在 RUN = `$VSL_RUN`，即 `verus-skill-runs/proof-superopt-rsi-20261207/`，环境变量见 `RUN/env.sh`。

## 暂停点（2026-12-07 07:20 UTC，Claude 5 小时额度用到 98%，发起会话要求暂停；约 07:35 恢复，步骤 1–5 进行中）

暂停时的状态：
- 没有任何东西在跑：loop 已停（`RUN/STOP` 在），没有 DeepSeek episode，没有元 agent，没有 watcher。
- 基线 G0 已完成（42/42，结果见“阶段 0 结果”）。
- R4 审核（F1–F13）的修复大部分已写进代码，但**全部未提交**。改动的文件：digest、contract.md、episode（`sha_after`，F5，刚加、未测）、groups、leak_test、learning_eval、materials、meta、netproxy、paths、sandbox、loop、BRIEF.md、test_loop_dryrun，以及 `superopt_eval.py`。
- `superopt_eval.py` 是负责 F2/F3/F4/F9 的 subagent 改的。它做到一半时被我停掉（为了省额度），这部分改动**没有审过**。
- F8 泄漏测试（E/L 针，真实配置）已通过：`pass: true`，0 处意外可见，网络被拦。结果在 `RUN/audit/leak_test.json`。当时的 kernel_hash 是 9ddae9d6c9b8；冻结时以最终代码重算为准。

恢复步骤（用户说继续之后）：
1. 用 `git diff rsi/kernel/superopt_eval.py` 审 subagent 写了一半的改动，决定是补完 F2/F3/F4/F9 还是先回退。要补的内容：L 上先粗筛，再在 hidden-E 上做成对比较，阈值用噪声校准。
2. 跑测试：`tests/test_loop_dryrun.py`、`test_accounting.py`、`test_sandbox_escapes.py`，以及 episode 的 `sha_after`。全部通过后提交（不加 AI 署名）。
3. 归档 r001：判为 void（F7），移到 `RUN/audit/`。
4. 用新的种子 BRIEF 重新 init，并移走旧的 `RUN/state`、`improver_versions`、`loop_state.json`。
5. 写 HANDOFF 决定 31 及以后（R4 的处理；不读 H 人类证明，这是分类器拒绝过的）和 REVIEW_LOG（R4）。
6. 删掉 STOP，冒烟 2–3 轮（元 agent 同时只跑 1 个）。
7. R5 复审 → 冻结 → 正式循环。

## 当前阶段

（暂停前的记录）阶段 0 收尾 + 阶段 1 冒烟（2026-12-07 05:30 起）：42 个 episode 的基线 G0 正在跑（种子配置 cfg_0db52f8e289e21c0，12 并行，`RUN/scripts/run_baseline_g0.py`，日志 `RUN/episodes/baseline_g0.log`）；种子剪枝器在 L 上的评测在跑（`RUN/superopt/eval_954f6569c966bb21`）；它一出结果，元 agent 冒烟 2 轮自动开始（`RUN/scripts/start_loop_smoke.sh`，日志 `RUN/loop_smoke.log`）。基线没跑完时学习评测推迟、验证器评测等回放语料（决定 27）。之后：baseline.json、回放语料、阶段 1 审核（1–2 个审核者）、冻结、正式循环。

## 任务说明更新（2026-12-07 约 01:50，按新版执行）

发起会话转达：用户把任务说明改得更激进，以新版 `PROMPT_rsi_verus_agent_20261207.md` 为准。框架据此调整：

- **整条链路一起演化**：解题 agent 的验证命令改为可变的 `solver/common/check`（种子 = 直接调验证器副本，种子验证器 = 原版）。配置里随身带着当时的 `verifier/` 和 `superopt/`，check 通过环境变量拿到它们。
- **原版 Verus 只做事后审计**：episode 的最终证明、每个报告数字、每个进入 skill 提取的精简证明都由原版复核（原本就是这样）。去掉了"误判通过为零才能给解题 agent 用"的门槛。每个 episode 记录 check 对最终证明的判定与原版是否一致；验证器副本按版本记录误判通过和误判失败。
- **验证器副本的保留规则**：变异集上的几何平均延迟比优于 incumbent 3% 以上，且误判通过不比 incumbent 多（不设绝对门槛，但不允许在同一批文件上比现任更不可靠）；误判失败按"回退到原版"的成本计入分数。理由：没有任何正确性约束时，"全判通过"的验证器会因为最快而被保留；而缩小上下文、调 trigger 这类激进优化通常只会造成误判失败（不完备），不会造成误判通过，所以这条约束不挡激进方向。
- **超优化的保留规则加了第二条路径**：链路端到端更快（每个任务剪枝耗时的几何平均降 ≥ 10%，rlimit 最多差 0.2%）也算变好，对应新目标"整条检验链路端到端 1/10"。
- **四组的定义**：G1 = 种子配置（原版、无剪枝、无学习），就是阶段 0 的基线 episode；G4 = 冻结 state 的整条演化链路，不学习；G2/G3 = G4 + learn(raw/min)。
- **验证器副本的起点**：上一阶段 dev 树（E3–E12，env 开关）的改动已导出为 `verus-speed/patches/verus-dev-bb1f342-E3-E12.patch`（提交 8e80d27），dev 树以只读方式提供给元 agent 和构建沙箱（`VSL_VERUS_SRC_DEV`）。原始工作树不动。
- **Ultracode**：本会话现在收到了系统确认，之后的实质性任务（审核、复盘、诊断）用 Workflow 编排。

## 资源规则（2026-12-07 约 03:30 起，发起会话转达用户要求，任务说明里也已加上）

此前一共开了约 122 个 agent，触发了 Claude 的 5 小时上限。从此按下面执行：

1. 不再默认用 Workflow。只有确实需要并行时才用，单个 workflow 不超过 3 个 agent。
2. 我自己起的 subagent，同时最多 2 个。读日志、汇总、格式化这类机械任务用低推理强度；能用脚本做的不用 LLM。
3. 元 agent 的 `claude -p` 和我用的是同一份额度：
   - 同时只跑 1 个，duel 的两臂改为先后跑；
   - 给它的输入用脚本生成的摘要和剖析数据（`RUN/digest/`），不给整份原始日志；
   - 每轮记录调用次数和耗时（写进轮次记录）；
   - 推理强度保持 xhigh 不变。
4. 碰到额度上限时，不要马上批量重试。等待重置期间先做不需要 LLM 的工作：跑 Verus、评测剪枝器、跑 DeepSeek episode。
5. R3 审核停在半途（5 个视角的发现者都已完成，65 条发现中 34 条已由两名怀疑者确认）。未核实的 31 条由我读代码核实，不再起新的审核者。之后的阶段审核只保留两个视角：判定和作弊漏洞、人写证明泄露。其他视角留到阶段结束时合并做一次。

## 关键决定（附理由）

1. **任务划分（冻结在 `rsi/kernel/splits.json`）**
   - H（held-out，34 个）：10 个 e2e_heavy_test、fixture 的 test-20，以及 4 个同时属于 fixture 的重任务。
   - E（解题评测集，30 个）：除 H 之外的全部 e2e 重任务，包括上一轮的 16 个 dev。
   - L（学习池，24 个）：其余重任务。
   - 理由如下。
     - 解题 agent 只在 E 上跑。
     - 学习材料只来自 L 的人写证明，所以 E 的人写证明不会经由 skill 泄露给解题 agent（kernel 在 n-gram 级别检查）。
     - 超优化只在 L 上评测。
     - 程序审计：E 或 L 的 54 个文件里，没有一个包含 H 目标的证明体。阳性对照 49/49 能检出。见 `RUN/audit/leak_audit.json`。
     - 另查过：L 文件里也不含 E 目标的证明体。
   - L 中有 4 个 NR mmu rl2 任务的目标函数名在文件里出现多次，无法唯一定位，因此被排除出超优化集。另外还有一部分人写证明拼进任务文件后通不过 verify_proof，也被排除，清单见 `RUN/superopt_cache/human/`。
2. **人写证明的拼接方式**：把 benchmark 的 verified 文件里的目标函数（加上源文件中不存在的新辅助引理），用原始文本拼进任务文件，然后过 verify_proof。不能直接拿整个 verified 文件，因为它和任务文件在目标之外也有差别，会被 lynette 和 guard 拒绝。也不能去注释，因为 doc 注释在 lynette 眼里是属性。
3. **基础设施组（G1）**：VERUS_BASICS.md（`rsi/infra/`，只写语法和工作区机制）+ 原 base.md 作为 SKILL.md。所有组都同样提供。
4. **元 agent 的沙箱**：bwrap，主机只读，所有 home 和数据根目录都隐藏。只能写 state 工作树和本轮 scratch，网页工具禁用；全部 transcript 留存，并扫描网络命令和禁区路径。剩余风险：Bash 理论上能联网（claude 自身要用 API，无法在沙箱里断网）。目前靠扫描 transcript 发现，发现即作废该轮。
5. **改进器的递归**：改动 improver/（PROCEDURE.md、BRIEF.md、tools/）会生成挑战者版本。接下来 2 轮做 duel：冠军和挑战者从同一 incumbent 并行各跑一次，按下游增益之和决定去留。增益的定义：超优化保留时为 log(gm 比值的下降)，学习保留时为配对多解题率。
6. **统一沙箱基座（`kernel/sandbox.py`）**：所有沙箱隐藏 `/run`（只读暴露 DNS 配置）、隐藏容器 socket 目录，unshare pid/ipc/uts/cgroup，新会话。从沙箱交回主机的文件一律用 `read_regular` 读（拒绝符号链接、FIFO）。理由：审核实测 `systemd-run --user` 和 `/proc/<pid>/root` 都能逃逸。
7. **DeepSeek 密钥只在 usage proxy 里**：codex 拿到的是假密钥，proxy 转发时注入真实密钥。理由：codex 沙箱环境里能看到密钥。
8. **停用 daemon 模式**：它在主机侧按请求路径验证，是泄漏通道。解题 agent 的快速反馈改由元 agent 的验证器副本（`verifier/`）经 `check` 提供，在解题沙箱内运行。
9. **验证器副本是第三个可变对象**（`verifier/`，评测见 `kernel/verifier_eval.py`）：
   - 评测集：重放集（基线 episode 的验证调用快照 + L 人写证明，元 agent 可见）+ 隐藏变异集（每次评测新生成，删 1–3 条单行证明语句，元 agent 不可见，防止记忆判定）。
   - 同一时间窗口内交错跑原版、incumbent、候选，配对算延迟比。
   - 保留条件（新版说明，取代原来的"误判通过为零"）：变异集上计入误判失败代价的几何平均延迟比优于 incumbent 3% 以上，且误判通过不比 incumbent 多。
   - 剪枝器通过 `VSL_FAST_VERIFY` 拿到它；如果剪枝器用了它，剪枝评测的缓存键包含验证器的哈希。
10. **解题 agent 的提示可改**：AGENTS.md（同时作为 codex 的 prompt）移到 `solver/common/`，内核里的文本只作缺省。规则由沙箱和判定强制执行，不靠提示。codex 的系统提示没有开放（codex CLI 没有稳定的接口），记为局限。
11. **四组定义**：见上面"任务说明更新"。G1 复用阶段 0 基线 episode（同一配置、同一 kernel_hash 才复用）。每组解出的证明另外跑一遍冻结的剪枝器（事后精简，零 LLM 成本），报告事后的证明成本。
12. （已被第 11 条取代）
13. **学习流程在循环里只在精简材料上评测**。这会让学习流程偏向精简材料（"主场优势"），威胁 3 对 2 的公平性。缓解：契约要求 learn 不区别对待两种材料；阶段 3 前请审核 subagent 检查冻结的 learn 有没有针对精简材料的特殊处理。最终报告把这一点写为效度威胁。
14. **结果复用只在代码版本相同时进行**：result.json 记录 `kernel_hash`；哈希不同的旧结果移到 `stale/` 后重跑。
15. **Ultracode / Workflow**：起初本会话没有收到系统确认，所以用 Agent 子代理；之后系统确认了 ultracode，实质性任务（审核、复盘、诊断）改用 Workflow 编排。
16. **判定收紧（提交 3f8adcd）**：
    - 转义扫描改在词法化的 token 流上做（注释、字面量清空，Unicode/原始标识符按 rustc 规范化），按函数计数；另拒：遮蔽原文用到名字的新定义或 import、删掉或挪动原文 import、无函数体的 proof fn、函数挪出原作用域。
    - 改动前 24 个绕过里有 20 个拿到 okay=True；改动后全拒。回归测试：`tests/test_verify_proof_escapes.py`（24 个绕过 + 3 个合法编辑）、`tests/test_proof_guard_regressions.py`（17 个）。
    - 同时放开 `spinoff_prover`、`rlimit(N)` 的增删改，以及不与已有名字冲突的新 `spec fn`。理由：这些都不削弱证明（新 spec fn 只能被新证明代码使用，不改原 spec），而人写证明大量用到它们，旧判定拒掉了 L 中 14 个人写证明里的一部分，超优化集因此偏小。
    - 剩余已知缺口（子代理自报）：新 trait import 改变方法解析、转义清单是黑名单、遮蔽判断按文本 mod 块近似作用域、原文自定义宏只追踪含转义 token 的。交给 R3 审核再核。
17. **L 人写证明基线全部重算**：判定变了，旧缓存（`superopt_cache/human_stale_pre3f8adcd/`）作废。理由：缓存键不含判定版本，旧结果既可能漏收（rlimit/spinoff）也可能误收。
    - 结果（`RUN/superopt/human_baseline_L.log`）：24 个 L 任务里 12 个可用于超优化（旧判定下 10 个）。新增 AC lemma_always_each_vrs…、NR step_MapNoOp…。
    - 不可用的 12 个：4 个 NR mmu rl2 目标函数名不唯一，无法定位；5 个结构不合格（write_change、kill_running_thread、kill_scheduled_thread 改了 exec 代码，new_container_with_endpoint 含 `assume`，lemma_concurrent_trs 的 changed 模式新增的 spec fn 与已有函数重名）；3 个拼接后 Verus 不通过（step_MemOp_refines 缺 import，finish_unmap_and_release_lock、write_stutter）。
    - 12 个任务偏少，超优化的数字按"每任务几何平均"报告，并给出逐任务表。
18. **旧的 `RUN/baseline.json` 指向作废的基线 v1**，已移到 `RUN/audit/baseline_v1_aborted.json`，防止 loop 把它当作基线读入。
19. **判定改为"guard 必过"**（R3）：lynette 的 `additions` 会漏掉 if/else、while 里的 exec 代码和 proof 函数签名的改动，不再用于放行。代价：新增 import 若遮蔽原文用到的名字仍被拒（历史已解 episode 62 个里有 2 个因此被拒）；解题 agent 的 `check_proof_only.sh` 会提示，它可以改用完整路径。
20. **元 agent 和学习流程的网络只通 Claude API**（R3）：理由见 REVIEW_LOG。白名单代理每次调用单独起，日志在本轮 scratch 旁的 `.kernel/proxy.log`，被拒的连接作废该臂。
21. **元 agent 只看 digest，不看原始 episode 日志**（资源规则 + R3）：`rsi/digest.py` 每轮开始刷新 `RUN/digest/`。
22. **学习比较固定在现任学习配置的链路上**：学习现任的链路一直是种子链路（学习改动不改链路），G2/G3/G4 在阶段 3 用冻结 state 的链路重跑。
23. **四组在阶段 3 全部重跑（含 G1）**，同一时间窗口交错执行，用循环没用过的 rep（≥ 100）。理由：顺序执行时，API 速度的日间差异会变成成功率差（R3 记账#9）。预算因此要重排，见下表。
24. **学习保留规则改为单侧配对符号检验（α=0.025）**：零效应误保留约 1.5%，但功效低。学习循环因此很少保留东西；核心结论（3 对 2）来自阶段 3 的新鲜 episode，不依赖循环的保留决定。
25. **剩余风险**：验证器隐藏变异母本元 agent 可见（以 E 上的一次性 final_audit 为准）；剪枝器能凭任务文件识别任务（明文背答案会被泄露检查抓到，编码后的抓不到）；学习循环的误保留会累积；泄露检查只查文本。

26. **种子剪枝器的 guard 副本同步到阶段 0 修好的版本**（2026-12-07，循环开始前）：种子剪枝器自带的 `lib/proof_guard.py` 还是阶段 0 修复前的旧版，把 `requires` 里的 if/else 当成函数体，于是在沙箱里把人写证明判成"header changed"，12 个可用 L 任务中 8 个在 0.1–0.2 秒内放弃（"seed does not verify"）。在宿主上直接跑时，进程里先加载了仓库的新 guard，掩盖了这个问题。处理：把副本换成 `scripts/proof_time/proof_guard.py`（接口不变），作废的状态和评测移到 `RUN/audit/stale_seed_guard/`，重新 init。种子配置因此从 cfg_f9ba6e9bdef72d5a 变为 cfg_0db52f8e289e21c0；在旧配置上跑的那个冒烟 episode 只用来测花费，不算进基线。理由：这是阶段 0 的 harness 修复本应覆盖的副本，不是对剪枝器的优化，发生在第 1 轮之前，不进曲线。

27. **元 agent 的轮次可以在基线跑完之前开始**（2026-12-07，按用户经主会话转达的要求"不要空等"）：剪枝器和验证器的演化不花 DeepSeek 的钱，和基线互不依赖。基线没跑完时，学习评测一律拒绝（记为 refused，不算回退的证据）；验证器评测最多等 4 小时回放语料（语料从基线 episode 固定生成一次），等不到也拒绝。元 agent 的 CONTEXT 里写明这一点，让它这几轮专注 superopt/ 和 verifier/。

28. **花费估算改用 DeepSeek 官方价格，按峰谷计价；默认只在低谷时段启动 episode**（2026-12-07 05:50）：
    - 原来的"保守单价"缓存价高了 3.4 倍、输出价反而低了。官方 deepseek-v4-pro 峰时价为缓存 $0.044、未缓存 $1.32、输出 $3.96（每百万 token）；谷时减半。峰时为周一至周五 UTC 01–04 点和 06–10 点。
    - 换算后，研究至今估算 $8.60，余额差 $8.72；G0 第一批估算 $3.64，余额差 $3.55（谷时）；中止的基线 v1 估算 $4.26，余额差 $4.6（峰时）。两者对得上，之前"估算是余额差的 1.4 倍 / 4 倍"的不一致就是峰谷价造成的。
    - 每个 episode 的预留从 $1.75 降到 $0.75（已见最贵的 episode 按峰时价算是 $0.54）。
    - `RUN/budget.json` 设 `offpeak_only`：之后的批次（学习循环、阶段 3、held-out）只在谷时启动 episode，同样的钱能多跑一倍。基线 G0 例外（`allow_peak`）：它卡着学习循环和验证器回放语料，按峰时价剩下约 30 个 episode 多花约 $6，换回 4 小时。
    - G0 第一批因花费上限停在 15 个 episode：上限 $35 是按旧单价和 $1.75 预留定的，12 个并行时预留就占了 $21。
29. **连接在 5 秒内被重置、且客户端随后重试成功的请求，不算基础设施错误**（2026-12-07）：G0 第一批 799 个请求里有 7 个在 0.1 秒内被上游重置（ConnectionResetError），导致 15 个 episode 中 3 个被标为 infra_error。这类请求在 0.1 秒内失败、codex 随即重试，episode 只损失几秒。规则：状态为空、耗时不超过 5 秒、错误类型是连接类，并且之后同一 episode 有成功请求，才算 transient（计数记在 proxy_requests 里）；最后一个请求失败或慢失败，仍算 infra_error。没有改代理本身（它在 kernel_hash 里，改了会让已完成的 episode 全部作废）。第一批的 3 个 infra_error episode 已被重试流程清掉，重跑。

30. **学习评测改为同一时间窗口内的新鲜配对**（2026-12-07 06:45）：基线 G0 显示，DeepSeek 峰时比谷时慢约 30%（输出 56 vs 79 token/s，每个响应 19.6 vs 15.4 秒）。episode 预算是 1200 秒墙钟，42 个里有 24 个超时，所以 API 速度直接改变解出率：screen 12 题 rep0（大部分谷时）解出 5 个，rep1（全在峰时）解出 2 个。原来的学习评测拿候选的新 episode 去比现任缓存的旧 episode，两者跑在不同时间窗口，速度差会被误当成学习效果。现在每次学习评测给候选和现任各跑一遍新鲜的 episode，同一批、同一代理、交错启动，用循环专用的 rep 号（10–99，每次评测取两个新号，按臂目录幂等）。代价：每个学习臂的花费翻倍（筛选 24 个 episode 约 $5.3，加确认共 84 个约 $18.5，谷时价）。学习循环 $16 的预算大约够 3 次筛选或 1 次完整评测。这是正确性优先于样本量的取舍。阶段 3 本来就是交错重跑（决定 23）。

31. **r001 作废、归档，状态重新 init**（2026-12-07 07:40，R4 F7/F10）：r001 用的是修复前的 loop 进程，转录里有禁读路径（human-gt 索引）的尝试，当时内核没把这一轮判为 void；record 也对不上实际运行的代码。r001 在合并前就被停掉了，main 没有任何改动。原样移到 `RUN/audit/void_r001_20261207/`，并用新的种子 BRIEF 重新 init。基线 G0 继续作为参考：种子 solver 配置没变，cfg_0db52f8e289e21c0 不变。G0 之后改过的 kernel（no-pyc 环境变量、wrapper 的 sha_after、transient 规则）不改变 solver 看到的内容。学习评测和四组对照本来就会在同一时间窗口重跑现任（决定 23、30），不直接拿 G0 的数做配对比较。
32. **被评测的代码必须就是被记录、被合并的代码**（R4 F1）：
    - 提交前清掉被 git 忽略的文件（`git clean -ffdX`），提交后 `status --ignored` 必须为空；
    - 改动 .gitignore、.gitattributes 这类 git 控制文件，整个 arm 判为 void；
    - 所有沙箱都设 `PYTHONPYCACHEPREFIX=/proc/vsl-no-pycache` 和 `PYTHONDONTWRITEBYTECODE=1`，已实测：预先放进去的 .pyc 不会被加载；
    - 每轮记录 loop 进程启动时的代码指纹（F10）：HEAD、未提交文件、关键文件哈希。
33. **转录扫描改成按路径判定，命中禁读路径就把 arm 判为 void**（R4 F6/F7）：
    - 禁读模式匹配的是路径，不再是普通字样，所以代码里的 "held-out seeds" 不会误报。Write/Edit 只看 file_path。
    - 外传模式（凭据、/v1/messages、x-api-key、服务端 web_search/web_fetch、OAuth token）在所有工具输入里都扫。
    - 嵌套的 claude 转录也一起扫；学习过程（learn）同样扫描，结果判为 void 时清空输出。
    - 网络白名单收窄到 api.anthropic.com、console.anthropic.com、platform.claude.com。
34. **digest 不再给 solver 解出的答案，也不再附带回放语料**（R4 F5）：元 agent 只看到解出 episode 的统计和 run_verus 的退出码。这样就切断了“把 E 答案编码后藏进配置，由 check 解码写回 candidate.rs”这条通道的来源。wrapper 另外记录每次检查前后文件的哈希（sha_after），结果里有 `wrapper_calls_file_rewritten` 计数（日志 agent 可写，只作诊断）。
    - 剩余风险：元 agent 看过的 L 人写证明仍可能被编码后带进配置。
    - 对策：`rsi/kernel/candidate_audit.py` 在宿主上扫描全部 episode 的最终 candidate 和 snap，用的是其他 E/L 任务的人写证明特征行，只统计跨任务命中。
      - 首次在阶段 0 的 52 个 episode 上跑：G0 有 44/46 个 episode 有命中，平均 13 条/episode，而且全部来自同一项目。这些都是 `assert(self.endpoints_queue_wf());` 这类 solver 自己也会写的通用行。
      - 所以这项审计只做差分：以 G0 为参照，看命中率和参照没出现过的特征行数。明显高于参照的配置，再人工逐条看命中。
      - 每次报告组间数字之前都要跑一次。
35. **学到的 skill 不得逐字包含 E/L 人写证明行**（R4 F11）：leak_check 默认 `allow_l=False`，对应红线“solver 不接触任何人写证明”的字面意思。
36. **任何脚本都不读 H 人写证明，包括为泄漏检查生成特征行**：我曾想从 H 证明提取特征行扩大 leak_check，这个操作被安全分类器拒绝。我接受这个判断，已撤回 `h_needles`，leak_test 也不再用 H 特征行。H 的防护靠三层：沙箱看不到 H 路径、按路径的禁读扫描、网络和外传拦截（决定 33）。不靠内容匹配。
37. **剪枝器和验证器的 keep 规则改为配对、在隐藏集上判定**（R4 F2/F3/F4/F9，由 subagent 实现）：
    - 剪枝器：候选和现任在同一时间窗口、同一批任务上交错新跑。keep 依据是隐藏集，即 E 任务的人写证明（只在 kernel_private 里，元 agent 只看得到聚合数）。L 上的分数只用来粗筛。
    - 打分规则改为只计目标 fn 加新增 fn（F9）；改动任务文件里其他 fn 的输出按输入计。
    - 验证器的隐藏变异母本改用 E 人写证明（F4），按私有随机划分分成变异母本和 final_audit 两半。
    - 流程（`loop.eval_superopt`）分两步。第一步在 L 上粗筛：候选比现任更便宜，或者墙钟不超过现任的 0.95 倍且代价不超过 1.002 倍，才进入第二步。第二步在隐藏集上配对新跑。
    - 隐藏集判定（`loop.superopt_verdict`）：
      - se 取观测值和校准值 sd/√n 中较大的一个；
      - 判“更便宜”：平均对数代价比 < −max(log(1/0.995), k·se)，并且 wins > losses；
      - 判“更快”：平均对数墙钟比 < −max(log(1/0.9), k·se_w)，并且代价不比现任差到超出噪声；
      - 只换了验证器副本、剪枝器没变时，在 L 上配对跑一次，只检查剪枝器的结果没有变差。
    - 阈值来自 `RUN/superopt_keep_rule.json`（kernel 写，元 agent 不可写）。文件不存在时，任何与剪枝器有关的改动都不保留。
    - 噪声校准（现任对自身的配对比较，在隐藏 E 和 L 上各跑一次）在后台运行：脚本 `RUN/scripts/calib_noise_20261207.py`，汇总写到 `RUN/superopt/calib_noise_20261207/summary.json`。数字出来后补进这里，并写入正式阈值，k=2。
    - 校准开跑时的 judge_hash 是 341d51a52a6e。JUDGE_FILES 里任何一个文件（superopt_eval、sandbox、tasks、guard、verify_proof 等）的内容一变，所有基线都要重算，所以校准跑完之前不改这些文件。
    - 隐藏集每轮都给元 agent 返回聚合数，多轮之后仍可能在 E 上自适应过拟合。对策：先在 L 上粗筛（减少动用隐藏集的次数），并用 k=2 的保守阈值。最终的防线是 held-out 的一次性评测。
    - judge_hash 变了，种子剪枝器的参考分 gm 0.771（judge 7a783799c882）作废，以新 judge 下的重测为准。
38. **H_e2e 第二次使用的处理**（R4 F12）：上一阶段 E17 已经在 H_e2e（10 题）上评过一次，汇总结果元 agent 也看得到。阶段 4 的主结果只用 H 去掉 H_e2e 之后的部分；H_e2e 单独报告，并标明是第二次使用。
39. **沙箱挂载收窄**（R4 F13）：`~/.local` 只挂 `bin` 和 `share/claude`。`.credentials.json` 仍以读写方式挂载，因为 OAuth token 会轮换。这是已接受的风险，外传扫描（决定 33）兜底。
40. **泄漏测试在当前 kernel 上重跑通过**（R4 F8，2026-12-07 07:15）：这次挂的是真实 config_dir 和 vbuild，用 E/L 特征行。结果 0 处意外可见，阳性对照命中，agent 无网络，kernel_hash 9ddae9d6c9b8。冻结时用最终代码再跑一次。

41. **冒烟轮不计入曲线；冻结后重新 init，再开始正式循环**（2026-12-07 08:30）：
    - R4 修复后的冒烟要走一遍完整路径，包括隐藏集配对评测和合并。
    - 噪声校准还要几个小时才出数。为了不空等，冒烟期间先用一个故意放宽的占位阈值 `superopt_keep_rule.json`（provisional：sd_log_cost 0.2，sd_log_wall 0.4，k 2；正式阈值会更严）。
    - 冒烟和校准同时跑 Verus：64 核，可用内存约 216 GB，两边各 3×6 workers，并且都有内存等待。负载变高只会让校准出来的噪声偏大，也就是偏保守。
    - 冒烟期间不花 DeepSeek：`budget.json` 设了 `learning_dry`，学习评测走完 learn、泄漏检查、compose 之后，在开跑 episode 之前停下。
      - 原因：学习循环只有约 $16，一次筛选就要约 $5，冒烟不值得花这笔钱。
      - 配对 episode 用的 `batch.run_jobs` 已经在基线里跑过，配对逻辑有单元测试。
      - 冻结时去掉 `learning_dry`。
    - 冒烟期间 main 上的任何改动都不进入曲线。R5 复审、写入正式阈值、冻结之后，把 state 归档并重新 init，从第 0 轮开始正式循环。
    - 依据：任务说明要求先冻结框架再开始计曲线；同时“人工改动不计入曲线”。
    - 冻结前要定的三件事（上层监督 14:40 提醒，冒烟结束后处理）：
      1. 正式阈值。校准（11:52 出数）显示，种子剪枝器在隐藏 E（29 题）和 L（12 题）上的代价配对噪声都是 0（全部打平），耗时噪声的 sd 约 0.04。所以阈值实际上由 0.5% 的下限和观测 se 决定。冒烟 r001 的结果是 4 赢 0 输 25 平，均值 −0.060，被临时阈值 0.074 挡掉。
      2. 不确定的剪枝器。r001/r002 这类剪枝器带随时发布、截止预算、投机并行，输出可能随负载变化，种子剪枝器噪声为 0 不能直接套用。计划：冻结前用冒烟里最不确定的候选剪枝器跟它自己在隐藏 E 上配对跑一次。再看规则要不要加符号检验，例如非平局题上单侧 p ≤ 0.1，或者额外留余量。
      3. 速度。现在每轮 3 小时以上：元 agent 约 1 小时，隐藏集配对约 2 小时。可选办法：配对评测的并行度从 3 提到 5–6（64 核，内存足够）；或者让评测和下一轮的元 agent 重叠。后者会改变“每轮先看到上一轮结果”的结构，要谨慎。

42. **剪枝器 keep 规则加确认轮和符号检验；配对评测并行度从 3 提到 5**（2026-12-07 16:30）：
    - 校准结果（11:52，judge 341d51a52a6e）：种子剪枝器跟自己配对，隐藏 E 29/29、L 12/12 代价全部打平，代价噪声 sd = 0；耗时比的 sd 约 0.042。隐藏 E 上剪枝器 gm 0.560（2 题在截止时被杀），L 上 gm 0.762（5 题被杀）。用时：E 2.05 小时，L 1.45 小时。
    - 冒烟两轮（r001、r002，代码 236d671，learning_dry）：
      - 元 agent 每轮约 1 小时，tries 1，没有禁读命中，没有 problems。
      - r001：L 上 0.762→0.648，墙钟 550→388 s；隐藏集 4 赢 0 输 25 平，gm 0.942，se 0.036。
      - r002：L 上 0.762→0.527；隐藏集 8 赢 6 输 15 平，gm 0.902，se 0.057。
      - 两轮都被临时阈值挡下。
      - 冒烟只碰了剪枝器，学习和验证器两条路径没有在真实轮次里走过，只靠 dry-run 和单元测试覆盖。
    - 问题：r002 那类剪枝器（随时发布、截止预算、投机并行）的输出会随负载变化。对着一个确定的现任，它会靠运气赢或输几题。种子剪枝器噪声为 0 的校准不能直接套用。只看 t 检验的话，29 题里只要 4 题不平局、而且碰巧全都有利，就有约 6% 的概率误保留。
    - 做法（上层监督提醒的第 2 点）：
      - 第一轮配对之后，不平局的题再跑一次，两臂换先后。两轮结论一致才算赢或输，不一致记为 noisy；对数比取两轮的平均。
      - 判“更便宜”除了要求平均对数比超过 2 倍 se，还要求赢对输的单侧符号检验 p ≤ 0.05，例如 5:0 或 7:1。
      - 不平局的题本来就不多，确认轮大约多花 30–50% 的时间。
    - 验证：拿冒烟里最不确定的 r002 剪枝器，在隐藏 E 上跟它自己配对，带确认轮（`RUN/scripts/selfpair_r002_20261207.py`，汇总写到 `RUN/superopt/selfpair_r002_20261207/summary.json`）。预期新规则下不保留；结果出来后补到这里。
    - 速度（第 3 点）：配对评测的并行度从 3 提到 5（×6 workers；64 核，有内存等待）。评测不和下一轮元 agent 重叠，因为那样元 agent 就看不到上一轮的结果，这会改变“每轮开始时快照现任、本轮所有臂都跟它比”的结构（见 loop.py 文档）。代价是一天大约 7–8 轮。
    - 正式阈值：sd_log_cost 取 0（来自校准），sd_log_wall 取 0.042，k 2，sign_alpha 0.05。冻结时写进 `superopt_keep_rule.json`。

43. **R5 复审的处理，冻结前的最后一批改动**（2026-12-07 17:00–17:30，8778508 及之后；逐条见 REVIEW_LOG R5）：
    - 剪枝器不再有“更快”这条保留路径（R5-1/R5-8）。决定 37、42 里关于“更快”的部分作废。
    - 判定“不变差”和“更便宜”都按幅度设上限：任一任务不超过 ×1.05 / ×1.10，并且输不能多于赢。
    - 剪枝器和验证器副本的运行有 cgroup 上限（CPU 配额、内存、不用 swap）。
    - 隐藏评测有账本：同一组树在同一 judge 下不重新抽样；元 agent 可见的汇总去掉绝对耗时，并做了四舍五入。
    - 转录扫描加了正向探针（R5-7），held-out 模式按路径匹配（R5-11）。
    - 邻居规则覆盖模块级 `broadcast use`；输出新增 `by (compute)` / `integer_ring` 的按输入计（R5-10、R5-13）。
    - BRIEF、contract、verifier README 都同步成新规则。
    - **曲线上报告的剪枝器增益怎么算**（R5-3）：逐轮 gain 只作过程记录，有选择偏差（赢家诅咒）。阶段 2 结束时，用最终冠军对种子剪枝器在隐藏集上重新配对两次（新的时间窗口、新的抽样，不走账本）；阶段 4 的 held-out 再做一次。报告用这两个数。
    - **已接受的代价**（R5-5）：在 29 个隐藏任务里只改进 4 个以内的剪枝器，过不了符号检验，无论幅度多大都不会被保留。
    - **已知偏差**（R5-12）：两个私有 rlimit 种子贯穿整个研究，长期选择会偏向在这两个种子上碰巧便宜的写法。冻结时另留 2 个只用于最终报告的种子。
    - **冻结前用最终代码跑的验证组合**（`RUN/scripts/calib_final_20261207.py`，17:09 开跑，两路并行）：
      - s1：r002 剪枝器自配对，A、B 两次；
      - s2：验证器 null 副本两次，然后 r002 对种子重放、r001 对种子重放。
      - 汇总写到 `RUN/superopt/calib_final_20261207/*/`，结果出来后补到这里。

## DeepSeek 预算（$100，研究开始时 USD 余额 466.06）

**花费口径。** 实际花费以 USD 余额差为准；花费上限按"余额差"和"token 估算"中的较大者执行（余额更新有延迟）。token 估算用 DeepSeek 官方价格，分峰谷计价（决定 28）。校准后估算与余额差一致（$8.60 vs $8.72）。每个 episode 实际约 $0.22（谷时）/ $0.45（峰时）。默认只在谷时启动 episode。

| 用途 | episode 数 | 计划（实际 $） | 实际 |
|---|---|---|---|
| 阶段 0 冒烟、中止的基线 v1、R3 冒烟 | 5 + 10 | — | 5.17 |
| 基线 G0 第一批（15 个 episode，含 3 个 infra_error 作废） | 15 | — | 3.55 |
| 阶段 0 基线 G0（种子配置）：E30 × rep0 + screen12 × rep1（剩余约 30 个按峰时价） | 42 | 17 | 15.0（含第一批 3.55） |
| 学习循环（谷时，候选与现任同窗配对，决定 30）：筛选 12 对，过筛再确认 30 对 | 约 70 | 16；研究总花费到 $40 即停止学习评测 | |
| 阶段 3 四组：G2、G3 各 E30 × 2 rep；G1、G4 各 E30 × 1 rep（若校准后有余，补到 2 rep） | 180 | 40 | |
| 小模型迁移（API 上较小的模型是 `deepseek-flash`，2026-12-07 查得）：G2、G3 各 E30 × 1 | 60 | 5 | |
| held-out：H_e2e 10 题 × 2 rep × (G2、G3)，加 G4 × 1 rep | 50 | 12 | |
| 余量 | | 5 | |

**保护关键实验的顺序**：held-out 和 3 对 2 的钱最先留出。学习循环最先被砍：它的停止线放在 $40。G1、G4 如果只有 1 个 rep，涉及它们的结论只作描述，不作配对检验的结论（红线：不下单种子结论）。每笔都记在 `RUN/SPEND_LOG.tsv`。

## 关键文件

- `rsi/kernel/`：可信内核（元 agent 不能改）
  - `episode.py`：沙箱化的单个 episode，判定由 verify_proof 用原版 Verus 给出；
  - `batch.py`：代理计 token、花费上限、RAM 门槛；
  - `leak_test.py`：证明解题 agent 看不到人写证明；
  - `superopt_eval.py`：剪枝器评测，种子 1–2 复核；
  - `materials.py`：学习材料和泄露检查；
  - `learning_eval.py`：学习流程运行、配对筛选规则；
  - `meta.py`：元 agent 调用、退避、transcript 扫描；
  - `contract.md`：给元 agent 的固定契约。
- `rsi/loop.py`：薄编排，负责轮次、worktree、保留/回退、duel、记录、断点续跑。
- `rsi/seed_state/`：可变状态的初始版本，包括 superopt（e4 剪枝器）、solver/common、learning（空）、improver（PROCEDURE、BRIEF）。
- `rsi/catalog/CLASSIC_CATALOG.md`：经典思想目录，共 50 条，于 2026-12-07 冻结（提交 f50be4c，文件 sha256 前缀 002bb9ef7da28780）。
- `tests/test_proof_guard_regressions.py`：guard 回归测试，共 9 个；其中 4 个在旧 guard 上失败，新 guard 上全部通过。

## 阶段 0 结果

- **基线 G0**（种子配置 cfg_0db52f8e289e21c0，`RUN/baseline.json`，kernel_hash 865e70369775，2026-12-07 05:13–06:41 UTC）：
  - E30 × rep0 解出 16/30（53%）；screen12 rep0 5/12，rep1 2/12（rep1 全在峰时，见决定 30），两次结果相同的 9/12。
  - 42 个 episode 里 24 个用满 1200 秒；解出的 episode 墙钟中位数 667 秒，输入 token 中位数 223 万。
  - 链路（验证器副本）和原版 Verus 的判定：38 个一致，3 个没有调用，1 个没有原版结果；没有不一致。
  - 花费：G0 估算 $15.0（第一批 $3.55 含 3 个作废的 infra_error episode）；研究累计余额差 $20.35。
  - 验证器回放语料已从 G0 固定生成：`RUN/verifier/corpus_replay.json`，60 个文件。

- **种子剪枝器在 L 上的参考值**（`RUN/superopt/eval_954f6569c966bb21/summary.json`，guard 副本修好后，judge_hash 7a783799c882）：12 个可用 L 任务，rlimit 比人写证明的几何平均 0.771（中位数 1.0），5 题变得更便宜（0.30–0.86），6 题被接受，0 个失败，5 题在 900 秒截止时被杀；剪枝墙钟几何平均 481 秒；size 比 0.957。修好前（错误的旧 guard 副本）是 0.895，只有 2 题变便宜。

- **guard**
  - 修好了 requires 里 if/else、match 被误当成函数体的问题。
  - 修好了用字面量里的括号绕过检查的问题，覆盖 char、string、raw string 三种写法，每种都有反例测试。
  - 在上一轮 dev_v1 的 96 个最终候选上，新旧 guard 有 4 处判定不同：3 个 reconcile 由拒绝变为接受（旧版误判）；map_2m_page r0 由接受变为拒绝（`self.f = Ghost(..)` 这种 exec 赋值，本来就不该接受；该候选本身也没验证通过）。
- **守护进程**：现在保留警告；客户端被 SIGINT 取消后任务会被取消（日志里有 `cancelled`）；`/tmp` 映射到宿主目录。
- **事件流**：每个事件带 `_t`；验证调用由 wrapper 记录，并留存文件快照，供以后重放测验证器加速。
- **apply_patch**：可用，通过 codex 的 arg0 机制。
- **泄露测试**（`RUN/audit/leak_test.json`）：结果为 pass。
  - 在沙箱可见的整个文件系统上 grep 177 条人写证明特征行（取自 E、L 和 H_e2e 共 64 题），命中 0 条。
  - 同样的特征行在宿主上能命中 229 个文件（阳性对照）。
  - agent 命令无网络。
  - 探针路径上没有多余可见内容。
- **冒烟**：2/2 解出。
  - 第一个 116 s，0.66M 输入 token。
  - 第二个 577 s：模型时间 549 s，验证只有 19 s，第一次编辑出现在 467 s。

## 审核

见 `rsi/REVIEW_LOG.md`。R1（阶段 0 harness）发现 2 个阻断问题、8 个重要问题，处理见该文件。R2（简报核查）指出数字错误和遗漏，简报已改为 v1。R3（内核对抗）17 个阻断问题全部已修。R4（阶段 1 两个视角）发现 1 个阻断、8 个重要、4 个次要问题，处理见决定 31–40。

## 失败过的尝试

- 直接用整个 verified 文件当人写证明：通不过 verify_proof，已改为拼接。
- 用去注释的模板拼接：doc 注释被 lynette 视为改动，已改用原始文本。
