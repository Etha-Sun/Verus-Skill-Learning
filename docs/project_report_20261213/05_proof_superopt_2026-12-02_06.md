# 第 5 章　证明超优化（proof superoptimization）：12-02 至 12-06

> 本章是[项目完整汇报档案](README.md)的一部分。

本章覆盖 2026-12-02 到 2026-12-06 这一段，也就是 RSI 循环（12-07 起）开始之前，研究"怎么把人写的 Verus 证明变得验证更便宜"。12-07 起的 RSI 循环、CI/CD、trajectory 不在本章。

## 0. 先交代几件事

**时间线。** 这条线在仓库里的提交很集中：

| 日期 | 提交 | 内容 |
|---|---|---|
| 12-02 | `7f9e28b` | 研究历程总览文档 `docs/research_journey_20261202.html`（7 月到 12 月的动机、发现、计划、文献），是本章的起点说明 |
| 12-06 | `8d566dd` | 合并 `e877ce6`，建出分支 `feat/aggressive-speed-20261206` |
| 12-06 当天做完实验，提交时间戳为 12-07 00:18 | `3a5cee9`、`2404025`、`9d6c79c`、`b890a06` | 验证器延迟工具、无 LLM 规则流水线、端到端 exec 条件、本轮状态文档 |

12-03 到 12-05 在这条线上没有提交、没有运行目录，所以本章没有这三天的实验；本轮的运行目录文件时间戳全部落在 12-06（01:30 到 08:36，主机本地时间）。
来源：`git log`；运行目录 `$RUNS/aggressive-speed-20261206` 的文件时间戳。

**"经典思想对应分析"的范围要说清楚。** 本项目里"对应到经典思想"有两种对象，容易混：

- 12-06 这一轮实际做的"经典思想对应"，对象是**演化出来的证明**（LLM 把证明改写得更便宜，逐个改动对应到 premise selection、delta debugging、CEGAR 等），产物是 `verus-speed/CLASSIC_ATTRIBUTION_20261206.md` 和 `verus-speed/CLASSIC_IDEAS_20261206.md`，见第 3.4 节和第 3.5 节。
- 对象是**演化出来的 skill**（SkillOpt S1/S2、R1–R6 token skill、zero-ceremony-direct、local-contract-closure、batched-compiler-oracle），这些 skill 的实验结果存在，但都是 7–8 月的旧实验（见第 6 节，仅作背景）。**在 12-02 到 12-06 期间的仓库里没有找到把这些 skill 逐条对应到经典思想的分析文档。** 这件事后来被明确为 RSI 循环的一部分（该分支有 `rsi/catalog/CLASSIC_CATALOG.md` 和 `rsi/mapping.py`），归另一章，本章不展开。

**术语。**
- **rlimit**：Z3（SMT 求解器）的资源计数。Verus 验证一个函数时，求解器用掉多少"资源单位"，数值与机器负载无关，同一随机种子下是确定的。本章的"证明开销"一律指它，"0.493×"表示新证明的 rlimit 是人写证明的 49.3%。我们用"SMT 日志重放"得到精确值，因为 Verus 自带报告不准。
- **geomean**：几何平均，对比值取平均时用。
- **confirmed seeds 0–2**：结果必须在三个 Z3 随机种子上都通过验证才算数。
- **verify_proof**：我们自己写的"可信检查"脚本，用原版 Verus 复核，并检查有没有改规格、塞 `assume(false)` 之类作弊。
- **proof_guard**：只允许修改"证明部分"的守卫，防止改动函数的规格或可执行代码。
- **hide / reveal**：Verus 里让一个 spec 函数的定义在当前证明中不可见（opaque），需要时局部 reveal 回来。
- **spinoff_prover**：Verus 属性，把一个断言/引理单独送去一次独立的 SMT 查询（等于把验证条件拆开）。
- **常驻验证器（resident verifier）**：让 Verus 的 rust_verify 进程不退出，持续接收请求，省掉每次启动的固定开销。
- **dev / held-out**：dev 是可以反复看、调参的任务；held-out 是从不调参、只在最后评一次的任务。

**可复现范围。** 运行目录不在仓库里（仓库只提交代码和文档），写作 `$RUNS/<目录名>`。`RUN` 在本章指 `$RUNS/aggressive-speed-20261206`。

**花费。** 本轮只用 DeepSeek（经 Codex CLI 驱动），自己设的上限是 50 美元、到 40 停；实际余额 499.74 → 466.20，共 33.54 美元（烟测 0.22 + dev A/B 28.94 + held-out 4.38）。证明超优化的 e4、e15 不调用 LLM。
来源：`RUN/SPEND_LOG.tsv`；`verus-speed/STATE_20261206.md` 开头。

---

## 1. 本章总览

| 编号 | 实验 | 要回答的问题 | 一句话结果 |
|---|---|---|---|
| P0 | 11 月进化改写与卡片（本章起点） | LLM 进化能否让重证明更便宜；学到的文字卡片能否迁移 | 进化 0.424×（剪枝 0.730×）；进化卡片端到端 1.29×（p=0.16），经典思想卡片 0.94×（p=0.88），都没收益 |
| E1 | 验证器分阶段剖析 | 单次调用的时间花在哪 | 轻调用大头是固定开销，不是 SMT |
| E3 | lifetime 常驻子进程、prune 记忆化 | 去掉固定开销的两个想法 | 在常驻验证器之上没有可测收益（阴性） |
| E5 | trait-conflict 结果记忆化 | 同样的生成代码重复检查 | 每次轻调用约省 25 ms，0 判定差异 |
| E6 | 跨调用 SMT 查询缓存（估计） | 缓存能省多少 | 只省 2.3% 总墙钟（阴性） |
| E7 | Z3 预先 fork | 启动 Z3 是否贵 | 无收益（阴性） |
| E10 | stderr 哨兵 + 重叠 erase + 常驻 Z3 | 轻调用剩余时间 | 全部调用中位 0.563×，总和 0.714×，轻调用 261→82 ms，0 判定差异 |
| E11/E12 | 剩余时间剖析；prune 索引三个小优化 | 还剩什么 | 轻调用约 64–85 ms，下限是 rustc 前端 |
| E14 | 只验目标函数的增量检查 | 重调用能否靠少验函数变快 | 阴性 |
| E2 | hide/reveal 定义级前提选择 | 隐藏定义能否降证明开销 | 21 个 dev 重任务 0.66×（几何平均） |
| Oracle | unsat core 公理级裁剪 | 公理集合选择有无下限收益 | 1.04×，无收益 |
| E4/E13 | 不用 LLM 的规则流水线 e4 及经典变换归因 | 规则能做到多少、各算子贡献多少 | 21 个 dev 重任务 0.493×，hide 贡献 47% |
| E8 | 解完后自动优化器 | 能否给 agent 生成的证明白送一次瘦身 | 单例 0.56×，无 token 花费 |
| E15 | 先 LLM 演化再 e4 | 两者是否互补 | 12 个任务 0.276×，verify_proof 12/12 |
| E16/E17 | exec skill 端到端 A/B（dev + held-out） | 切片工具与快速验证能否让 agent 更省更成功 | 无收益（dev 30/48 对 27/48；held-out 6/10 对 5/10） |
| D | 12-07 对 dev 失败的诊断 | 为什么失败 | 39 个失败全是超时，49% 缺 Verus 专门知识 |
| L | 文献调研（12-06） | 新颖性边界 | Axolocl 是最大威胁；VeriSkill 已占"验证 skill 自演化" |

---

## 2. P0：本章的起点（11 月的进化改写与卡片，已完成）

这些实验是 11 月做的，但"文字卡片没有收益"这个结论是 12-06 一轮的出发点，所以在这里简要交代。

11 月 17–19 日的进化改写实验（12 个重任务上进化 0.424×，对比剪枝 0.730×；扩展剪枝 0.677×；进化卡片端到端 1.286×，p=0.16；经典思想卡片端到端 0.942×，p=0.88；单种子消融在多种子上大多不稳定）的完整做法和数字见第 3 章 A14 节。本章只沿用它的结论："LLM 演化能把证明变便宜，但从中学到的文字卡片不能迁移成端到端收益"，这是 12-06 一轮的出发点。

---

## 3. 12-06 一轮：证明开销（超优化）

### 3.1 经典方法对 LLM 进化的补位：为什么要做 e4

- **动机**：P0 显示文字 skill 不迁移，但"搜索"本身有效（进化 0.424×）。而进化的收益里，相当一部分是确定性的删除（删分支、删引理调用、删合取项），不需要 LLM。同时 12-06 先做了一个问题：是否能用经典的"前提选择"做出一个不用 LLM 的、可零成本复用的算子。本轮假设（按顺序测）：定义级前提选择（MePo/SInE 式，用 hide/reveal 实现）；固定验证器开销；仓库级单函数检查；用廉价非 LLM 算子加速进化；把优化器作为 agent 的工具。
- **来源**：`verus-speed/STATE_20261206.md`，"Largest levers"。

### 3.2 E2：hide/reveal 前提选择（`hide_search.py`）

- **做法**：对目标查询按"量词实例化次数"给 spec 函数排序，先给它们加 `hide(f);`，再用 delta debugging 在必要处 `reveal` 回来（"L 变体"：只在提到 f 的 assert 里 reveal 回来）。任务：**21 个 dev 重任务**（从人写证明出发；不含 held-out 的 10 个 e2e 重测试任务、test-20 和 4 个 fixture 重任务）。度量：区域精确 rlimit，人写证明 = 1.0；所有结果在种子 0–2 确认并通过 verify_proof。无 LLM、无 token 花费。事前预期 0.8–0.9×。
- **结果**：
  - 21 个任务几何平均 **0.66×**（好于预期）；
  - 最好：new_endpoint 0.279×（同任务 LLM 进化是 0.731×）、run_blocked 0.359×、block_running_set_trap_frame 0.319×；
  - 无收益：concurrent_trs、remove_helper7（只 hide 都是 1.000）；另有 4 个任务比值大于 0.9（原文数字，未列名；按 3.4 节表，只 hide 比值 > 0.9 的有 create_entry 0.915、inv_shootdown 0.942、new_container_with_endpoint 0.966）；
  - 在 12 个与进化重合的任务上，hide 0.62×，进化 0.424×，二者互补：hide 在 wf 风格的 OS 证明上强，进化在 NR 的 case 拆分上强。
- **proof_guard 修复**：守卫原先不认语句级的 hide/reveal，且遇到不带分号的 `by {}` 块会提前结束语句。修复后重跑作弊套件：漏判作弊 0；诚实证明被误拒数 35 → 34。
- **结论**：定义级的"可见性位置"控制是 Verus 证明里一个有效且完全无 LLM 的杠杆。
- **局限**：只在 dev 上；种子 0–2 只有 3 个，11 月的种子稳定性检查（见第 3 章 A14.6 节）已经看到有 NRKernel 的改写在 5 个种子里失败 2 个，所以"3 种子确认"强度偏弱；4 个任务比值 > 0.9。
- **来源**：`verus-speed/STATE_20261206.md`（E2、Guards）；`verus-speed/hide_search.py`；`RUN/e2_hide/v1/`、`RUN/guard_regression/`；`verus-speed/CLASSIC_IDEAS_20261206.md`。提交 `2404025`。

### 3.3 Oracle：unsat core 公理裁剪（`core_bound.py`）

- **动机**：Axolocl、Shake 一类工作的路线是按 SMT 的 unsat core 裁剪上下文。想知道"理想的公理级裁剪"能给多少，作为 hide 的下限对照。
- **做法**：只在 new_endpoint 的人写证明查询上，取最小化的 unsat core，仅保留 core 里的上下文断言，再求解一次。（样本量 1，是"上界"类探针。）
- **结果**：core 保留 1057 个上下文断言中的 239 个，重新求解开销 **1.04×**，没有收益。
- **结论**：开销来自"需要的定义被实例化到了无关的项上"，hide 有效是因为它改变的是定义在哪里可见（位置性的），而不是挑选一个公理子集。
- **局限**：只有一个任务；这是 oracle 探针，不是完整的 Axolocl 复现；相关工作调研里把"unsat-core 引导的 hide"列为必须补的基线（见 5.1），这个探针不能代替它。
- **来源**：`verus-speed/STATE_20261206.md`（Oracle）；`verus-speed/core_bound.py`。

### 3.4 E4：不用 LLM 的组合流水线与逐变换归因（E13）

- **做法**：`verus-speed/opt_pipeline.py`：hide + 剪枝（删 assert / assert-by、删 match 分支、删引理调用、删合取项）+ spinoff 拆分，按轮次迭代到不动点，每一步都用精确 rlimit 评估，MIN_GAIN 2%；每个最终结果重验 verify_proof。先在 run_blocked_thread 上做了一个试点（329 次评估、78 分钟，主机负载约 100，评估器是瓶颈）：0.286×（只 hide 是 0.359×），6 步（4 次删 assert、1 次删调用、1 次 hide）；spinoff 从没赢过。
- **规模**：21 个 dev 重任务，全部在种子 0–2 上确认，全部通过 proof_guard 与 verify_proof。无 LLM。
- **主结果**：

| 方法 | 21 个 dev 重任务的几何平均 |
|---|---|
| 仅 hide | 0.660× |
| **e4（hide + 剪枝 + spinoff）** | **0.493×** |

  在与进化重合的 12 个任务上：仅 hide 0.620×，e4 0.439×，LLM 进化 0.424×，每任务取 e4 与进化的较好者 0.306×；e4 在 9/12 个任务上更好，进化在 3/12 上更好。

- **逐任务表**（相对人写证明的 rlimit；粗体为 e4/进化中较好者；"-"表示该任务没有进化数据）：

| 任务 | 仅 hide | e4 | LLM 进化 | e4 主要贡献者（占 e4 对数收益） |
|---|---|---|---|---|
| new_endpoint | 0.279 | **0.128** | 0.731 | hide 75%，删 assert 14%，VC 拆分 12% |
| guarantee_condition_holds | 0.407 | **0.170** | 0.213 | 删分支 87%，删合取项 11% |
| run_blocked_thread | 0.359 | 0.286 | - | 删 assert 79%，hide 16% |
| garbage_collector_does_not_delete | 0.419 | **0.312** | 0.636 | hide 75%，删合取项 25% |
| block_running_set_trap_frame | 0.319 | 0.336 | - | hide 76%，删 assert 24% |
| new_thread | 0.552 | **0.341** | 0.433 | hide 55%，删 assert 45% |
| concurrent_trs_no_lock | 1.000 | 0.402 | **0.026** | 删 assert 100% |
| new_proc_with_endpoint_iommu | 0.812 | 0.453 | - | 删 assert 67%，删引理调用 19%，hide 14% |
| reconcile_only_interferes | 0.679 | 0.566 | **0.406** | hide 68%，删分支 19% |
| receive_pages | 0.772 | 0.575 | - | 删 assert 61%，hide 39% |
| send_delete_pod_req | 0.760 | **0.594** | 0.864 | hide 53%，删引理调用 35%，删合取项 13% |
| next_step_refines_hl_next_step | 0.662 | **0.608** | 0.898 | hide 83%，删 assert 17% |
| send_pages | 0.717 | **0.617** | 0.685 | hide 69%，删 assert 31% |
| send_create_pod_req | 0.704 | **0.648** | 0.705 | hide 81%，VC 拆分 19% |
| new_container_with_endpoint | 0.966 | 0.656 | - | hide 39%，删引理调用 38%，删 assert 22% |
| remove_helper7 | 1.000 | 0.664 | - | 删引理调用 100% |
| create_entry | 0.915 | 0.796 | - | hide 58%，删 assert 42% |
| after_delete_pod_step_to_done | 0.796 | **0.796** | 0.833 | hide 100% |
| inv_allocated_mem | 0.899 | 0.837 | **0.236** | hide 60%，删 assert 40% |
| create_iommu_table_entry | 0.843 | 0.843 | - | hide 100% |
| inv_shootdown | 0.942 | 0.942 | - | hide 100% |

- **各变换占 e4 总对数收益**：hide 47%，删 assert 29%，删分支 11%，删引理调用 7%，删合取项 4%，VC 拆分 2%。这是一条"贪心顺序依赖"的份额（每步的收益是在前面步骤之后的边际收益），不是独立效应。
- **对应的经典思想**：hide = opaque/reveal 与定义级前提选择（MePo、SInE、IronFleet）；删调用 = 前提裁剪；删 assert = delta debugging（Zeller）；删合取项 = 不变式/目标合取项裁剪；删分支 = case split 裁剪；spinoff = VC 拆分。
- **LLM 进化独有的东西**：进化的 3 个明显胜出（0.026×、0.236×、0.406×）共享一种 e4 没有的变换：把 step 关系的每个 case 抽成单独的、`requires` 很窄的引理（常配 `spinoff_prover`），在 case 里调用它；其中两个 NR 任务还把 `broadcast use` 换成了显式引理调用（显式实例化代替基于 trigger 的实例化）。e4 只删 `broadcast use` 会失败（log 里 ok=false），所以收益需要"显式调用"，不是单纯删除。guarantee 也有抽出的 spinoff 引理（消融里单独 0.257×），但 e4 的删分支（0.170×）更好。trigger 选择在 e4 里没有算子；进化的 diff 在 3 个任务上动了 `#[trigger]`，但收益都不在那里（OS 任务没有逐块消融，未验证）。
- **结论**：不用 LLM 的规则流水线在 21 个 dev 重任务上把证明开销降到人写证明的约一半；hide 是主要载体。LLM 进化的真正增量是"抽 case 引理 + 显式实例化"，e4 目前没有这个算子。
- **局限**：
  - 只在 dev 上，没碰 held-out；
  - 每个任务一次搜索，没有重复搜索；
  - 搜索墙钟受主机负载影响很大（试点评估期间负载约 100），评估器是瓶颈；
  - 进化一侧没有逐步的开销，所以"进化载体"是从 diff 里人工读出的（其中 8 个任务有逐块消融支撑，其余来自启发式）；
  - 表里每个任务"主要贡献者"的计数在两份文档里有出入：`CLASSIC_ATTRIBUTION_20261206.md` 的汇总文字写 "hide 是 14/21 个任务的主要载体，纯删除 5 个，删分支 1 个"（合计 20），按它自己表格数我得到 hide 15、删 assert 4、删分支 1、删引理调用 1（合计 21）；`CLASSIC_IDEAS_20261206.md` 里写剪枝族是 7/21 个任务的主要载体（表里是 6）。主结论（hide 是最大载体）不受影响，但具体计数以表格逐行数为准。
- **来源**：`verus-speed/CLASSIC_ATTRIBUTION_20261206.md`；原始表 `RUN/e4_pipeline/attribution_table.md`（已核对表末的汇总：几何平均 0.660 / 0.493，12 个共享任务 0.620 / 0.439 / 0.424 / 0.306，各变换占比一致）；`verus-speed/STATE_20261206.md`（E4、E13）；`verus-speed/opt_pipeline.py`、`verus-speed/classic_attribution.py`；运行目录 `RUN/e4_pipeline/v1`、`RUN/e4_pipeline/run_blocked_all`。提交 `2404025`（流水线）、`b890a06`（归因文档）。

### 3.5 经典思想总表（CLASSIC_IDEAS）

`verus-speed/CLASSIC_IDEAS_20261206.md` 把本轮用到、测过和缺失的经典方法列了一张表，按"有意引入"与"LLM 自发找到（emergent）"区分。与证明开销相关的行汇总如下，验证器延迟相关的行见第 4 章：

| 经典方法 | 本轮实现 | 来源（经典） | 引入/自发 | 结果 |
|---|---|---|---|---|
| 定义级前提选择 | `hide_search.py` | MePo、SInE | 引入 | 21 任务 0.66× |
| opaque / reveal | `hide(f)` + 局部 `reveal` | IronFleet、Dafny opaque | 引入 | 同上（该行已含在上一行） |
| CEGAR 精化可见性 | reveal 回来的 L 变体 | Clarke 等 2000 | 引入 | 在部分任务上胜出（具体数量"待统计"，原文未给） |
| unsat core 裁剪 | `core_bound.py` | core 引导的前提选择 | 引入（oracle） | new_endpoint 1.04×，无收益 |
| delta debugging | 删 assert / 调用 / 合取项 / 分支 | Zeller 2002 | 引入，进化中也自发出现 | e4 0.493× |
| VC 拆分 | `add_spinoff`；进化的"抽 case 引理" | Boogie、`spinoff_prover` | 引入；进化版自发 | 19/21 无收益；进化版给出 0.026×/0.236×/0.406× |
| 贪心局部搜索，以精确 rlimit 为回报 | 并行单步+贪心组合，MIN_GAIN 2% | 爬山 | 引入 | 见上 |
| 用 LLM 做程序进化 | OpenEvolve | FunSearch、AlphaEvolve | 自发算子 | 0.424×，e4 在 12 个任务上 0.439×，取优 0.306×，叠加 e4 后 0.276× |
| 程序切片 | 依赖锥切片 | Weiser 1981 | 未实现（计划中，当时只做了前一章的函数体桩切片） | – |

还有"增量编译"标成"未使用：请求 crate 的前端是下限"。
来源：`verus-speed/CLASSIC_IDEAS_20261206.md`。

### 3.6 E8：解完后自动优化器（`post_optimize.py`）

- **动机**：agent 写完证明后，harness 自动再跑一次剪枝器，零 LLM 成本地让证明更便宜。
- **做法**：以最终候选里的目标函数为区域，跑 opt_pipeline 的 hide + 剪枝，只在 verify_proof 通过时才采纳。试验对象是一个复制出来的 dev 基础 episode（block_running_thread_and_change_queue_state r4），样本量 1。
- **结果**：总 rlimit 27.6M → 15.5M（**0.56×**），一次 hide，64 次评估，122 s，0 token。
- **后续**：这个步骤被用在 E16/E17 的所有解出的证明上（见 3.9 节）。
- **局限**：单例测试；评估时间随任务而变。
- **来源**：`verus-speed/STATE_20261206.md`（E8）；`verus-speed/post_optimize.py`；`RUN/e8_post/test`。提交 `2404025`。

### 3.7 E15：先 LLM 演化、再 e4（组合）

- **动机**：演化提供"拆分"（抽引理、分 case、显式实例化），e4 提供"瘦身"（hide 与剪枝），载体不同，预期可叠加，几何平均低于逐任务取优的 0.306×。
- **做法**：12 个共享任务（上面 P0 里的 12 个），以每个任务最好的、已通过验证的进化证明为起点，跑 opt_pipeline（hide + prune + spinoff）。无 LLM。三个并行，总搜索约 22 分钟。种子 0–2 确认，守卫、verify_proof 检查。
- **结果**：

| 方法 | 12 个任务几何平均（相对人写证明） |
|---|---|
| LLM 进化 | 0.424× |
| e4 从人写证明出发 | 0.439× |
| 逐任务取两者较好者 | 0.306×（STATE 里 E15 条目另给出"e4 与 e4-on-evolution 取优 0.267×"，是另一组配对，未重复核实） |
| **进化 → e4** | **0.276×** |

  12/12 在种子 0–2 上确认，守卫错误 0，verify_proof 通过 12/12。最大的叠加：new_thread 0.160×（e4 0.341、进化 0.433；4 次 hide + 4 次删 assert + 1 次 spinoff）、new_endpoint 0.094×、reconcile 0.320×（进化 0.406，一次删 assert）、inv_allocated_mem 0.220×（进化 0.236，一次 hide）。concurrent_trs（进化已是 0.026×）和 create_pod_req 无额外收益。
  用运行目录里每个任务的搜索摘要（`search/summary.json` 的初始/最终 rlimit）和归因表里的人写证明 rlimit 重新算了一遍，12 个任务的几何平均约 0.279，与记录的 0.276 在人写 rlimit 取整误差之内。
- **结论**：两类变换互补；先让 LLM 提结构，再用规则剪掉剩余的定义与提示，是目前最好的证明开销结果。
- **局限**：只有 12 个任务，且都是 dev；"进化"一侧是 11 月的单次进化运行；12 个任务是按 rlimit 最大挑出来的，不代表一般证明；没有 held-out 评估；不同任务的进化起点来自不同运行，没有重复。
- **来源**：`verus-speed/STATE_20261206.md`（E15）；`verus-speed/CLASSIC_ATTRIBUTION_20261206.md`（Composition 一节）；`RUN/e15_evo_e4/<task>/search/summary.json`、`verify_proof.json`、`RUN/e15_evo_e4/run_all.log`。提交 `b890a06`。

### 3.8 E14：函数级增量检查（阴性）

- **动机**：agent 的 `run_verus` 每次重验约 40 个函数，只验目标函数应该大幅变快。
- **做法**：在 6 个解出的 dev 最终证明上，对比整份验证与只验目标（`--verify-root --verify-function`）。
- **结果**：shootdown 2.84 vs 2.48 s，create_entry 8.99 vs 8.55 s，run_blocked 3.25 vs 3.71 s（更慢）；另外 3 个任务因"选择器不唯一"无法比较（所以实际有数据的只有 3 个）。
- **结论**：重调用的开销是目标函数自己的查询，重验其余函数不是成本。
- **附带**：一个机械的"抽 case 引理"算子的适用面扫描——21 个 dev 人写证明里只有 2 个形状简单（对参数做尾部 `match`：next_step_refines、inv_allocated_mem）；AC 的 match 在 `assert forall .. by` 里面，OS 的证明没有 match。该算子没有实现。
- **局限**：样本只有 3 个可比任务。
- **来源**：`verus-speed/STATE_20261206.md`（E14）。

### 3.9 E16/E17：exec skill 端到端 A/B（dev 与 held-out，阴性）

- **动机**：agent 的工具输出里 64% 是 `sed -n` 范围读取、10% 是 Verus 输出、8% 是 grep（设计数据：61 个 dev e2e 基础 episode，中位输入 2.07M token/episode，98% 命中缓存）。想用"切片视图 + 常驻快速验证"代替读文件，预期成功率不变、token 约减半。
- **做法**：
  - 新增 `exec` 条件（`scripts/proof_time/e2e_codex.py`，skill 文本 `scripts/proof_time/skills/exec_tools.md`）：`outline` / `show` / `deps` 三个带行号的切片视图（`verus-speed/agent_tools.py`），经宿主侧常驻守护进程跑 `run_verus`（`verus-speed/verify_daemon.py`，快速构建，带 lifetime 记忆化，丢弃警告），episode 结束后自动跑 `post_optimize`；
  - 模型：DeepSeek V4 Pro，经 Codex CLI，预算 1200 s，沙箱隐藏用户主目录；
  - **dev**：16 个 dev 任务 × {base, exec} × 3 次重复 = 96 个 episode；
  - **held-out**：10 个 e2e 重测试任务（7 OS、3 NR）× {base, exec} × 1 次重复 = 20 个 episode。这是这一轮里唯一一次 held-out 评估，预算只够一次重复。token 用 `usage_proxy.py` 统计，覆盖所有 episode，包括超时的。
  - 对照：base（同一 harness，无工具无 skill）。度量：解出数、输入 token、验证调用数、actor 墙钟、解出证明的精确 rlimit。
- **结果（dev）**：

| 条件 | episode | 解出 | 超时 | 完成 episode 输入 token 中位(M) | 每个解出的输入(M) | actor 墙钟中位(s) | 解出证明 rlimit 几何平均(M) | 优化后(M) |
|---|---|---|---|---|---|---|---|---|
| base | 48 | 30 (62%) | 20 | 3.00 | 3.07 | 977 | 10.83 | 7.27 |
| exec | 48 | 27 (56%) | 23 | 2.51 | 2.89 | 1129 | 14.28 | 8.72 |

  逐任务解出数：平手 10 个，base 更好 4 个，exec 更好 2 个（block_running_change_queue 2/3 对 0/3 等）。exec 的 agent 平均调用切片视图 8 次（36k 字符），但仍用 sed 读文件（21 对 23 次读，75k 对 119k 字符）；每个 episode 的工具输出总量没变（187k 对 180k 字符）。"sed 不超过 40 行"的软规则没有改变读取行为——视图是在读取之上加的，没有替换。
  token 只对在预算内结束的 episode 有记录（Codex 的限制）。
  在两个条件都解出的 11 个任务上配对：base 13.06M → 8.75M（0.670×），exec 14.22M → 8.66M（0.609×），即**无 LLM 的 post 步骤**对两个条件都是约 0.6–0.7×，而且 57 个解出的证明在优化后全部仍通过 verify_proof。
- **结果（held-out）**：

| 条件 | episode | 解出 | 超时 | 总输入 token(M) | 每个解出的输入(M) | actor 墙钟中位(s) | rlimit 几何平均(M)（n） | 优化后(M) |
|---|---|---|---|---|---|---|---|---|
| base | 10 | 6 | 4 | 34.0 | 5.67 | 412 | 5.20（6） | 4.62（0.889×） |
| exec | 10 | 5 | 5 | 34.9 | 6.97 | 827 | 4.43（5） | 2.50（0.564×） |

  9 个任务平手，base 多解出 pass_endpoint。两边都解出的 5 个任务上 exec 用 6.4M、base 7.6M 输入 token（0.84×，n=5，一次重复，不显著）。11/11 个解出的证明优化后仍过 verify_proof；其中 5 个证明没有被接受的步骤（保持不变）。
  花费：dev 28.94 美元，held-out 4.38 美元。
- **结论**：exec skill 没有收益，dev 与 held-out 一致。起作用的是 harness 自动执行的、无 LLM 的 post-optimizer，不是文字 skill 或切片工具。
- **局限（重要）**：
  - dev 每组 48 次运行、基线约 60%，小于约 15 个百分点的差异测不出来；held-out 每组只有 1 次重复，只有 10 个任务；
  - 6 个 exec r0 episode 被作废并重跑：中途重建了快速 Verus 树，让守护进程里加载的 vstd 失效（base 条件不受影响，最终判定是宿主侧新跑的 Verus）；
  - **12-07 的诊断发现这个 A/B 本身有有效性问题**：exec 守护进程带了 `--drop-warnings`，把 Verus 警告全部过滤了（其中"assert forall 里用 implies"这条警告 exec 输出 0/759 条出现，base 输出有 11 条）；证明守卫会误判正确证明且能被绕过；守护进程不取消被放弃的任务；验证调用计数不准。所以 exec skill 的负结果在这些问题修好之前不能当作结论。这些问题在 12-07 的 RSI 阶段 0 里修了，不属于本章；
  - 这轮 exec 没有同时测"读文件被替换"的版本，下一步写的是"工作区只给大纲，完整文本只能经 show/deps 看"，没有做。
- **来源**：`verus-speed/STATE_20261206.md`（E9、E16、E17）；`RUN/e9_skill/dev_v1_summary.md`、`RUN/e9_skill/heldout_v1_summary.md`（已逐行核对表）、`RUN/e9_skill/dev_v1_invalid/README.md`、`RUN/SPEND_LOG.tsv`；代码 `scripts/proof_time/e2e_codex.py`、`scripts/proof_time/skills/exec_tools.md`、`verus-speed/agent_tools.py`、`verus-speed/verify_daemon.py`、`verus-speed/usage_proxy.py`、`verus-speed/e2e_ab_summary.py`。提交 `9d6c79c`。

### 3.10 12-07：对 dev 失败的诊断（"49% 是知识缺口"）

- **动机**：E16 里 exec 没收益，要弄清楚 agent 到底为什么失败，文字 skill 的上限有多高。
- **做法**：只读分析 `e9_skill/dev_v1` 中 **39 个失败 episode**（base 18、exec 21），分三组由子 agent 逐条判定主因；未运行 Verus，未看 held-out。耗时占比没法精确测量（codex_events 没有时间戳），只能按调用次数和文件修改时间粗估。
- **结果**：

| 主因 | 数量 | 占比 | base | exec |
|---|---|---|---|---|
| knowledge_gap（缺 Verus 专门知识，一句提示能补上） | 19 | 49% | 7 | 12 |
| process_inefficiency（读文件、在草稿上反复试、迟迟不动手） | 13 | 33% | 7 | 6 |
| deep_reasoning（需要真正的证明洞见） | 4 | 10% | 2 | 2 |
| harness_problem | 1 | – | 1 | 0 |
| noncompliance | 1 | – | 1 | 0 |
| verifier_latency | 1 | – | 0 | 1 |
| prover_limitation | 0 | – | 0 | 0 |

  39 个全是 20 分钟超时。知识缺口加流程低效共 32/39（82%）。
  最常见的知识缺口（括号内为影响的 episode 数）：`assert forall |x| A implies B by {..}` 才会在块内假设 A、写成 `==>` 不会（约 8）；Anvil 时序证明骨架（约 12）；ghost 字段更新写法（约 6）；reveal 引理只对调用时的状态生效（约 5，block_running 的成败只差这一点）；先复用文件里已有的引理、`broadcast proof fn` 需要 `broadcast use`（约 9）；杂项语法。
  成功与失败的差别：成功的 run 更早动手、一步一步编译、写 36–67 行最小骨架让 Z3 自动完成（GC 任务）；失败的有的一行不改，有的写了约 306 行手工证明。NR 上成功和失败用同一策略，成功的在 1137 s 与 1133 s 完成，几乎踩着时限。
- **结论**：失败主要是缺具体的 Verus 知识和流程低效，不是证明器能力或验证器速度；文字 skill 的空间比之前估计的大，但要写的是具体用法和证明骨架，不是抽象的经典思想。
- **局限**：
  - 判定是子 agent 做的，没有人工复核，一个 episode 只归一个主因；
  - 诊断依据的 A/B 本身有第 3.9 节列的有效性问题（例如 exec 条件看不到警告，所以 exec 的 12 个知识缺口里有一部分是 harness 造成的）；
  - 39 个"全部超时"，但 E16 汇总里的超时数是 20 + 23 = 43；两者差 4，源文件里没有找到原因（推测是有些超时 episode 最终仍有已验证的证明，**未确认**）。
  - 这个诊断是在 12-07 做的，本章仅因它回答了 12-06 实验的疑问而收录；该结果之后如何被用于叙事（"基础 Verus 语法属于共享基础设施、不是研究主张"）属于下一阶段，不在此展开。
- **来源**：`diag_e9_dev_failures_20261207/SUMMARY.md`（仓库外的分析目录，内含 `BRIEF.md`、`out_group{1,2,3}.jsonl`）；`RSI_EXPERIENCE_NOTES_20261206.md` 的 F 节；数据 `RUN/e9_skill/dev_v1`。

---

## 4. 12-06 一轮：验证器延迟（resident verifier 之后的又一轮）

本节与"证明开销"并列：证明开销是"证明本身要多少 SMT 工作"，验证器延迟是"每次调用 Verus 要花多少固定时间"。agent 的总开销大致是"验证秒数 × LLM token"。分两类文件：轻文件（约 68%）SMT 只占 5%，剩下都是固定开销；重文件（约 10%）SMT 占 89%。

在 12-06 之前已有的基线：常驻验证器（`rust_verify --internal-serve`）轻调用与失败调用约 0.5×；370 个真实 agent 过程回放 0.50×，加精确缓存 0.34×（均出自前一阶段，README 第 9 节）。本轮想继续压固定开销。

**统一的对比方法**："episode 回放 A/B"：取真实 agent 的验证调用记录，在每个 episode 内按序重放（每个 episode 一个新进程），多条"臂"（原生 Verus、常驻、各种优化组合）配对比较；同时比较判定（通过/失败）和诊断输出，记作"verdict/diag mismatch"。统计：配对比值的中位数和总和。每个计时都要记负载和可用内存。

### 4.1 E1：分阶段剖析

- **做法**：383 个已记录的 LLM 调用（c8 并发），原生 vs 常驻。再用带细粒度计时器的拷贝（环境变量 `VERUS_FINE_TIMING`）剖析一个轻文件。
- **结果**：原生中位 0.310 s，常驻 0.227 s，0 判定差异。一个 93 行轻文件（原生总 250 ms）：vstd 导入 100、lifetime 28（子进程 rustc）、AIR+SMT 40（AIR 17、SMT 8）、rustc 前端约 45、其余约 30。细分：rustc parse/expand 17 ms，hir+rust_to_vir 18，对合并后的 vstd+用户 crate 做 prune 27（对整个 vstd 建索引；遍历仅 2），trait-conflict 检查 33（每次调用 spawn 一个子 rust_verify），verify 桶 42，其余约 10。不用 rustc 增量编译的下限约 55–60 ms（约 0.19×）。
- **结论**：单靠去掉固定开销到不了 1/10（预期如此，要如实报告）。
- **来源**：`verus-speed/STATE_20261206.md`（E1）；`RUN/e1_profile/profile_c8.jsonl`；工具 `verus-speed/phase_profile.py`、`verus-speed/fine_profile.py`。提交 `3a5cee9`。

### 4.2 E3：lifetime 常驻子进程与 prune 记忆化（阴性）

- **做法**：在快速拷贝里加两个默认关闭的开关：`VERUS_LIFETIME_SERVER`（常驻 lifetime 子进程，失败回退）和 `VERUS_PRUNE_MEMO`（按 Arc 指针对导入项的 broadcast-trigger/trait-impl 索引做记忆化）。383 个调用 × 4 条臂。
- **结果**：判定与诊断差异在所有臂都是 0（每条臂 113 个通过）。
  - 第一次计时（`ab_v1_idle_c4`）在主机负载 75–105 和内存压力下做，**作废**（IO 等待；常驻反而比 fast_lt 快，与空闲时的细计时矛盾）；
  - 安静重跑（`ab_v2_quiet_c4`，负载 5–11，可用内存 ≥ 219 GB）：中位 原生 0.301、常驻 0.217（配对 0.76×）、fast_lt 0.214、fast_lt_memo 0.219。lifetime server 与 prune memo 相对常驻**没有收益**（配对 −0.7 ms 和 +2.4 ms）。原因：trait-conflict 检查 29 ms 无论有没有 server 都一样，成本是子 rustc 编译生成代码，不是进程启动（我早先"15–20 ms 启动"的估计错了）；prune 的索引在常驻进程里不是成本。
- **来源**：`verus-speed/STATE_20261206.md`（E3）；`RUN/e3_verifier/ab_lt_loaded.jsonl`、`ab_v1_idle_c4.jsonl`、`ab_v2_quiet_c4.jsonl`。

### 4.3 E5：trait-conflict 结果记忆化

- **动机/预期**：在全部 2943 个调用里生成代码只有 42 种不同文本；同一 episode 内 2282 个调用中 1907 个重复之前见过的文本。预期每个轻调用约省 25 ms，0 差异。
- **做法**：`VERUS_LIFETIME_MEMO`，按生成代码文本记忆。40 个 episode 回放，每个 episode 新进程，4 条臂（`ep_memo_c4`，负载 8–9）。
- **结果**：配对相对常驻 −25.5 ms（均值 −21.4）；轻调用（252 个）中位 原生 0.264 / 常驻 0.155 / memo 0.128 s；全部调用中位 0.290 / 0.196 / 0.168 s（memo 为原生的 0.58×）；0 判定差异、0 诊断差异；server 叠加在 memo 上没有额外收益。符合预期。
- **来源**：`verus-speed/STATE_20261206.md`（E5）；`RUN/e3_verifier/ep_memo_c4.jsonl`；`verus-speed/episode_ab.py`。

### 4.4 E6：跨调用 SMT 查询缓存（估计；阴性）

- **做法**：`query_cache_estimate.py`。键 = 模块上下文命令的多重集（规范化）+ 该函数的查询块。Verus 按哈希表顺序输出声明，所以原始文本键跨运行永远对不上；规范化键在三次运行里稳定，只在被改的函数处变化。在全部 2943 个调用上估计。
- **结果**：2279/5309 个函数查询命中同一 episode 里更早的相同键，但命中的是便宜的：省 72 s / 929 s 的 SMT 时间（7.7%），占总墙钟 2.3%。
- **结论**：被编辑函数的查询每次都变，所以查询缓存不是 LLM 循环的杠杆（对重复验证不变辅助引理的搜索循环仍有用）。
- **局限**：这是"估计"，不是实现后的实测。
- **来源**：`verus-speed/STATE_20261206.md`（E6）；`RUN/e6_qcache/`。

### 4.5 E7：剩余轻调用时间与 Z3 预先 fork（阴性）

- 常驻 + memo 后一个 93 行文件约 137 ms：rustc parse/expand 12、rust_to_vir 10、对合并 vstd 的 prune 约 21、erasure/hir 约 7、verify 桶 30、对 erase 后的 exec 代码做第二遍 rustc 借用检查 14、其余约 20。Z3：启动 2.8 ms，处理 68 KB 上下文（prelude + 裁剪后的 vstd）27 ms，查询 0.4 ms。
- `VERUS_Z3_PREFORK` 无收益（桶 32.8 → 36.7 ms）：启动不是成本，上下文处理才是。真正的杠杆是常驻 Z3 保留共享上下文（push/pop），但需要先让声明顺序确定。样本：1 个文件 × 16 次调用 × 2。
- **来源**：`verus-speed/STATE_20261206.md`（E7）；`verus-speed/CLASSIC_IDEAS_20261206.md`。

### 4.6 E10：三个修复（哨兵、重叠 erase、常驻 Z3）

- **做法**（均为默认关闭的开关，在 dev 树 `verus-src-bb1f342-dev` 里）：
  1. 客户端假象：`verus_serve` 在每次回复后固定等 20 ms 读 stderr，是此前所有常驻数字里都包含的假象；改成服务端写一个哨兵（`err_sentinel`）；
  2. `VERUS_OVERLAP_ERASE`：对 erase 后代码的第二遍 rustc 作为推测性子进程在 SMT 前启动，SMT 后 join，判定仍等它；验证失败时杀掉；
  3. `VERUS_RESIDENT_Z3`：按 level-0 上下文命令多重集为键保留 Z3 进程，命中时只发查询 + push/pop；出错或有额外 level-0 命令的进程关闭不复用。
  预期：哨兵 −20 ms，重叠 −14 ms（仅通过的调用），常驻 Z3 −20 ms，各 0 差异。
- **A/B v3**（`ep_v3_c4`，60 个 episode，539 个调用 × 5 条臂，并发 4，负载 3.1–5.7，可用内存 ≥ 212 GB）：每条臂 0 判定差异、0 诊断差异（每条臂 156 个通过）。

| 臂 | 中位 (ms) | 总和 (s) |
|---|---|---|
| 原生 | 308 | 301.0 |
| 常驻 | 255 | 254.0 |
| 哨兵 + memo | 216 | 230.8 |
| + overlap | 203 | 224.8 |
| + overlap + Z3 | 200 | 214.8 |

  三项全开相对原生：配对中位比 **0.563**，总和 **0.714**；轻调用（原生 < 0.4 s，316 个）261 → 82 ms（中位比 0.420）；重调用（≥ 1 s，86 个）0.833。消融（配对中位 / 总和）：重叠在通过的调用上 0.881 / 0.868，在失败的调用上 1.014 / 1.009（推测子进程被浪费）；常驻 Z3 总体 0.967 / 0.955，通过的调用 0.891。哨兵：抽查 126.6 → 106.3 ms。
- **结论**：每次调用的固定开销被压低了，但总耗时仍由重调用的 SMT 主导，所有调用总和只到 0.714×；重调用 0.970（常驻 Z3 对它们没用，它们的成本是求解）。
- **局限**：回放是对"已记录的 agent 调用"的离线重放，不是端到端；样本来自 60 个 episode；计时受主机负载影响（负载已记录）。
- **来源**：`verus-speed/STATE_20261206.md`（E10）；`RUN/e3_verifier/ep_v3_c4.log`（已核对表中的中位数、总和、0/0 差异）、`ep_v3_c4.jsonl`；代码在 `verus-speed/verus_serve.py`、`verus-speed/ab_bench.py`、`verus-speed/episode_ab.py`；Verus 改动本身的补丁 `verus-speed/patches/verus-dev-bb1f342-E3-E12.patch`（提交 `8e80d27`，只在分支 `feat/proof-superopt-rsi-20261207` 上）。提交 `3a5cee9`。

### 4.7 E11/E12：还剩什么与 prune 索引三个小优化

- **E11**（30 个轻调用，热态，三项全开）：墙钟 93 ms，各标记之和等于墙钟（没有未计入的时间）。rustc 前端到 analysis 16 ms，rust_to_vir 10，prune 20–22，hir_check 3.4，erasure setup 2.7，SMT 中位 < 1 ms。prune 在每次调用的每个 bucket 里对约 1 万个 vstd 项重建索引。
- **E12**：
  - `VERUS_PRUNE_MEMO`（逐项记忆化）：prune 22.0 → 18.9 ms（先前"无收益"是负载 75–105 下的假象）；
  - `VERUS_PRUNE_FXHASH`（prune 的 map/set 用 FxHash 代替 SipHash）：prune 19.8 → 15.5 ms，墙钟 92 → 83 ms（30 个调用，负载 5–7）；
  - `VERUS_PRUNE_LOCALSKIP`（精确：根都在本地时导入项跳过根哈希查找）：reveal_scan 2.0 → 0.2 ms，函数循环 1.7 → 0.3 ms。
  - A/B v4（420 个调用 × 4 臂，种子 20261207，负载 6.7–10 且同时有 18 个 Codex agent 在跑）：0 判定、0 诊断差异；配对中位 pmemo 0.997（轻 0.986），+fx 0.968（轻 0.963）；整套对原生全部 0.563，轻调用 262 → 85 ms（0.383）。A/B v5（334 个调用 × 3 臂，种子 20261208）：0/0 差异；+localskip 配对 0.985（轻 0.983）；这个较轻的样本整体中位 273 → 105 ms（0.38×），轻调用 250 → 64 ms。prune 总计 22 → 约 14 ms。
  - 没做：持久化 vstd prune 索引（需要分层的 Ctxt；预计再省约 10 ms，约一个轻调用的 10%）。
- **结论**：轻调用降到约 64–85 ms，下限是 rustc 前端（约 26 ms）；每一项都是小增益，叠起来是十几个百分点。
- **局限**：A/B v4 在 18 个 Codex agent 同时运行的负载下测量，数值受噪声影响；v4、v5 的"种子"是回放样本的随机抽样种子。
- **来源**：`verus-speed/STATE_20261206.md`（E11、E12）；`RUN/e3_verifier/fine_light_*.jsonl`、`ep_v4_c4.jsonl`、`ep_v5_c4.jsonl`；`verus-speed/fine_profile.py`。

### 4.8 验证器延迟小结

| 项目 | 结果 | 证据强度 |
|---|---|---|
| 常驻 + 哨兵 + memo + overlap + 常驻 Z3 | 全部调用中位 0.563×，总和 0.714×；轻调用 261→82 ms；重调用 0.833×；0 判定/诊断差异 | 60 个 episode / 539 个调用的回放；负载低且已记录 |
| lifetime server | 无收益 | 安静重跑 |
| prune memo / FxHash / localskip | 各 0.97–0.99×（小，噪声边缘） | 各 330–420 个调用 |
| 查询缓存 | 估计省 2.3% 墙钟 | 估计，非实测 |
| Z3 预先 fork | 无收益 | 1 个文件 |
| 只验目标函数 | 重调用无收益 | 3 个可比任务 |

---

## 5. 文献调研（12-06）

12-06 当天写的两份文档，不是实验，但决定了论文定位与基线：

### 5.1 `RELATED_WORK_proof_superopt_20261206.md`

- 没人用过"proof superoptimization"这个说法，但各组成部分都有工作，**新颖性比原先想的窄**。
- **最大威胁：Axolocl（CAV 2025）**：已做"从一次成功验证出发自动降低 SMT 证明成本"，在 Boogie 层（Dafny/Viper）对慢文件 100–1000× 加速。我们与它的差别：它是 Boogie IR 层、不是人可读源码；没支持 Verus；无 LLM；只做公理局部化。
- 对方自己写的两个空白：把证明局部化接到源码级验证器（点名 Dafny/Verus 的 assert-by）；Verus 团队"Tunable Automation"（FMCAD 2026）里自动调节 automation level 是 future work。
- 必须补的基线：**unsat-core 引导的 hide**（Verus 已能报告用到的 broadcast 事实）、Tunable Automation 的线性扫描删 assert、Axolocl 的简化版移植。本章的 core_bound 探针只覆盖了第一个的 oracle 版本（1 个任务），**这些基线没有在本章完整做完**。
- 其他分组：Shake、Mariposa/Cazamariposas（SMT 不稳定性）、Laurel（Dafny 删 assertion）、ImProver/ProofOptimizer/ImProver 2/Lean Refactor（Lean 里 LLM 优化证明，Lean Refactor 称编译时间最多降 60%）、Souper→Hydra→LPG 和 LLM2Ltac（"LLM 找到优化→提炼成确定性规则"，在 SMT 验证器上没人做过）、AXLE/Kimina（验证服务化）。
- skill 学习文献：ACE、GEPA、EvoSkill、SkillForge、**VeriSkill（arXiv 2607.27733）**。VeriSkill 做的是把 C 程序翻译成可验证的 Dafny/Frama-C/VeriFast，自演化验证 skill，PASS 率比无 skill 高 17.6–51.3 个百分点，花费约 1.5 万美元 API；声称"第一个程序验证 skill 自演化框架"。**我们因此不能再声称"首个验证 skill 自演化"**；区分点是它把"证明器能力不足"当噪声丢弃，只测成功率，不测 token、验证时间或证明开销。
- 负面证据：SkillsBench（人工整理的 skill +16.2pp，模型自写的 skill −1.3pp；被审计的 12 条轨迹中 10 条没读生成的 skill）；"When Skills Don't Help"（强工具反馈时自蒸馏 skill 基本冗余）。
- 论文能声称的点（文档给的）：源码级、人可读的证明成本优化，用在 Verus 上；自动调节 automation；LLM 搜索 + 规则提炼；便宜证明是否更稳定（Mariposa 方法）。
- **局限**：这些文献内容是调研时读摘要/全文得到的，多数条目这里没有重新核对（它们的 arXiv 编号与结论按文档原样转述，真实性**未确认**）。

### 5.2 `RSI_EXPERIENCE_NOTES_20261206.md`

写给之后自我迭代 agent 的经验笔记（12-06 23:51 之后、12-07 00:03）：A 节列出本章已测结果（0.493×，0.276×，文字卡片无收益，exec skill 无收益，验证器 0.714×，单种子消融高估小效应，48 次运行测不出小于约 15 个百分点的差异）；B 节是超优化的经验（STOKE 的快筛+慢验、C-Reduce 的"删除与变换交替"、HDD、Souper→Hydra、Sledgehammer+MaSh 学习最小化后的证明）；E 节是可信边界（原版 Verus 内核和 Z3、被验证函数的规格、held-out、cheat_eval 与 verify_proof 不能被演化）。F 节是 12-07 的失败诊断。
来源：`RSI_EXPERIENCE_NOTES_20261206.md`。

---

## 6. 背景：演化出来的 skill（7–8 月的实验）

SkillOpt S1/S2 四模型 test-20、自演化 token skill R1–R6、专门卡片（zero-ceremony-direct、local-contract-closure 等）都是 7–8 月的实验，数字见第 1 章 E13、E19–E23。结论是文字 skill 的证据历来很弱（单次 rollout，差 ±1–2 题）。把这些 skill 逐条对应到经典思想的分析，在 12-02 到 12-06 的仓库里没有找到；"改动对应经典思想"后来成为 RSI 循环的一部分，见第 6、7 章。

---

## 7. 本章结论

1. **证明开销可以大幅降低，而且大部分靠经典、无 LLM 的方法**：e4 在 21 个 dev 重任务上 0.493×（hide 0.660×）；先 LLM 演化再 e4 在 12 个任务上 0.276×，12/12 通过 verify_proof。LLM 在这里的独有贡献是"抽 case 引理 + 显式实例化"，e4 现在没有这个算子。
2. **文字 skill/cards 没有端到端收益**：evo cards 1.29×（更差，p=0.16），经典思想 cards 0.94×（p=0.88），exec skill（工具 + 文字）dev 30/48 对 27/48、held-out 6/10 对 5/10。但 exec 的负结果因 harness 问题不能当结论；证据强度只能说"没看到收益"。
3. **起作用的是 harness 自动执行的、无 LLM 的步骤**（post-optimizer：dev 上 base 0.67×、exec 0.61×；held-out 上 0.889×、0.564×；68 个解出的证明全部仍通过 verify_proof，即 dev 57 + held-out 11）。
4. **验证器延迟**：轻调用 261 → 82 ms，全部调用中位 0.563×，但总和只到 0.714×，因为重调用的 SMT 不变；几个"看起来有道理"的想法（lifetime server、Z3 预 fork、查询缓存、单函数增量）都是阴性。
5. **dev 失败诊断**：49% 缺 Verus 专门知识，82% 是知识或流程问题；因 harness 问题，该诊断的分布本身也要谨慎。
6. **新颖性边界**：不能声称首个自动降 SMT 证明成本（Axolocl）、也不能声称首个验证 skill 自演化（VeriSkill）。

## 8. 本章的总体局限

- 所有证明开销结果在 dev 任务上（只有 exec 的 e2e A/B 做了一次 held-out）；证明超优化 e4/e15 没做 held-out 评估。
- 任务集是"重任务"（人写证明 SMT > 2 s），不代表一般证明；12 个任务集中在 AC、NR、OS 三个项目。
- 3 个 Z3 种子的确认强度偏弱，11 月已看到 5 个种子里一个 NRKernel 改写失败 2 次。
- 主机负载很高（约 100）的时间段内测的墙钟不可靠，所以延迟的结论都用安静重跑，且每个计时记录了负载。
- 12-06 上午因为并行的 hide_search 与 A/B 任务和同机其他任务一起占内存，发生过三次全局 OOM（02:09、02:16、03:52），杀了同机其他用户的服务和两个推理作业；之后定规则：先查可用内存、保持 ≥ 30 GB 空闲、计时同时记录负载与内存。/tmp 下 211 个遗留的 CBMC 临时文件（104 GB）经用户同意后删除，可用内存 8 → 157 GB。
- 一份审计（460 个更早的 codex 事件文件）显示没有 agent episode 读过那个第二个用户主目录，所有已报告结果未被污染；仅有两次被中止的烟测启动暴露过（已删除、未报告）。
- 来源：`verus-speed/STATE_20261206.md`（Blockers、Audit）；`RUN/AUDIT_*.md`。

## 9. 产物位置

仓库相对路径（均在分支 `feat/aggressive-speed-20261206`，同时也在 `feat/proof-superopt-rsi-20261207` 的历史里）：

| 产物 | 路径 | 提交 |
|---|---|---|
| 本轮状态与实验日志 | `verus-speed/STATE_20261206.md` | `b890a06` |
| 逐任务经典变换归因 | `verus-speed/CLASSIC_ATTRIBUTION_20261206.md`、`verus-speed/classic_attribution.py` | `b890a06` |
| 经典思想总表 | `verus-speed/CLASSIC_IDEAS_20261206.md` | `b890a06` |
| 研究记忆更新 | `research_memory/CURRENT.md`（"Aggressive speed round"一节） | `b890a06` |
| 规则流水线 e4 | `verus-speed/hide_search.py`、`verus-speed/opt_pipeline.py`、`verus-speed/post_optimize.py` | `2404025` |
| 验证器延迟工具 | `verus-speed/verus_serve.py`、`ab_bench.py`、`episode_ab.py`、`phase_profile.py`、`fine_profile.py`、`query_cache_estimate.py`、`core_bound.py`、`fnspans/` | `3a5cee9` |
| exec 条件与 A/B | `scripts/proof_time/e2e_codex.py`、`scripts/proof_time/proof_guard.py`、`scripts/proof_time/skills/exec_tools.md`、`verus-speed/agent_tools.py`、`verify_daemon.py`、`usage_proxy.py`、`e2e_ab_summary.py` | `9d6c79c` |
| Verus 补丁（E3–E12，开关默认关闭） | `verus-speed/patches/verus-dev-bb1f342-E3-E12.patch` | `8e80d27`（仅 `feat/proof-superopt-rsi-20261207`） |
| 11 月进化与卡片 | `scripts/proof_time/evolve/`、`scripts/proof_time/skills/evo_cards.md`、`idea_cards.md`、`research_memory/projects/verus_self_evolving/experiments/20261109-001911-…/ENTRY.md`、`classic_smt_ideas_map.md` | `968deda`、`8fcad06`、`057535f` |
| 研究历程总览（12-02） | `docs/research_journey_20261202.html` | `7f9e28b` |
| 文献调研、经验笔记、失败诊断 | 仓库外：`RELATED_WORK_proof_superopt_20261206.md`、`RSI_EXPERIENCE_NOTES_20261206.md`、`diag_e9_dev_failures_20261207/` | 未入库 |

运行目录（只读，未入库）：`$RUNS/aggressive-speed-20261206/`，其中：`e1_profile`、`e2_hide`、`e3_verifier`、`e4_pipeline`、`e6_qcache`、`e8_post`、`e9_skill`、`e15_evo_e4`、`guard_regression`、`SPEND_LOG.tsv`、`AUDIT_*.md`；以及 `$RUNS/proof-time-study-20261106/`（11 月进化、卡片、e2e 重测试集）。

## 10. 本章没有确认的地方

- 12-03 至 12-05 是否有未提交的工作：仓库和运行目录里没有痕迹，**未确认**。
- 把 SkillOpt S1/S2、R1–R6、专门卡片对应到经典思想的分析：本时间段内未找到（见第 0 节、第 6 节）。
- 39 个诊断失败对 E16 汇总里 43 个超时的差额，来源里没有解释。
- CLASSIC_ATTRIBUTION 与 CLASSIC_IDEAS 对"主要载体"的计数有出入（14/5/1 对表格实数 15/4/1/1；7 对 6）。
- STATE 里 E15 段给出的"0.267×（e4 与 e4-on-evolution 取优）"没有在运行目录中核对原始文件。
- CLASSIC_IDEAS 里 CEGAR 的 L 变体"在多少任务上胜出"原文写的是"待统计"。
- 相关工作调研里的文献事实（论文编号、数字）未逐一核对原文。
- 没有 held-out 上的 e4 / e15 结果；所有 e4 的结果只在 dev 上。
