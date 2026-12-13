# 第 3 章　证明时间奖励信号（11-06 ~ 11-19）与 Verus 验证加速（11-22 ~ 12-01）

> 本章是[项目完整汇报档案](README.md)的一部分。

本章覆盖 2026-11-06 到 2026-12-01 的两条线：

- **A 线：证明时间（proof time）作为奖励信号**。11-06 提出，11-07 出阶段总结，11-09 转向"进化式重写"，实验一直做到 11-19。
- **B 线：Verus 验证加速（"AXLE for Verus" / verus-speed）**。11-22 开始，11-29 出论文判断报告，12-01 补 SeVerus 基线。

约定：

- `$RUNS` 表示本地的实验运行根目录（未提交进仓库）。A 线的输出在 `$RUNS/proof-time-study-20261106/`，B 线的输出在 `$RUNS/verus-speed-20261122/`。
- 来源路径均为仓库相对路径。下面几个路径会反复出现，用缩写：
  - **[P-EXP]** = `research_memory/projects/verus_self_evolving/experiments/20261106-160045-verus-proof-time-measurement-and-proof-speed-learning-study/ENTRY.md`
  - **[P-SUM]** = `research_memory/projects/verus_self_evolving/notes/20261107-135058-proof-time-as-metric-and-skill-learning-reward-stage-summary-report/ENTRY.md`
  - **[P-EVO]** = `research_memory/projects/verus_self_evolving/experiments/20261109-001911-evolutionary-proof-rewriting-on-heavy-tasks-for-cost-skill-learning-design/ENTRY.md`
  - **[P-MTG1]** = `research_memory/projects/verus_self_evolving/meetings/20261106-150340-proof-time-as-evaluation-metric-and-skill-learning-reward-meeting/ENTRY.md`
  - **[P-MTG2]** = `research_memory/projects/verus_self_evolving/meetings/20261109-001634-proof-time-progress-update-and-evolutionary-rewrite-direction-chat-with-*/ENTRY.md`
  - **[VS-README]** = 分支 `feat/verus-speed-20261123` 上的 `verus-speed/README.md`（下文写"第 N 节"指其中的编号小节）
  - **[VS-PLAN]** = 同分支 `verus-speed/RESEARCH_PLAN.md`
  - **[VS-DEC]** = 同分支 `verus-speed/PAPER_DECISION.md`
  - **[VS-AXLE]** = 同分支 `verus-speed/AXLE_FOR_VERUS.md`
  - **[VS-IDEA]** = 同分支 `idea-stage/IDEA_REPORT_20261122_verus_speed.md`
  - **[CUR]** = `research_memory/CURRENT.md`
- 本章统一用"导师"指代组里的指导老师，不写姓名。
- 术语第一次出现时给一句话解释。

先给几个全章通用的术语：

| 术语 | 一句话解释 |
|---|---|
| Verus | 给 Rust 程序写形式化证明的验证工具；它把证明义务交给 SMT 求解器 Z3。 |
| SMT / Z3 | 自动判定逻辑公式是否成立的求解器。Verus 验证时间的大头通常是 Z3 在跑。 |
| rlimit | Z3 的"资源计数"，一个确定的步数，不受机器忙闲影响。本章里"精确 rlimit"指自己重放 SMT 日志算出来的版本（见 A1）。 |
| QI | quantifier instantiation，量词实例化次数，Z3 里主要的开销来源之一。 |
| VeruSAGE-Bench | 849 个单文件 Verus 证明任务的基准，本章里的"人类证明"指它自带的参考证明。 |
| 轻 / 重任务 | 按 Z3 求解时间分：SMT < 0.2 s 为轻，≥ 2 s 为重（B 线口径，见 B3）。A 线里"重任务"指人类证明 SMT > 2 s 的 68 个任务。 |
| agent / Codex + DeepSeek | 实验里用 Codex CLI 当外壳、DeepSeek V4 Pro 当模型，在沙箱里从头写证明。 |
| 常驻验证器（resident / warm） | 让 Verus 的验证进程长期活着、连续处理很多请求，省掉每次启动的固定开销。对照组叫 cold（每个请求起一个新进程）。 |

---

# 第 A 部分：证明时间作为奖励信号（11-06 ~ 11-19）

## A0 背景与动机

- 11-06 组会上，导师提出：在 token 成本之外，把 Verus 证明（求解器）时间作为第二个成本维度，先当评测指标，再当技能学习的奖励信号。会议里提到的具体要求：对两组都通过的单元，把最终证明重复验证约 10 次取平均来比时间；考虑"证明课程"（用最少的总迭代证明时间到达成功的步骤顺序）；对比"同一节点分叉、一条证明时间长一条短"的轨迹来学上下文相关的技能。（来源：[P-MTG1]）
- 组会后决定研究"奖励信号"方向。问题被拆成四个：(1) 怎么可靠地度量证明开销；(2) 什么让 Verus 证明变贵；(3) 能省多少；(4) agent（DeepSeek V4 Pro）能不能学会写更便宜的证明。（来源：[P-SUM] "Question"）
- 11-07 用户重申目标仍是"可迁移的技能"。（来源：`docs/research_journey_20261202.html` 阶段二"动机"）

产物位置：代码在 `scripts/proof_time/`；提交 `49e4f7a`（2026-11-06，度量与技能研究）、`be2dce5`（11-07，同任务配对）、`ee2a2aa`（11-07，阶段总结）、`95c02de`（11-08，总结表格拆分）、`d0e82d8`（11-08，策略分组）、`968deda` 与 `8fcad06`（进化重写，提交日期 11-28，实验日期 11-17~11-19）、`057535f`（11-28，交接文档 `docs/agent_handoff.md`）。这些提交分布在 `feat/verus-speed-20261123`、`feat/skillopt-fork-packets-20260918` 等分支上（`968deda`/`8fcad06`/`057535f` 不在 verus-speed 分支上，在 `feat/skillopt-fork-packets-20260918` 等分支）。

## A1 实验：怎么可靠地度量证明开销

**动机**：开跑任何技能学习实验之前，需要一个可信的开销指标。

**做法**：
- 发现 Verus 0.2025.09.12 自带的每函数 `rlimit-count` 有问题：Z3 统计只在每个查询之前刷新，于是每个函数被记成"上一个查询"的开销，每个上下文的最后一个查询（包括每个 spinoff 函数）永远不被计。证据：11 个不同的 Unpack 证明全都报 2670；一个 142 s 的 AC 查询报 60,891，真实值 99,031,273。
- 替代方案 `scripts/proof_time/smt_replay.py`：用 `--log smt` 跑 Verus；去掉 Verus 自己的 `(get-info ...)`；在每个 `check-sat` 后插 `(get-info :all-statistics)`；在同一个 Z3 4.12.5 里重放；按 `;; Function-Def` 归属到函数。
- 第一版把统计块配错了位，修好后所有受影响的输出都重跑。基于滞后指标得到的结论（"LLM 证明是人类的 1.83 倍""同任务 30 倍差距"）已撤回，归档在 `$RUNS/proof-time-study-20261106/superseded_*`。

**结果**：

| 检查 | 数字 |
|---|---|
| 精确 rlimit 跨 2 个种子 | max/min 中位数 1.000，p90 1.004 |
| 墙钟时间跨 10 个种子 | 约 5% 波动；SMT 时间约 7%（p90 18%） |
| rlimit 与 Z3 时间的 log-log 相关（68 个重任务） | 0.86（已确认的变体内部 0.62） |
| rlimit 比 < 0.8 的 49 个变体，换成秒来确认 | 48/49 在所有种子上通过验证；SMT 时间比中位数 0.72，36/49 低于 0.8 倍 |

**结论**：用精确 rlimit（可加 QI）当指标，秒数只做确认。这是该线最扎实的结果。

**局限**：只在 Verus 0.2025.09.12 + Z3 4.12.5 上验证。机器是共享的，所以不用秒做主指标。

来源：[P-EXP] "Measurement method"；[P-SUM] §1。产物：`scripts/proof_time/smt_replay.py`；`$RUNS/proof-time-study-20261106/`（未提交）。

## A2 实验：全基准证明时间测量、人类 vs DeepSeek

**动机**：先看真实分布——证明时间到底在哪些任务上重要，LLM 写的证明是否系统性更慢。

**做法**：
- 全基准：849 个人类证明中测了 802 个，每个跑 3 次；47 个在本环境验不过。
- 人 vs DeepSeek：50 个 fixture 任务，目标函数加 LLM 新增的辅助函数，用精确 rlimit 比。

**结果**：

| 指标 | 数字 |
|---|---|
| 墙钟时间中位数 | 0.64 s；SMT 占墙钟中位 5% |
| SMT 超过 1 s 的任务占比 | 12%；超过 10 s 的 3% |
| 最重的任务 | AC 最高 142 s，OS 52 s，NR 36 s；AL/IR/NO/VE/ST 求解器很轻 |
| DeepSeek / 人类 几何平均 | 1.03；DeepSeek 最好的一个 0.94 |
| 分布 | 30% 的任务 LLM 慢 10% 以上，22% 快 10% 以上 |

**结论**：没有"LLM 证明系统性更慢"的现象。小任务上求解器时间是毫秒级，约占 agent 一个 episode 时间的 1%，所以小任务上证明时间不是有意义的优化目标。

**局限**：50 个 fixture 任务多为轻任务。

来源：[P-EXP] "Experiments and results" 1–2；[P-SUM] §2。

## A3 实验：同任务相关性、"坏习惯"扰动、已有优化的归因

**动机**：知道哪些写法会改变开销。

**做法**与**结果**：

1. **同任务内相关性**（358 个 DeepSeek 证明、52 个任务）：QI 与 rlimit 的秩相关 0.87，证明行数 0.56，assert 数 0.32。同任务不同证明之间差距小：max/min 中位数 1.125，只有 6% 的任务超过 2 倍。
2. **"加一个坏习惯"扰动**（130 个小证明）：
   - 复制 assert：+0 ~ 2%；
   - 模块级 `broadcast use` 4 个大 vstd 组：+0.3 ~ 1.5%；
   - 去掉显式 trigger：约一半证明直接验不过，其余 +0.3 ~ 3%；
   - 去掉 `assert by` 的作用域：约 0%。
3. **已有优化的归因**（来自 44 个有改善的配对里的 151 个单点编辑）：优化器配对的中位节省 1.4%，单个最好编辑解释每对约 99% 的节省；DeepSeek 的 83 个编辑里只有 3 个节省超过 5%；`let` 绑定没有节省，还让 6/10 次尝试验不过。有效的小任务编辑：删一个不需要的 `assert(eventually(q).satisfied_by(..))` 省 38%；用 `lemma_concat_associative` 替换 `assert_seqs_equal!` 省 31%；删不需要的 `assert forall` 省 5 ~ 8%。

**结论**：普通的"坏习惯"几乎不花钱（0 ~ 3%），小任务上可去除的成本很少。

来源：[P-EXP] 1–5 项。

## A4 实验：重任务的 QI 画像、单因素消融、秒数确认

**动机**：找出重证明的开销到底来自哪里，以及哪种改动省得最多。

**做法**：
- QI 画像：68 个 SMT > 2 s 的人类重证明。
- 单因素消融：每个变体只改一处，共 1,392 个变体，用精确 rlimit 测，超时 = 基线的 4 倍。
- 秒数确认：见 A1 末行。

**结果**：

| 项目 | 数字 |
|---|---|
| QI 来源 | 规格函数定义展开中位 42%；Verus prelude 公理 14%（整数边界 `u_inv`/`u_clip` 与 Option 装箱）；用户写的量词 7% |
| matching loop | 没有：最大单个量词份额中位 12%，没有超过 30% 的 |
| 一个 30 s 的 NR 任务 | Verus profiler 只看到 64 个用户层实例化 |
| 消融：某个单改动让成本降 > 10% 的任务 | 33/68；降 > 30% 的 13/68；每任务最佳中位数 0.895 |
| 单次删除 | 多数无影响：比值中位 1.000 |
| `del_assert` | 868 个变体中 748 个仍通过，85 个省 > 10%，109 个多花 > 10% |
| `add_spinoff_prover` | 8 个任务省 > 10%（最好 0.25），4 个多花 > 10% |
| 删 `assert by` / `assert forall` / `broadcast use` / `reveal` | 大多直接验不过 |
| 真实秒数例子 | 30.2 s → 10.8 s、32.9 s → 14.8 s（NR，删一个 `assert forall|s| pred(s,s) by {}`）；9.7 s → 3.8 s（AC，spinoff） |

机制（对删除前 10 名做 QI 画像确认）：断言一个不需要的大谓词（`wf()`、`next_step(..)`、结构体字段相等、大 `forall`）会产生一个证明义务，解掉它要展开定义、做 case split；删掉后定义 QI、prelude QI、decisions、added-eqs 都降 30 ~ 60%。

**结论**：最大的可避免开销来自"断言了一个不需要的大谓词"；`spinoff_prover`（让函数用独立的求解上下文）是第二个杠杆，但会拖慢小证明。

**局限**：这些省下的成本全是穷举删除找到的，不需要 LLM；ablation 只测了删除和 spinoff 两类动作。

来源：[P-EXP] 6–8 项；[P-SUM] §2。

## A5 实验：失败的证明要多久

**动机**：对应组会提到的"错误尝试也该快速反馈"。

**做法**：607 个已归档的 DeepSeek episode、约 3,800 次验证器调用。

**结果**：失败调用比同任务通过的调用快约 25%（比值中位 0.75）；在 SMT 之前就报错的调用中位 0.19 s；没有 rlimit 超限的失败；验证器时间占 episode 墙钟时间中位 1%（p90 3.6%）。重证明里去掉一个必要语句，常常是"超过 4 倍基线"而不是快速失败：`reveal` 删除 18/23、`assert by` 删除 25/208、总共 71/1,324 个变体。

**结论**：重证明缺关键事实时，求解器往往跑很久而不是快速报错。

**局限**：同一份 [P-EXP] 里别处写的是"1,392 个变体"，此处分母是 1,324，两者的差别原文没有解释（未确认原因）。

来源：[P-EXP] 第 9 项。

## A6 实验：DeepSeek 优化器与无 LLM 搜索后处理

**动机**：看"让 LLM 直接把证明改便宜"和"不用 LLM 的搜索"各能省多少。

**做法**：
- DeepSeek 优化器：训练集 33 个任务、4 轮、无卡片。
- 无 LLM 的搜索后处理（`speed_search.py`）：验证证明区域内每个单点改动，贪心地应用有益的，并在种子 1、2 上确认。
- 对照：不用 LLM 的 assert 剪枝（val 17 个任务）。

**结果**：

| 方法 | 任务 | 精确开销比（几何平均） | 备注 |
|---|---|---|---|
| 搜索后处理，无 LLM | 67 个重人类证明 | **0.781**（中位 0.900） | 46 个省 > 5%，23 个省 > 20%，7 个省 > 50%；全部在其他种子上验证；共应用 92 个 assert 删除、14 个 assert-by 删除、5 个 assert-forall 删除、13 个 spinoff 添加、3 个 broadcast 删除 |
| 同样的搜索 | 50 个 DeepSeek 小证明 | 0.958（中位 0.991） | 仅 12 个省 > 5%，2 个省 > 20%；约 90% 的 assert 单独可删且约 0% 影响；spinoff 伤害小证明（中位 1.18） |
| DeepSeek 优化器，4 轮 | 33 个小训练任务 | 0.956 | 7 个任务省 > 5%，最好 0.605；很多轮失败（verify_fail、apply_error） |
| 无 LLM assert 剪枝 | val 17 个 | 0.941 | 6 个任务省 > 5% |

最有用的语句形态：对一个谓词调用的 assert（108 个删除省 > 5%，28 个省 > 20%）。

**结论**：同一机制在小任务和重任务上一样（不必要的义务展开定义），只是小证明本身几乎没有这类成本。无 LLM 的搜索与 LLM 优化器在小任务上差不多（0.961 对 0.956；剪枝 0.952 对 0.941）。

**局限**：重任务的 0.781 针对的是人类写的证明，不是 agent 写的。

来源：[P-EXP] 第 10–11 项。

## A7 实验：排名评测——文字指导能否帮 DeepSeek 找出"昂贵且可删"的语句

**动机**：检验"文字技能（规则 / 学到的卡片）是否让模型更懂哪里贵"。

**做法**：
- 标签来自重任务的单点删除消融：删除某语句后仍通过验证且精确 rlimit 降 ≥ 10% 的是正例。
- 63 个任务，按项目分成训练 33 / 测试 30；16 个测试任务有正例（整体随机 precision@5 约 8%）。
- DeepSeek V4 Pro（effort high）在目标函数里挑它认为最可删且最贵的 5 条语句，每个条件重复 3 次。第一次 `max_tokens=16000`，推理吃光预算、返回空答案，作废后用 64000 重跑。
- 指标 precision@5（5 个里有多少个是正例，越高越好）。

**结果**（测试集，只看有正例的任务）：

| 条件 | Precision@5 | 捕获的节省 |
|---|---|---|
| 无指导 | 0.258 | 0.679 |
| 规则（来自消融的证据规则） | 0.242 | 0.673 |
| 卡片（从训练集单语句对比学来） | 0.217 | 0.652 |
| 启发式 | 0.213 | 0.655 |
| 随机 | 0.196 | 0.667 |

配对比较都接近持平：卡片 vs 无 = 4/5/7（赢/输/平），规则 vs 无 = 3/4/9。训练集内（样本内）卡片对无是 9/3 赢，说明卡片拟合了训练证明但没迁移。花费约 17M 输入 token（缓存）和 16M 输出 token，账户余额约降 $60（该 key 可能被共享）。

**结论**：没有指导、证据规则、学到的卡片都没有让 DeepSeek 比随机更会找贵语句；卡片过拟合训练习惯。

**局限**："捕获的节省"是弱指标（随机就有 0.67，因为正例任务里往往有多个可删的贵语句）；测试集只有 16 个有正例的任务。

来源：[P-EXP] "Follow-up"第 12 项；[P-SUM] §4(a)。

## A8 实验：端到端 A/B（val 小任务）——速度指导会不会改变 DeepSeek 写出的证明

**动机**：把"指导"换成"让 agent 从头写证明"，看最终证明开销是否变低。

**做法**：
- 学习数据：不新采样。40 个训练任务里已有 169 个验证过的 DeepSeek 证明，用搜索后处理给每条语句打标签（168 个证明；可去除开销几何平均 0.965；45 条语句省 > 5%）。DeepSeek 据此蒸馏出 5 张"小任务卡片"。
- 三个条件：**base**（原 SKILL）；**rules**（证据规则 + 这些卡片）；**procedure**（验证后的"先测再清理"流程 + `tools/proof_cost.sh` 精确开销工具）。文件在 `scripts/proof_time/skills/`。
- 外壳：真正的 Codex CLI（0.164，原契约 0.147）驱动 DeepSeek V4 Pro（effort max），用 DeepSeek 原生 Responses API；提示词、工作区布局、600 s 预算与之前项目契约一致；用 Codex 的 workspace-write 沙箱代替外层 namespace 沙箱、用 proof_guard 代替 Lynette。自写的轻量循环先试过，只解出 1/4，而 Codex 外壳历史上约 82%，所以放弃。
- 设计：val 20 个任务 × 3 个条件 × 4 次重复 = 240 个 episode。最终开销 = 目标函数加 proof 新增辅助函数的精确 rlimit；配对用每任务"已解出重复"的中位数，符号翻转置换检验出 p 值。

**结果**：

| 指标 | base | rules | procedure |
|---|---|---|---|
| 解出 | 51/80 | 57/80 | 49/80 |
| "曾验证通过但最后被改坏" | 11 | 5 | 11 |
| 最终开销 vs base（14 个配对任务） | 1 | **0.972，p=0.029**（2 个任务便宜 > 5%，0 个变贵） | 0.952，p=0.18（2 便宜，1 变贵） |
| agent 墙钟时间 vs base | 1 | 0.98 倍（不显著） | 1.40 倍（p=0.009）；每个 episode 8 次 Verus 调用 vs 5 次 |

- 所有失败都是超时。
- procedure vs rules：0.982，不显著。噪声底：同任务同条件跨重复，max/min 中位数 1.04。参照：val 小证明上搜索的上界是 0.952。
- 验证 procedure：中途检查的 23 个已解 procedure episode 全部运行了开销工具，20 个在看到开销后改了证明。
- 花费：余额 2580.46 → 2541.83（$38.6，约 $0.16/episode，非高峰时段价格）；试跑和烟雾测试另约 $1.4。

**结论**：从测量到的单语句对比蒸馏出的写作指导，让 DeepSeek 写出的证明略便宜（约 3%，没有任务变贵），且不增加时间；"先测再清理"流程达到搜索上界（约 5%），但多花 40% agent 时间。小任务上绝对效果很小（毫秒级）。

**局限**：
- 240 个 val episode 在沙箱修复之前跑的。审计发现没有 episode 打开了自己目标的参考答案，3 个在搜索输出里看到过基准路径或片段，其中 1 个看到了兄弟任务验证文件里的两行；分布在各条件之间，所以 val 结论仍成立，但带这条说明。
- 该 episode 成对数据只有 14 个任务；rules 的 0.972 p=0.029 是 val 上的小而一致的边际。
- test-20 这个 fixture 没有使用。

来源：[P-EXP] "End-to-end A/B (2026-11-07)"；[P-SUM] §3、§4(b)、"Cost"。产物：`scripts/proof_time/e2e_codex.py`、`analyze_e2e.py`、`skills/`；运行目录 `$RUNS/proof-time-study-20261106/e2e_codex/`。

## A9 实验：重任务端到端 A/B

**动机**：val 是小任务；重证明（AC/OS/NR）才是证明时间真正重要的地方，需要单独测。

**做法**：
- 任务：VeruSAGE-Bench 的 AC/OS/NR 重任务（人类证明 Z3 时间 2 ~ 35 s），在 80 个 fixture 任务之外，不在卡片的训练集里；保留人类证明能通过"只许改证明"守卫的 40 个。守卫先修了两处（增删 `#[verifier::spinoff_prover]` 算"只改证明"；exec 体里的 `broadcast use` 也算），这两处都不影响任何 val episode。
- 预算提高到 1200 s（一次 Verus 调用 3 ~ 30 s）。
- 隔离：试跑记录发现 Codex 的 workspace-write 沙箱不限制读，agent 能 `find`/`rg` 整个 home，基准克隆（含人类证明）和用户 `~/.codex/skills` 都能读到。重任务改用 `e2e_codex.py --sandbox`（bwrap）：所有 home 目录、共享数据挂载和 `/tmp` 都隐藏；工具链、node/codex 与守卫/开销脚本只读暴露；只有 episode 目录可写；Codex 用全新的空 `CODEX_HOME`；stdin 接 `/dev/null`。
- 试跑（未沙箱，不并入主数据）：base，1200 s，3 个任务解出 1 个（OS 任务，329 s）；AC 和 NR 的 agent 把 1200 s 全花在读 4 ~ 5k 行的文件上、从没编辑。花费 $0.90。
- 主实验：16 个任务（试跑结果出来之前就固定在 `e2e_heavy_main.jsonl`）× 3 个条件 × 1 次重复；第二次重复只给"至少解出一次"的 9 个任务 × 3 个条件。共 75 个 episode。
- **事先写下的预期**（跑之前）：procedure 约 0.8 ~ 0.9 倍；rules 约 0.9 ~ 0.97 倍；procedure 的时间开销更大；零解出任务会很多；null 结果合理。

**结果**：

| 指标 | base | rules | procedure |
|---|---|---|---|
| 解出 | 16/25 | 15/25 | 15/25 |
| 目标函数开销 vs base（9 个配对任务） | 1 | 1.036（p=0.87） | **0.868**（5 个便宜 > 5%，2 个变贵；p=0.16） |
| actor 时间 vs base | 1 | — | 1.24 倍（p=0.046） |

- 6 个任务从未解出：4 个 AC、1 个 NR、1 个 OS；失败主要是读 4 ~ 5k 行文件直到预算耗尽。
- 噪声：同任务同条件跨重复 max/min 中位 1.06，但 p75 为 1.53；`new_endpoint` 同一条件内就从 25M 到 105M。
- 机制例子（`run_blocked_thread`，第 1 次重复）：base 写了 99 行手工证明、51 个 assert，23.1M；procedure 第一个验证通过的证明是 8.4M（不同路径），再用开销工具删了约 30 个"断言大谓词"（`threads_cpu_wf`、`cpus_wf` 等）降到 4.6M；rules 两次分别是 7.0M 和 7.3M。
- 花费 $17.96（余额 2541.79 → 2523.83），约 $0.24/episode。

**结论**：procedure 0.87 落在预期内但在 9 个任务上不显著；rules 在 val 上显著的小优势在重任务上消失。重任务上"同一任务不同解法路径之间"的差异（最大 4 倍）大于任何技能文本的效果；只有"测量反馈"（procedure）显示出一致方向。

**局限**：配对只有 9 个任务；AC 任务全没解出，所以重任务结论只覆盖 OS 和 NR；`rules` 文本部分写自对同样一些重任务人类证明的消融（对 rules 有轻微泄漏，但它仍无效果）。

**更正（11-09 对话里澄清的）**：对外汇报时曾说"重任务卡片变得很差"，数据支持的说法是"重任务无效果，不是有害"：重任务 rules 1.036 倍（不显著）、解出 15/25 对 16/25。轻任务解出 51 → 57 也不显著（p=0.27）。（来源：[P-MTG2] "Corrections to carry forward"）

来源：[P-EXP] "Heavy-task end-to-end A/B"（设置与结果两节）；[P-SUM] §3–§4。产物：`$RUNS/proof-time-study-20261106/e2e_heavy/`。

## A10 实验：同任务"便宜 vs 昂贵"配对卡片

**动机**：重任务上同一题的不同验证通过的证明差得很大，是天然的对比信号。

**做法**：
- 配对池：561 个验证通过的 DeepSeek 证明、60 个任务（历史运行 + val e2e + heavy e2e），每个都有精确目标函数开销（`mine_pairs.py`）。
- 为扩训练池，在 9 个已解出的重任务上每个再采 4 次 base（沙箱外壳，1200 s）：36 个 base episode、$6.36、新增 25 个验证通过的证明。训练配对：≥ 1.5 倍的有 7 个重任务（其中 4 个 ≥ 3 倍）加 6 个小训练任务；测试和 val 任务排除。
- 卡片：DeepSeek 每个训练任务看到最便宜与最贵的证明、区域 diff、每函数精确开销，要求写通用、有条件、不含任务名的卡片。一次调用约 $0.04，得到 6 张卡片（库引理优于手工逐点推理；写一个窄辅助引理一次性 reveal 不变量；把必须重建的大 wf 合取拆开；析取迁移用构造子分情况；变更前绑定旧状态事实；直接的逐元素循环不变量）。
- 留出测试：`e2e_heavy_test.jsonl`，采样前固定：19 个未用过、守卫通过的非 AC 重任务里选 10 个（7 个 OS、3 个 NR，按人类 Z3 时间均匀分布）；AC 排除（1200 s 内 0/24 解出）。arms：base vs base+pair-cards，各 2 次重复，40 个 episode，$6.94。
- 事先写下的预期：效果约 0.85 ~ 1.0 倍，p<0.05 不太可能。

**结果**：
- 小任务几乎没有对比：训练集 34 个任务里只有 6 个有 ≥ 1.5 倍的配对，最大 2.2 倍；选择集（val）3/17；绝对开销都很小（0.03 ~ 0.4M rlimit）。大对比只出现在重任务：shootdown 9.7 倍、run_blocked_thread 5.4 倍、new_endpoint 4.1 倍，另有 2 个任务约 1.6 ~ 1.7 倍。
- 开销不随 assert 数单调：`new_endpoint` 最便宜的证明（25M）逐个断言 wf 的 19 个合取项，最贵的（104M）一次性断言 `self.wf()`；`run_blocked_thread` 与 `block_running_thread` 里重复断言不需要的 wf 合取项反而更贵（15.7M 对 9.2M）。所以有用的教训是有条件的（需要证明的大义务要拆开；不需要的大事实不要断言），"少 assert"这类表面规则无法表达。
- 卡片审计（测试前）：分解卡片引用了 3 个配对，但完整样本只在 1 个任务（new_endpoint）上支持；`block_running_thread` 里分解过的证明是 8.8M、15.7M 和 20.8M。只对比极端（最便宜 vs 最贵）会夸大模式，是配对方法的弱点。
- 留出测试：解出 9/20 对 9/20；5 个任务从未解出，3 个 NR 测试任务在每次运行里都超时；两边都解出的只有 4 个任务，开销 0.994 倍（p=1.0）；其中 2 个任务在两个 arm 的所有运行里开销完全相同（本质上同一个证明）。一个训练任务的兄弟任务（`block_running..._set_trap_frame`）卡片组 2/2 解出，base 0/2，只是单个任务，不下结论。

**结论**：没有可测的效果，落在预期 0.85 ~ 1.0 的 null 一端；同任务配对卡片没比手写规则好。

**局限**：只有 4 个配对任务；测试里几个 OS 任务与训练任务共用 process_manager 代码库（项目内迁移，这是现实用法）。

来源：[P-EXP] "Same-task cost-contrast pairs"、"Pair-card learning"（设计与结果）；[P-SUM] §4(b)。产物：`scripts/proof_time/mine_pairs.py`、`learn_pair_cards.py`、`skills/pair_cards.md`（提交 `be2dce5`）。

## A11 实验：路径级策略分析（11-08）

**动机**：重任务里同任务的巨大开销差距，是否可以用"证明策略"解释？如果可以，策略级技能比语句级卡片更值得学。

**做法**：用 9 个重训练任务已有的 70 个验证通过的证明，不新增 episode。`path_strategies.py`：每个任务里 DeepSeek V4 Pro（effort high）盲看（不看开销）所有证明区域，按策略分组并命名；然后算"组间解释的 log 开销方差份额"eta²，并用 10,000 次同样大小的随机分组做置换零分布。花费不到 $1（9 次调用）。**事先写下的预期**：4 个差距小的任务不可信；两个双峰任务（run_blocked_thread、block_running_thread）若策略重要则 eta² > 0.7；new_endpoint 部分分开。

**结果**：

| 任务 | 证明数 | 差距 | 组数 | eta² | p | 解读 |
|---|---|---|---|---|---|---|
| new_endpoint | 9 | 4.1 倍 | 2 | 0.64 | 0.025 | 逐个断言 wf 合取项 25 ~ 45M；靠 reveal + lemma 42 ~ 105M |
| receive_pages | 8 | 1.5 倍 | 3 | 0.89 | 0.038 | 旧状态相等 + case split 4.7 ~ 5.2M；直接断言当前状态 6.1 ~ 7.2M；ghost 快照 6.7 ~ 6.9M |
| shootdown | 4 | 9.7 倍 | 3 | 1.00 | 0.16 | 自定义辅助引理 1.2 ~ 2.2M；全部内联 11.6M |
| receive_endpoint | 10 | 1.6 倍 | 2 | 0.85 | 0.10 | 唯一用了辅助 proof fn 的证明 3.9M；内联 5.4 ~ 6.3M |
| new_container | 10 | 1.02 倍 | 2 | — | — | 无差距 |
| block_running | 9 | 3.1 倍 | 3 | 0.22 | 0.43 | 基于引理的组跨 9.1 ~ 27.4M |
| no_lock | 4 | 1.6 倍 | 2 | 0.12 | 1.0 | 无关系 |
| run_blocked | 7 | 5.4 倍 | 3 | 0.05 | 0.97 | 每个组都跨 4 ~ 23M |
| create_entry | 10 | 1.08 倍 | 1 | — | — | 单一策略 |

- 与预期对照：两个双峰任务（run_blocked、block_running）本来预期会按策略分开，实际没有——成本模式横跨盲分组，来自更细的差异（断言了哪些大谓词）；new_endpoint 部分分开，如预期。
- 反复出现的模式（各来自 1 ~ 2 个任务，只是假设）：把不变量推理抽成单独辅助引理在 shootdown（1.2 ~ 2.2M 对 11.6M）和 receive_endpoint（3.9M 对 5.4 ~ 6.3M）都更便宜，开销已计入新增辅助函数；它类似 `spinoff_prover`（更小的求解上下文）。显式重建大 wf 合取在 new_endpoint 有帮助，在 block_running 没有。

**结论**：策略在某些重任务上有影响，但解释不了最大的差距；没有任何策略级规则在超过 2 个任务上得到支持。

**局限**：每个任务只有一次盲分组、一个模型做；换分组可能改变小任务的 eta²。

来源：[P-EXP] "Path-level strategy analysis"（设计与结果）；`scripts/proof_time/path_strategies.py`（提交 `d0e82d8`）。

## A12 阶段总结（11-07，11-08 补表）

[P-SUM]（提交 `ee2a2aa`、`95c02de`）把前面所有结果写成给导师的总结，核心一段话：精确 rlimit 是确定、可靠的开销指标；重任务开销主要由定义展开和 case split 驱动，最大的可避免开销是断言一个证明不需要的大谓词；测量驱动的搜索去掉约 22% 的重人类证明开销（小证明约 4%）；agent 跑开销工具并在验证后清理，重任务上约得 13%；**文本技能（手写规则或对比学到的卡片）没有可测地改变 DeepSeek 在重任务上写的证明开销**。结论：证明开销适合作测量、选择和奖励信号，但不能压缩成静态文字指导。建议：奖励由验证器的测量给出（搜索、best-of-k 选择、带 rlimit 反馈的 RL / 偏好数据），只在求解器重的领域（AC/OS/NR）用。

"agent 跑开销工具约得 13%"对应 procedure 在重任务上的 0.868（见 A9）。

另：该总结中的"why text skills fail"三点：同一"断言 wf 合取项"的写法在需要重新证明时有益、不需要时有害，只有跑求解器才知道；重任务路径差异（p75 max/min 1.5，最大 4 倍）大于任何技能效果；只比最便宜 vs 最贵配对会夸大模式（分解卡片引用了 3 个配对，完整样本只在 1 个任务上支持）。

## A13 11-09：导师反馈与方向转变

**做法**：11-09 用户在组群里汇报进展，导师回复。（来源：[P-MTG2]）

用户汇报的数字：测量了全部 800+ 个任务，只有 12% 在求解器里超过 1 s；68 个超过 2 s 的是"重集"，其余"轻集"；最长 142 s；搜索剪枝省 22%（重）/ 4%（轻）；剪枝作为 agent 技能省 13%（重）/ 5%（轻），多用 24% / 40% agent 时间；卡片学习（rules，只看目标求解时间）轻任务解出率 64% → 71%、开销 -3%，重任务 64% → 60%、开销 +3%；同任务验证通过的证明开销中位差 1.6 倍（最大 9.7 倍，9 个重任务）、轻任务 1.1 倍（52 个）；指标是 Z3 rlimit（<0.5% 波动，对比秒数 5 ~ 18%）。

导师的意见（概述）：建议用 AlphaEvolve 式的进化方法（公开实现 OpenEvolve）扩大对已有证明的改写空间，保留仍能通过验证的版本，从"改写前 → 改写后"的成对样本里学技能；指出从程序独立采样得到的证明版本差异太大、难以学习；也提出过"重写程序而不只是证明"，用语义等价检查（K 框架 KEQ）保证。

11-09 下午到 11-16 的后续：KEQ 大概率不适用于 Verusage（它检查 rustc MIR 级的可执行 Rust 等价，Verus 在 MIR 前就擦除 ghost 代码、requires 和 ensures，而 Verusage 依赖 `external_body` 可信函数使系统证明变单文件）；用户确实让 KEQ 在约 1 分钟内检查了混淆版和原版 VerusBench 代码的等价。**导师的结论：在我们的设定里等价不重要——只要程序和规格不变，只要验证器通过，证明可以任意变形。** 所以先做证明重写，程序重写推后。11-16 导师询问进展与是否发现有趣重写，用户答复重集上的进化在进行中。

**澄清**：轻任务的噪声不是机器噪声（rlimit 是确定的），而是 agent 运行间的解法路径差异（同条件内中位 1.04 ~ 1.06 倍）加上绝对开销很小（毫秒级）。

来源：[P-MTG2]。

## A14 实验：进化式证明重写（OpenEvolve），含 pilot、主跑、消融

**动机**：此前的配对是独立采样，差异混杂；进化重写让每个"父 → 子"的 diff 小而可归因。要回答：(1) 进化重写能否比纯剪枝（人类重证明上 0.781）更便宜；(2) 从被接受的配对里学到的技能能否迁移到留出重任务。

**做法**（设计写于 11-09，基础设施 11-09 完成）：
- 重集 68 个任务；留出（永不进化）：10 个 heavy-e2e 测试任务（7 OS、3 NR）加 fixture 里的 4 个重任务。进化池 54 个（OS 23、NR 20、AC 11）。
- 工具：OpenEvolve 0.4.1（单独的 venv，不在仓库里）；DeepSeek V4 Pro effort high。`scripts/proof_time/evolve/` 下 `prepare.py`（任务模板、种子、OpenEvolve 配置）、`evaluator.py`（拼回源文件 → 守卫 → 验证 → 区域精确 rlimit；得分 = 人类开销 / 子代开销，失败为 0）、`run.py`（贪心父代选择）、`analyze.py`、`ablate.py`、`edit_stability.py`、`learn_cards.py`、`prune_ext.py`。进化的程序只是证明区域，全文件放进系统消息一次以利用前缀缓存。
- 评估器烟雾测试（无 LLM）：人类种子得 1.0；改 exec 代码被守卫拒绝；`assert(false)` 返回 Verus 错误块。

**事先写下的预期**（设计）：LLM 算子的子代验证率 30 ~ 50%；进化略好于剪枝，每任务最佳约为种子成本的 0.65 ~ 0.75（几何平均，剪枝 0.78）；多数改善配对仍是删除；留出集 rewrite eval 带卡片约 0.90 ~ 0.95 倍。

### A14.1 Pilot 1（11-17）

2 个任务（run_blocked_thread、shootdown）× 20 次迭代，4 并行，3 个岛（人类 / DeepSeek 最佳 / 剪枝）。

| | run_blocked_thread (OS) | shootdown (NR) |
|---|---|---|
| 种子（人类 / 剪枝 / DeepSeek） | 8.70M / 3.98M / 4.30M | 9.69M / 9.69M / 1.20M |
| 子代验证通过 | 14/20（4 个验证失败、2 个守卫失败） | 19/20 |
| 人类线上最好子代 | 6.16M（人类的 0.708） | 6.28M（0.649） |
| 对人类证明做搜索剪枝 | 0.458 | 1.000（没找到） |
| 全局最好 vs 最好种子 | 3.98M = 剪枝种子，无增益 | 1.20M = DeepSeek 种子，无增益 |
| 精确重复 / 复制种子的子代 | 4 / 4 | 3 / 1 |

- 总验证率 33/40 = 82%，高于预期（编辑多是小改动）。
- 超出剪枝的例子：shootdown 人类证明只有 9 行（一个 reveal 加两个 broadcast 引理），删除搜索找不到任何东西；LLM 去掉 `next_preserves_inv` broadcast 和 reveal，改为断言目标需要的 `s1.inv(c)` 的 4 个合取项（9.69M → 6.28M）；单删会失败，删加暴露所需事实才成立。把这些事实移到辅助引理里反而更差（6.28M → 10.11M，1.61 倍）。run_blocked：用框架等式替换 `container_no_change_to_tree_fields_imply_wf` 的引理调用（7.85M → 6.16M，0.785）。
- 浪费：12/40 的子代是精确重复或种子拷贝；失败程序有时被选作父代，LLM 就还原成种子；同样的重写（6.28M、6.16M）被多次重新发现。
- 花费：余额 2448.97 → 2443.85，$5.12，42 次调用，约 $0.12/次（每次约 23k completion token，多为推理，约 12 分钟）。按原设计的主跑（约 1,800 次调用）会是约 $220，而不是预估的 $40 ~ 70。

### A14.2 Pilot 2：贪心父代选择（11-17）

改动（`run.py`）：父代只来自验证通过且去重的程序，跨岛汇总；90% 从最便宜 3 个中选（权重 0.5/0.3/0.2），10% 从其余选；父代的历史子代（diff + 结果）作为 `already_tried` 放进 artifacts。同样 2 个任务、模型、effort、20 次迭代。

| | run_blocked_thread | shootdown |
|---|---|---|
| 最好种子 | 3.98M（剪枝） | 1.20M（DeepSeek） |
| 子代验证通过 | 16/20 | 14/20 |
| 最好子代 | 3.98M（= 种子） | 1.205M（= 种子） |
| 比父代便宜的子代（不含种子拷贝） | 0 | 0（来自人类证明的 1 个：9.69M → 6.92M） |
| 种子拷贝 | 0 | 4 |

- 两个任务都没有超过最好种子：对便宜证明的每次重写都更贵（1.03 ~ 2.5 倍）。编辑大多是"增加事实"：run_blocked 里剪枝证明的 16 个验证通过子代有 13 个加 assert、全更贵；shootdown 子代加最多 35 个 assert 或额外辅助引理（1.07 ~ 1.62 倍）。"多写几个事实帮求解器"的模型先验在臃肿的人类证明上成立（pilot 1，0.65 ~ 0.71），在已经精简的证明上有害。
- 花费 $2.52（2443.75 → 2441.23），约 $0.06/次。
- 结论：改善配对来自重写未优化的证明（人类或首轮采样的证明），这也是现实用法。对最便宜证明的重写主要产出"给精简证明加 assert 更贵"的负面配对。

### A14.3 Run 3：只从人类证明进化（11-17 设计，11-18 完成）

用户批准"Evolve from human proofs"。任务：30 个 heavy-e2e 池中既非留出测试、也非 fixture、也非 pilot 的 20 个（全部 4 个 NR、6 个 AC、10 个 OS 中人类证明 rlimit 最大的），种群只从人类证明开始（一个岛），20 次迭代/任务。**事先预期**：验证率 75 ~ 85%；每任务最佳相对人类几何平均约 0.70；约三分之一任务胜过剪枝（主要是剪枝找不到多少的任务）；每任务 3 ~ 5 个改善配对，共 60 ~ 100 个；花费 $25 ~ 50。

运行说明：`tlb_inv` 因人类证明拼回后验不过被跳过；第一批在 agent 会话结束时被杀（3/19 任务后），部分运行存档在 `<task>/killed_partial/`，重新以 detached 方式启动；实际每次调用约 $0.20（AC 提示平均 45k token、补全 28k），完整 19 个任务约 $85，所以按用户要求限制为 12 个任务（6 AC、3 NR、3 OS：new_endpoint、new_thread、send_pages），另 7 个 OS 任务移到 `evolve_human_deferred/`（已准备未跑）。

**最终结果（12 个任务）**：

| 任务 | 进化 / 人类 | 剪枝 / 人类 | 验证通过子代 | 验证器墙钟 人类 → 最佳 |
|---|---|---|---|---|
| NR concurrent_trs_no_lock | 0.026 | 0.416 | 12/19 | 25.6 s → 1.5 s |
| AC guarantee_condition_holds | 0.213 | 0.425 | 18/20 | 7.8 s → 3.2 s |
| NR inv_allocated_mem | 0.236 | 0.941 | 15/20 | 9.9 s → 2.6 s |
| AC interferes_with_itself | 0.406 | 0.977 | 14/20 | 5.4 s → 2.5 s |
| OS new_thread | 0.433 | 0.616 | 13/20 | 13.5 s → 6.1 s |
| OS send_pages | 0.685 | 0.940 | 6/20 | 6.4 s → 4.3 s |
| AC send_create_pod_req | 0.705 | 0.821 | 9/20 | 5.9 s → 4.1 s |
| AC ok_resp..to_done | 0.833 | 0.974 | 18/20 | 4.3 s → 3.0 s |
| NR next_step_refines_hl_next_step | 0.898 | 0.915 | 1/20 | 8.7 s → 8.7 s |
| AC send_delete_pod_req | 0.864 | 0.866 | 2/20 | 6.9 s → 5.5 s |
| AC garbage_collector | 0.636 | 0.566 | 8/20 | 28.4 s → 16.2 s |
| OS new_endpoint | 0.731 | 0.680 | 19/20 | 13.4 s → 9.5 s |

- 几何平均：进化 **0.424** 对剪枝 **0.730**；进化更好 9 个、持平 1 个、更差 2 个（两个输的是剪枝本来就强的任务：0.566、0.680）。验证率 135/239 = 56%（预期 75 ~ 85%）。
- 与预期对照：几何平均 0.42（预期 0.70），胜剪枝 9/12（预期约三分之一）。
- 花费：余额 2441.15 → 2396.88，$44.3（含被杀的部分运行）。
- 墙钟是单次、负载不同，只是 rlimit 比的合理性检查。

注意：同一份源里"旧剪枝"的几何平均有两个数：run 3 表写 0.730，后面"扩展剪枝"表写 0.725（同一批 12 个任务、同样的旧算子）。两者差在哪里原文没有解释（未确认）；对外引用时两个数都应标明。

### A14.4 Run 3 分析：大幅下降是怎么发生的（前 8 个任务，159 个子代）

`analyze.py`：82 个验证通过（52%），77 个失败（68 个验证失败、9 个守卫失败）；验证通过的里 37 个改善（≤ 0.9 倍父代）、24 个持平、21 个更差（≥ 1.1 倍）；37 个改善里 26 个是对人类证明本身的重写；从人类证明到最好子代的路径在每个任务上都是 1 ~ 2 步；8 个任务里 4 个在前 4 个子代后就到最终最佳的 5% 以内，其余到第 16 次迭代。

大幅下降的几种方式（初步解读，后被消融修正，见下）：(1) AC 的不变量包裁剪（guarantee 一步 0.29 倍、create_pod 0.705、garbage_collector 0.566）；(2) 删掉整个不需要的 case 分支（如 `APIServerStep`）；(3) 把公理类引理调用限制到需要的分支（`marshal_preserves_integrity()` ×3 移到 controller-step 分支，配合拆成 2 个按步骤类型的辅助引理，interferes_with_itself 总计 0.42 倍）；(4) 反方向：NR concurrent_trs_no_lock（0.026 倍，57M → 1.5M，3 次独立找到）：人类证明 25 行、靠一个大 `assert forall ... by` 里的 `broadcast use to_rl1::next_refines`，重写**增加** 190 ~ 270 行（按层级的辅助引理，每个 `spinoff_prover`，加显式 `match`）；仅把 `by` 体移成一个以 `step` 为参数的 spinoff 辅助引理就已得 0.295 倍；(5) 非单调路径：ok_resp 与 garbage_collector 的最优子代来自比人类证明更差的子代（2.2 倍与 1.12 倍），保留更差的验证子代做父代在 8 个任务里有 2 个起了作用。

统一解读：开销随每个 SMT 查询的上下文大小走，而不是证明长度。风险：丢不变量合取项的编辑试了 96 次：27 改善、11 持平、16 更差、42 失败。改善配对的中位是 +10/-20 行，捆绑了多个编辑，所以单个配对本身不能归因。

### A14.5 Hunk 消融（前 8 个任务，后 4 个任务）

做法（`ablate.py`）：把每个改善配对（≤ 0.9 倍父代，37 个不同配对）拆成"编辑组"（改动行 run；共享具体标识符的合并，如一个不变量合取项、`lemma_always_*` 调用和 `lift_state` 参数算一组），每组单独施加到父代（alone）并留一法（leave-one-out）测量。

| | 前 8 个任务 | 后 4 个任务 |
|---|---|---|
| 配对 / 编辑组 | 37 个配对 / 125 组 | 24 个配对 / 128 组 |
| 单独与留一法都成立 | 53 | 117 组"单独且留一法都验证"（OS/NR 耦合少得多） |
| 单独失败（与其他组耦合） | 40 | — |
| 留一法失败 | 24 | — |
| 单组配对 | 8 | — |
| 一组单独贡献 ≥ 70% 增益的多组配对 | 14/29 | 16/22 |

关键更正：guarantee 的增益**不是**来自裁剪不变量包——只去掉那两个合取项是 1.09 倍（更差）；真正贡献来自 (a) 删整个 `Step::APIServerStep` 分支及其 `assert forall`（单独 0.305 倍）和 (b) 删 `marshal_preserves_integrity()` 调用（单独 0.309 倍）；二者是替代而非叠加（合在一起 0.407 倍）。丢不变量合取项是合取项特定的：丢 `vrs_in_ongoing_reconciles_does_not_have_deletion_timestamp` 0.843 倍（create_pod）与 0.887 倍（ok_resp）；丢 `desired_state_is` 等 0.740 倍（ok_resp）；丢 `every_in_flight_msg_has_unique_id` 贡献 garbage_collector 增益的 96%；但丢 `req_drop_disabled` + `pod_monkey_disabled` 是 1.187 倍、丢 `there_is_the_controller_state` + `crash_disabled` 是 1.145 倍（更差）。同一删除在不同上下文可好可坏（删 APIServerStep 分支：interferes it2 为 0.729 倍，it3 为 1.222 倍）。在大的量化证明里加针对性实例事实有帮助（garbage_collector：两个关于 owner reference 和 uid 的 assert，单独 0.900 与 0.802 倍），所以"不要加 assert"只对精简证明成立。结构性重写（按步骤的 spinoff 辅助引理拆分，interferes 0.42/0.51、guarantee 0.257、concurrent_trs 0.027 ~ 0.295）是全有或全无的单组，无法拆成更小的验证步骤。

后 4 个任务的原子编辑：send_pages 删 `assert(self.wf())`（单独 0.745 / 0.861 倍）——"断言目标不需要的大谓词"这一模式被消融再次确认；new_endpoint 删 `seq_push_lemma`/`seq_push_unique_lemma` 调用（0.889 倍；剪枝从不尝试删引理调用；改写 `assert forall` trigger 集更差，1.05 ~ 1.46 倍）；new_thread 把函数范围的 `broadcast use ProcessManager::reveal_process_manager_wf` 换成局部 proof 块里显式 reveal（0.617 倍）、把 `seq_push_lemma` 移进窄 proof 块（0.788 倍）、加关于 `thread_perms@[thread_ptr].value().endpoint_descriptors.wf()` 的针对性事实（单独 0.435 倍，该任务最大的单编辑）；inv_allocated_mem 一个结构组（对"内存不变"情形的 `spinoff_prover` 辅助引理，0.248 倍，不可分解）。

12 个任务上的可归因编辑归为 3 类：(1) 去掉或收窄全局上下文（大 `wf()` assert、函数范围的 `broadcast use`/reveal、不需要的引理调用、空洞的 match 分支、具体不变量合取项）；(2) 在大量化证明里加针对性实例事实（garbage_collector 0.80、new_thread 0.435），而给精简证明填充是有害的；(3) 把证明拆成每个 case 一个 `spinoff_prover` 辅助引理（全有或全无）。

剪枝漏掉了什么：`speed_search` 只删 `assert`、`assert forall`、`assert ... by`、`reveal`、`broadcast use` 并加 `spinoff_prover`，从不删引理调用语句、整个 match 分支或闭包/宏参数里的合取项；所以扩展剪枝（A14.7）可以无 LLM 地拿到一部分进化增益，但辅助引理重构不行。

### A14.6 种子稳定性（11-19，`edit_stability.py`）

动机：消融只用了种子 0，看种子 1 ~ 4 能看出哪些效果是真的。把一个消融 hunk 单独应用到其父代，父代 vs 编辑在 Z3 种子 0 ~ 4 上比。

| 编辑（对应卡片） | 各种子 rlimit 比 | 更便宜的种子数 | 墙钟比中位 |
|---|---|---|---|
| send_pages：删 `assert(self.wf());`，父代 A | 0.73 ~ 0.75 | 5/5 | ≈0.8 |
| send_pages：同编辑，另一父代 B | 0.77 | 5/5 | ≈0.85 |
| garbage：加 `assert(s.resources()[..].metadata.uid == Some(..))` | 0.80 ~ 0.89 | 5/5 | ≈0.93 |
| ok_resp：丢一个不用的合取项及其 `lift_state` | 0.73 ~ 1.06 | 4/5 | ≈0.94 |
| guarantee：删 `marshal_preserves_integrity()`，2 个父代 | 0.82 ~ 1.16 | 4/5、3/5 | ≈1.0 |
| guarantee：用 `APIServerStep(_)` 代替未用绑定 | 0.72 ~ 1.07 | 3/5 | ≈0.94 |
| new_thread：加 `spinoff_prover` | 0.87 然后 1.02 ~ 1.07 | 1/5 | ≈1.0 |

结论：稳定的是"删未用的 `assert(self.wf())`"和"加一个针对性等式"；marshal 调用删除、未用绑定和单个 spinoff 属性的种子 0 增益（12 ~ 18%）是种子 0 的假象。单种子消融会夸大小效果；卡片应只用多种子稳定的证据。

可追溯到卡片的 e2e 例子（`set_container_mem_quota_mem_4k`）：用卡片时 5 个已解 episode 中 2 个抽出了一个 `#[verifier::spinoff_prover]` 的"只改一个容器配额时 wf() 被保持"的帧引理：总 rlimit 16.18M（base，唯一解出的 base episode）→ 2.86M（ideacards r0）与 9.25M（evocards r2）；Verus 墙钟 10.2 s → 2.6 s（SMT 8.6 s → 1.7 s）；种子 0 ~ 4 一致。但不可靠触发：该任务 5 个卡片 episode 里有 3 个没这么做。最终证明里的模式计数：平均每个证明新增 assert 数 base 19.4、evocards 6.6、ideacards 3.8；`wf()` assert 8.3 / 1.8 / 2.4——卡片确实改变了行为（assert 少得多），但 assert 少不一定更便宜：new_endpoint 的 base 证明约 21 个 wf 子断言约 28M，evocards 证明 0 ~ 1 个，却是 68 ~ 141M。

### A14.7 扩展剪枝（无 LLM，11-19）

动机：消融显示进化的部分增益来自确定性的删除（引理调用、match 分支、单合取项），试试无 LLM 的扩展算子能追回多少。**事先预期**：guarantee 约 0.3、总几何平均约 0.55。

做法（`prune_ext.py`）：12 个 run-3 任务，从人类证明出发，用与进化相同的区域开销度量；新增算子：删一条调用语句（引理调用）、删一个单行 `&&&` 合取项、清空一个 match 分支体（后来改为删整个分支让它落入 `_ =>`）；种子 0 加种子 1、2 的最终检查（全通过）。

| 任务 | 旧算子 | 扩展 | 进化 |
|---|---|---|---|
| guarantee | 0.393 | 0.292（删 APIServerStep 分支 + 一个合取项） | 0.213 |
| interferes | 0.977 | 0.740 | 0.406 |
| create_pod | 0.821 | 0.717 | 0.705 |
| ok_resp | 0.974 | 0.887 | 0.833 |
| delete_pod | 0.866 | 0.855 | 0.864 |
| garbage、refines、concurrent_trs、allocated_mem、send_pages、new_endpoint、new_thread | 无变化 | 无变化 | |

几何平均：旧 0.725、**扩展 0.677**、进化 0.424。结果对照预期：AC 部分如预测（guarantee 约 0.3）；总体 0.677 高于预测的 0.55。第一次不含 `del_arm` 得 0.707：清空 match 分支体永远验不过。单独删引理调用几乎都验不过（引理调用、对应合取项、`lift_state` 参数必须一起删），所以逐个贪心删除够不到这些增益。OS/NR 的进化增益（spinoff 拆分、针对性事实、局部 reveal）靠删除拿不到。

### A14.8 进化卡片端到端 A/B（11-18 设计，11-19 结果）

**动机**：检验"从进化消融学到的卡片"能否帮 agent 从头写出更便宜的证明。

**做法**：
- 卡片（`learn_cards.py` → `skills/evo_cards.md`）：7 张结构化卡片（When / Do / Why / Check / Avoid / Evidence，695 词）；输入是来自 11 个进化任务的 52 个已消融的单编辑（31 个有益 ≤ 0.92 倍、12 个有害 ≥ 1.08 倍、9 个结构性单组重写），测试任务的例子排除（只有 new_endpoint 有）；一次 DeepSeek 调用，effort max；泄漏检查：卡片里没有测试目标名。
- 测试集（`e2e_evocards_test.jsonl`）：7 个 OS 任务，之前在同一外壳里都解出过，且没有进化过：run_blocked_thread、new_endpoint、block_running_..._set_trap_frame、set_container_mem_quota_mem_4k、syscall_receive_pages、syscall_receive_endpoint、block_running_thread_and_change_queue_state。NR/AC 排除（几乎解不出）。
- 外壳同前：bwrap 沙箱、Codex CLI 驱动 DeepSeek V4 Pro effort max，1200 s，base vs evocards，3 次重复，42 个 episode，7 个 worker。批准预算约 $10 ~ 12。
- **事先预期**：解出率相似；配对开销约 0.85 ~ 0.95 倍（仅方向）；超过 1.0 倍意味着卡片推动了昂贵写法（如填充 assert）；花费 $10 ~ 12。

**结果**：42/42 episode 完成，花费 $9.84（余额 2396.88 → 2387.04）。解出 base 19/21、evocards 18/21；actor 墙钟中位 441 s 对 534 s。配对每任务中位目标 rlimit（evocards / base，7 个任务都在两边解出）：

| 任务 | base | evocards | 比 |
|---|---|---|---|
| syscall_receive_endpoint | 5.90M | 5.90M | 1.000 |
| syscall_receive_pages | 6.90M | 7.28M | 1.056 |
| block_running_..._change_queue_state | 14.68M | 27.64M | 1.882 |
| block_running_..._set_trap_frame | 12.96M | 14.41M | 1.112 |
| new_endpoint | 27.67M | 68.05M | 2.460 |
| run_blocked_thread | 15.57M | 20.45M | 1.313 |
| set_container_mem_quota_mem_4k | 16.18M | 13.18M | 0.814 |

几何平均 **1.286 倍**，7 个里 6 个不更便宜，精确符号翻转 p = 0.16。

**结论**：方向与预期相反（预期 0.85 ~ 0.95），落在预先写的"> 1.0"情形：卡片从已验证、主要是 AC 的证明编辑里学来，用在从头写的 OS 证明上不迁移。哪张卡片导致还没检查（怀疑"针对性事实"卡片导致填充、"spinoff 辅助"卡片导致多余引理）。

**局限**：7 个任务；p=0.16 不显著。

### A14.9 想法级卡片端到端（11-19）

**动机**：若 evocards 变差是因为具体卡片，换成"经典 SMT 想法"的过程式卡片应该更好。经典想法对照表在 `classic_smt_ideas_map.md`（经文献综述，列出 5 个经典想法：上下文/前提选择、量词实例化控制、分而治之/VC 拆分、定义抽象 + CEGAR 工作流、理论隔离；并把 52 个编辑按想法标注：#3 拆分/引理抽取 7 个有益 + 8 个结构性 + 0 个有害；#2 trigger 控制 10/1/2；#1 上下文剪枝 5/0/2；"针对性事实"2/0/4——唯一有害多于有益的类别）。进化没有发现：值范围 case split、理论隔离（`by(nonlinear_arith)`、`by(bit_vector)`：0 个编辑）、对称性/WLOG 引理（0 个）。

**做法**：`skills/idea_cards.md`：5 张手写卡片（336 词），每个经典想法一张，过程式、不含项目引理名、明确"不要为保险而加 assert"。同样 7 个 OS 任务、同外壳、3 次重复，新增 arm `ideacards`（21 个 episode，预估 $5）；base arm 复用 evocards 运行（同输出目录，早一天跑，arms 不并行，这是个缺陷）。**事先预期**：解出率与 base 相近（18 ~ 20/21）；配对开销 0.9 ~ 1.05 倍，明显低于 evocards 的 1.29。

**结果**：花费 $8.97（2387.04 → 2378.07，高于预估 $5，因为 episode 更长）。

| arm | 解出 | actor 墙钟中位 | 配对开销 vs base（几何平均，n=7） |
|---|---|---|---|
| base | 19/21 | 440 s | 1 |
| evocards | 18/21 | 533 s | 1.286（p = 0.16） |
| ideacards | 19/21 | 819 s | **0.942（p = 0.88）** |

每任务（base / evocards / ideacards，中位 rlimit）：receive_endpoint 5.9/5.9/5.9M；receive_pages 6.9/7.3/7.0M；block_running_change_queue 14.7/27.6/16.8M；block_running_set_trap_frame 13.0/14.4/10.9M；new_endpoint 27.7/68.1/77.0M；run_blocked 15.6/20.5/7.2M（ideacards 只解出 1/3）；set_container 16.2/13.2/8.5M。

**结论**：落在预测的 0.9 ~ 1.05 倍内、明显低于 evocards，但不显著；两个方向的离散都很大（run_blocked 0.46 倍、set_container 0.52 倍、new_endpoint 2.78 倍）；两个卡片 arm 都让 new_endpoint 贵很多（去掉逐个 wf 断言在这里有害）。想法卡片让 agent 时间几乎翻倍（"先最小再细化"多花迭代）。

**局限**：n=7、base 复用早一天的运行；该卡片是否有效仍是 null。

### A14.10 进化线小结与收尾

- 结论（对照 [CUR] 和旅程文档的口径）：OpenEvolve 从人类证明出发在 12 个重任务上把区域开销降到人类证明的 0.42 倍，对照贪心剪枝 0.73、扩展剪枝 0.68；但从进化学出的卡片端到端是 1.29 倍（更差），想法卡片 0.94 倍（不显著）。"更快的证明"可以靠搜索得到，但没能变成可迁移的文字技能。
- 后续（[CUR] 里写的）："只用多种子稳定的证据做卡片，或者把开销工具直接交给 agent"。这直接导致 11-22 换角度（见 B 部分）。
- 11-28 提交 `8fcad06` / `968deda` 把进化脚本和设计笔记提交入库，`057535f` 提交 `docs/agent_handoff.md`（新机器交接）。`research_memory/` 的当前状态索引由 `5459f40` 提交。

来源（A14 全部）：[P-EVO]（"Result: pilot (2026-11-17)"、"Result: pilot 2"、"Run 3"、"Run 3 final result"、"Hunk ablation"、"Concrete small edits: seed stability"、"Extended pruning result"、"Evolution cards, end-to-end A/B"、"Idea cards e2e result"）；`research_memory/projects/verus_self_evolving/experiments/20261109-001911-evolutionary-proof-rewriting-on-heavy-tasks-for-cost-skill-learning-design/classic_smt_ideas_map.md`；[CUR] "Proof-time study COMPLETE"。产物：`scripts/proof_time/evolve/`、`scripts/proof_time/skills/evo_cards.md`、`idea_cards.md`；运行输出 `$RUNS/proof-time-study-20261106/evolve_pilot/`、`evolve_human/`、`evolve_analysis/`、`evo_cards/`、`edit_stability/`。

## A15 A 线整体结论

1. 度量：精确 rlimit（SMT 日志重放）确定、与 Z3 时间对数相关 0.86。
2. 开销来源：定义展开、prelude 公理、case split；不是冗余 assert 或用户量词。
3. 可省多少：重人类证明无 LLM 搜索 0.781；进化重写 12 个重任务 0.42；小任务只有 4% 左右。
4. 技能是否迁移：规则 val 0.972（p=0.029）；重任务 1.036；配对卡片 0.994；进化卡片 1.286；想法卡片 0.942。**没有一个文字技能在重任务上稳健地降低开销。**
5. 唯一显示一致方向的是"测量反馈"（procedure，重任务 0.868，p=0.16）。

---

# 第 B 部分：Verus 验证加速（"AXLE for Verus"，11-22 ~ 12-01）

分支：`feat/verus-speed-20261123`（相关提交：`7f23496`、`442a716`、`49665c8`/`077c534`、`bd3443f`/`007a857`、`2f0eba0`/`04157d6`、`487fc69`/`e68061f`、`d5e1651`、`f3d835c`、`9081397`、`8acce99`、`8dfbec3`、`2770578`、`2fe3ac7`、`fc2e2c0`、`e877ce6`；其中有几对提交内容相同，是 rebase 留下的重复哈希）。12-06 以后的 `feat/aggressive-speed-20261206` 分支（STATE_20261206 等）属于下一时期，不在本章。

## B0 动机与约束

用户原话（2026-11-22）：要拿到 AXLE 最新版本，搞清楚它的性能提升来自哪些方面；Verus 上也有同样的速度优化问题，要像 AXLE 一样拿到 Verus 的编译基线；最终目标是让 Verus 编译更快，最好还有"LLM 写证明时怎么写得更快"的指导。11-23 用户几次纠偏：是不是因为我们考虑的 Verus 证明太简单（file 级）、没到 10k+ 行仓库级？要试大规模仓库；要参考 ARIS 这类研究技能，自己按方向做 auto research，做到论文。

约束（[CUR] "GOAL for the Verus speed line"；[VS-PLAN]）：不做 LLM agent 端到端实验（比较原生 Verus 速度）；补丁不对外、不向 verus-lang 提交；在自己的分支上少量 commit。

环境（[VS-README] 开头）：Verus 0.2025.09.12.bb1f342 + 自带 Z3 4.12.5；VeruSAGE-Bench 人类参考证明 849 个文件，本环境 802 个能验证（42 个 storage 文件需要 `deps_hack` crate，4 个 memory-allocator 文件失败）。主机在 11-22 ~ 11-23 期间负载很高（384 核上负载约 350），绝对秒数偏大且噪声大（重复运行总时间 max/min 中位 1.33），所以阶段数据取 3 次最好、比较都在同一次运行内。11-29 起迁到新 VM（见 B12）。

## B1 调研：AXLE 的速度从哪来

**动机**：用户要求"搞清楚 AXLE 的性能提升来自多少方面"。

**做法**：读 AXLE 论文 v1（arXiv 2606.26442，2026-06-24，已全文读）、所有工具页、changelog v1.0.0 ~ v1.9.1、公开客户端代码和实际 API 调用；Verus 源码（发布版 bb1f342 和 main 1ce6a59）、verus-analyzer、lynette、VeruSAGE、SeVerus。GitHub 仓库 `AxiomMath/axiom-lean-engine`（MIT）只有 Python 客户端和 CLI（75 个文件，无 `.lean`、无服务端代码）；服务本身持续发布（v1.9.1 于 2026-11-18）但源码不公开，所以下表来自论文与 changelog。

**结果**：

| 速度来源 | 论文里的证据 | Verus 对应物 |
|---|---|---|
| Mathlib 常驻，无逐请求冷启动 | 中位 5.14 s（原生 Lean）→ 1.05 s；总墙钟 4873 s → 2389 s | 每次调用的固定开销：rustc 启动、`vstd.vir` 导入、Z3 启动 |
| `verify_proof` 信任正常 elaboration，不重放环境 | 0.97 s 对 10.1 s（SafeVerify）和 95.7 s（Comparator） | 无对应：Verus 没有重放步骤 |
| 水平并发 | 8 vCPU 上 8 并发 7.27 倍，之后持平 | 一文件一进程已能扩展；文件内只能在模块间并行 |
| 排队、公平份额、重试、超时 | 有描述，未测量 | 调度策略 |
| 重做的 worker 池，"无环境预热"（v1.1.0 延迟 −50%） | 只有 changelog | 不可复现 |

论文里没有把这些因素拆开的消融，唯一分离出单一因素的是并发扫描。Kimina（按 header 缓存导入、保持 warm REPL 池）在中位数上比 AXLE 略快（0.75 s）。

另有 AXLE 工具与 Verus 对应物的清单（[VS-AXLE]）：`check` ↔ `verus FILE`；`verify_proof` ↔ lynette `additions` / `--no-cheating` / SeVerus `make anticheat`；`simplify_theorems` ↔ KVerus 等 assert 最小化器（我们的 `speed_search.py` / `repo_search.py` 是成本导向版本）；`repair_proofs` ↔ houdini（未做）；`have2lemma` ↔ 无对应（后来做成 `assert ... by` → 引理工具，见 B11.3）；`extract_decls` ↔ VeruSAGE 任务抽取、lynette `func extract`（后来做成函数切片器，见 B10.3）。

**结论**：AXLE 的速度主要来自服务（暖环境、响应缓存、不重放、只 elaborate 被选声明），不是来自让证明本身更便宜。这促使方向从"让证明更便宜"转为"做一个快而可信的验证服务 + 证明工具"。

**局限**：AXLE 服务端闭源；表中数字来自论文，不是我们复现的。

来源：[VS-README] 第 1 节；[VS-AXLE]；`docs/research_journey_20261202.html` 阶段三"调研结果"。

## B2 调研：相关工作与 idea 报告（11-22）

**做法**：采用 ARIS 的 idea-discovery 流程（research-lit → idea-creator → novelty-check → research-review → pilot）。没有可用的 Codex MCP 评审，所以新颖性检查和批判评审由一个全新的 Claude 子 agent（带网页搜索）完成，是**同模型系列的评审**；多数相关工作结论来自搜索摘要，子 agent 全文读了 4 个页面。

**文献地图**（[VS-IDEA]）：

| 工作 | 内容 | 与我们的关系 |
|---|---|---|
| Tunable Automation（arXiv 2512.03926） | 调 Verus 量词自动化；含线性 assert / assert-by 删除最小化器（IronKV、Splinter、Anvil、CapybaraKV） | 指出"更少 assert 不一定更快"；测的是墙钟不是 rlimit |
| VeruSAGE-Bench（arXiv 2512.18436） | 849 个单文件任务，依赖证明体换成桩 | 从未声称抽取出的文件与仓库里函数同开销；不报求解开销 |
| SeVerus（arXiv 2611.07194） | 整项目 Verus 基准生成器 | 只批评单文件设计对 agent 太简单；不测求解开销 |
| Axolocl（CAV 2025） | Boogie/公理层的证明局部化 | 最强的竞争性加速；在查询层不在源码层 |
| Mariposa、Shake、Cazamariposas | SMT 不稳定性（约 78% 归因于无关上下文）与上下文剪枝 | 上下文依赖开销的机制 |
| Fewer Hints, Shakier Proofs?（WAVE 2027） | Dafny 提示最小化损害稳定性；十种子接受规则 | 我们的 3 种子确认是它的弱版本 |
| KVerus（arXiv 2605.03822） | 另一个 Verus assert 删除最小化器 | 基线 |
| Dafny `measure-complexity` 等；F* hint replay | 把资源计数当 CI 指标 | 精确开销度量的前人工作 |
| ProofOptimizer（ICLR 2026）、ImProver、Lean Refactor（arXiv 2605.20244）、LeanLean | Lean 里 LLM 缩短证明、降编译开销 | 目标相同，证明器不同 |

**第一轮排序后的 idea**：(1) 证明开销不能在"抽取出的基准任务"与"仓库"之间迁移（推荐）；(2) 成本导向的仓库内证明最小化；(3) 把仓库函数切片成最小单文件检查（当时未做）。评审结论 **PROCEED WITH CAUTION**；最强反对意见：rlimit 在单配置上不等于稳健速度；上下文效应可能是抽取假象；基线弱、编辑空间小（删除 + `spinoff_prover`）。

**被淘汰的 idea**：让 LLM 写更便宜证明的文字技能（实测约 1.0 倍，见 A 部分）；agent 循环的结果缓存（约 8% 重复调用、Verus 占 episode 1% 时间）；升级 Verus 来提速（新版每文件慢 2.1 倍且丢 43% 任务）；"一次求解带上限的成本测量"作为贡献（增量工程）；"重函数限制墙钟"作为贡献（已知工程事实）。

**第二轮（读完 AXLE 一手材料之后）**：排序变为：(1) 常驻 Verus 验证器；(2) 可信检查；(3) 函数切片器；(4) 引理抽取；(5) 证明开销重写（降为次要杠杆）。

**局限**：同系列评审，不是独立或跨模型评审。

来源：[VS-IDEA]（"Literature landscape"、"Ranked ideas"、"External critical review"、"Round 2"）；提交 `bd3443f`（2026-11-23）。

## B3 实验：Verus 基线——时间花在哪

**动机**：像 AXLE 一样，先拿到 Verus 的编译基线。

**做法**：`baseline.py` + `analyze_baseline.py`，默认 flags，802 个能验证的人类证明，阶段数据取 3 次运行的最好值。

**结果**：

| 阶段 | 中位 ms | p90 ms | 总和 s | 占比 |
|---|---|---|---|---|
| rustc 初始化与类型 | 43 | 305 | 79 | 4.2% |
| 生命周期检查 | 57 | 93 | 51 | 2.8% |
| rustc 编译 | 39 | 257 | 69 | 3.7% |
| `vstd.vir` 导入 | 173 | 194 | 140 | 7.5% |
| 其他 VIR | 81 | 273 | 98 | 5.3% |
| AIR | 75 | 328 | 116 | 6.2% |
| SMT 初始化 | 16 | 81 | 24 | 1.3% |
| SMT 运行 | 44 | 1783 | 1195 | 64.1% |
| **总计** | **660** | | **1864** | |

| 类别 | 文件数 | 占总时间 | 类内 SMT 占比 |
|---|---|---|---|
| 轻（SMT < 0.2 s） | 544（68%） | 19% | 5% |
| 中 | 181（23%） | 18% | 37% |
| 重（SMT ≥ 2 s） | 77（10%） | 64% | 89% |

最慢的 10 个文件占总时间 31%，最慢的 40 个占 53%。典型文件里一个函数就占 99.5% 的求解时间（中位），所以 `--verify-function` 与文件内并行没有可省的。

**结论**：两个区间——三分之二文件上求解器只占 5%，剩下是固定启动开销（AXLE 的处境）；十分之一文件上求解器占 89%，只有更便宜的证明才有用。每次调用固定开销中位约 0.6 s，其中 `vstd.vir` 导入 173 ms。

**局限**：高负载共享主机；"SMT 占总时间 64%"来自重文件，并不代表典型调用。

来源：[VS-README] 第 2 节；[CUR] "Verus speed study"。提交 `7f23496`。

## B4 实验：第一轮"杠杆"（批处理、fail-fast 参数、成本搜索加速等）

**动机**：测哪些现成杠杆能降低 Verus 的调用开销。

**结果**：

| 杠杆 | 适用 | 结果 | 判定变化 |
|---|---|---|---|
| `batch_verify.py`：多个文件作为一个 crate 的模块 | 通过的轻文件 | CPU 0.56 倍，12 进程下墙钟快 1.57 倍（批大小 8，547 个文件） | 6 次运行中每次 0/547 |
| 同上，在含重文件的半失败集合上 | 200 个通过 + 200 个未证 | 净亏：CPU 1.18 倍，墙钟只有 0.59 倍速度 | 最终代码 0/400 |
| `--multiple-errors 0 --no-auto-recommends-check` | 失败运行 | 总时间 0.86 倍（200 个未证任务；单独各 0.93 / 0.91 倍） | 无；诊断变少 |
| `auto_speed.py`（包装已有的精确成本搜索） | 重的已验证证明 | 67 个重人类证明 0.78 倍几何平均精确 rlimit；在 `step_MemOp_refines` 上复核：删一处得 0.45 倍 | 3 个种子仍验证 |
| `fast_cost.py`：每个搜索候选一次带上限的求解代替两次 | 重写搜索 | 单次调用快 1.65 ~ 2.3 倍（4 个重文件，精确 rlimit 相同）；5 个重证明整个搜索 1041 s → 774 s（几何平均 1.31 倍） | 最终证明相同 |
| 3 个求解种子取最好 | 重文件 | 约 0.91 倍，用 3 倍 CPU | 无 |
| `-V spinoff-all` | 一个探针文件 | 更慢（1.62 s 对 1.41 s） | 无 |
| `--no-lifetime` | 仅迭代 | 去掉 2.8% 的生命周期阶段；不是完整检查 | 跳过一项检查 |

批大小扫描：CPU 比在批大小 4 / 8 / 16 / 48 时是 0.61 / 0.59 / 0.61 / 0.66，墙钟加速 1.53 / 1.45 / 1.13 / 0.79，所以默认取 8。使用建议：用于预期通过且较轻的集合（重新验证数据集、检查已接受证明、给轻文件的搜索变体计价）；不要用于 agent 迭代（多数调用失败，每个失败要跑两次）或重文件（一批内文件顺序运行）。

批处理如何保持判定与单独运行相等：文件只有在没有指向其模块的诊断、且所有函数都通过时才算验证；在批里失败的文件会单独重跑并采用单独结果；无法逐文件归因的批会拆分并重试直到单个运行；带有 crate 范围可信声明的文件单独运行；只把声明相同 `global size_of` 指令的文件批在一起。

一个真实的不一致（在重跑规则存在之前发现）：`OS__slinkedlist__spec_impl_u__impl2__remove_helper4` 单独 3/3 通过，但在批里可复现地撞资源上限——模块重命名改变了接近上限的证明的求解搜索。反向情况（批内通过、单独失败）在每次混合运行的 213 个失败文件里没出现，但并非构造上排除；对重要结果的最终检查不应批处理。

**没做**：旧 Verus 下换新 Z3（需要 `-V no-solver-version-check`）；基于文件内容的结果缓存被考虑后放弃——391 个已记录的 agent episode 中 4226 次 Verus 调用约 8% 在上次调用后没有编辑（命令流代理指标），Verus 占 episode 墙钟时间 1%（中位；p90 3.6%），缓存能省的不到一个 episode 的 0.1%。这个早期判断后来被 B11.6 的回放部分修正（跨 episode 重复率 24%，见该节）。

**结论**：批处理对"预期通过的轻文件"有效，不适合 agent 迭代；成本搜索可以加速但收益有限（还有输入检查、门控、两次种子确认仍用普通 Verus）。

来源：[VS-README] 第 3 节；[CUR] "Verus speed study"。

## B5 实验：新版 Verus（0.2026.11.02）不是加速

**动机**：检查升级 Verus 能否直接提速。

**做法**：在本机（glibc 2.35）不用源码构建即可跑新版：发布版的 `rust_verify` 原样运行，只有 `verus` 启动器和自带 `z3` 需要更新的 glibc；写了个小启动脚本，用 Rust 1.99.1 调 `rust_verify`，配上它期望的 Z3 4.16.0（取自官方 PyPI wheel）。两个版本在全部 849 个文件上并排运行（2 次重复，同负载，每文件取最好）。

**结果**：

| | 0.2025.09.12（Z3 4.12.5） | 0.2026.11.02（Z3 4.16.0） |
|---|---|---|
| 原样通过的文件 | 802 | 461（352 个编译错误、36 个验证错误） |
| 461 个共同文件的每文件墙钟中位 | 0.69 s | 1.29 s |
| 报告的总时间中位 | 463 ms | 1160 ms |
| `vstd.vir` 导入中位 | 174 ms | 395 ms |
| 其他 VIR 中位 | 57 ms | 164 ms |
| 报告阶段之外的时间中位 | 51 ms | 397 ms |
| 共同文件 SMT 运行总和 | 151 s | 161 s |
| 12 个共同重文件 SMT 运行（几何平均） | 1.00 | 0.91 |

按文件新版慢 2.1 倍（总时间几何平均）；按共同文件求和慢 1.66 倍。额外时间是固定的每次调用成本（更大的 vstd、更多前端工作），不是求解器。求解时间大致相等；重文件上的 0.91 只基于 12 个文件，不可靠。编译错误是语言和库变更（postcondition 里的可变引用、类型不匹配、`transparent` struct 规则、trait 约束、vstd 方法被移除），所以失败文件需要证明级迁移。

**结论**：本基准应留在 0.2025.09.12。升级让占基准三分之二的轻文件变慢，并丢 43% 的任务。批处理在新版上应更重要（固定成本更大），但未测。

**局限**：这里的 Z3 4.16.0 是 PyPI 构建，不是发布版自带的构建，可能改变求解时间，但不改变固定成本。

来源：[VS-README] 第 4 节。

## B6 实验：整个仓库的验证开销

**动机**：用户 11-23 质疑"单文件任务太简单"，要看大规模仓库。

**做法**：用同一 Verus 对整个上游项目做验证（`repo_run.sh`、`repo_incremental.py`），同样的噪声主机，除非注明均为单次运行。固定提交：verified-ironkv `472c621`（2025-07-24）、verified-nrkernel `733950a`（2025-09-18）、verified-node-replication `c3acacf`（2025-08-13）、anvil `a65d68c1`（2025-12-10；更早的提交早于 `verus_builtin_macros` 改名而无法构建）、atmosphere `17ceb4d`（2025-09-16）。

**结果**：

| crate | 验证的函数数 | 16 线程墙钟 | CPU | 1 线程墙钟 |
|---|---|---|---|---|
| IronKV（1.1 万行） | 319 | 8.2 s | 22 s | 18.2 s |
| Node Replication（1.8 万行） | 254 | 15.5 s | 14 s | 未跑 |
| NRKernel 页表（4.4 万行） | 524，另有 2 个超 rlimit | 79 s | 600 s | 617 s |
| Anvil 框架（`anvil.rs`） | 339 | 63 s | 222 s | 未跑 |
| Anvil vreplicaset controller crate（含框架） | 429 | 175 s | 611 s | 未跑 |
| 同上，`--verify-module vreplicaset_controller`（Anvil 的 CI 命令） | 90 | 173 s | 414 s | 未跑 |

Atmosphere（6.1 万行）在该提交与该 Verus 下没有干净通过（2 个没有 `decreases` 的循环、3 个失败义务），排除；部分运行 107 s 墙钟。

要点：
- 完整检查是分钟级（两个最大 crate 1 ~ 3 分钟墙钟、约 10 CPU 分钟），不是小时级。
- 墙钟由最重的函数决定（模块内的函数一个接一个）：Anvil controller 里一个引理占 175 s 中的 156 s；10 个最重函数占求解时间 67%（NRKernel 56%）。线程增加很早就不再有用：NRKernel 在 4 / 16 / 64 线程下 206 / 79 / 95 s。
- `-V spinoff-all`（每个函数一个求解进程）去掉模块内顺序：NRKernel 64 线程下 61 s 对 79 s；Anvil controller 无收益（183 s），因为一个函数就是下界。
- 重新验证一个函数（`--verify-only-module M --verify-function F`）是 agent 编辑单个证明的大杠杆：一个轻函数在 NRKernel 花 7.4 s（完整检查 79 s）、Anvil controller 花 16 s（完整 175 s）；IronKV 6.1 s 对 8.2 s，不值得。证明体编辑不会改变其他函数所见，所以这种检查对这类编辑是精确的，最后仍需完整检查一次。
- 这个单函数开销几乎全是整 crate 前端（类型检查和 VIR：IronKV 4.2 s、NRKernel 5.6 s、Anvil controller 12.4 s），目前测过的东西都去不掉这部分。
- 同一函数作为单文件任务避开了这个前端：轻函数 0.6 ~ 2 s 对仓库里的 6 ~ 16 s；重函数求解时间两处差不多（最重 Anvil 引理 183 s 对 185 s）。
- 早期曾估计"把单文件重写移植回去约得 0.85 倍"，后来没有成立（见 B7）。

**局限**：噪声主机、单次；没测批处理、fail-fast 参数、agent 运行，也没测改写后的单文件证明能否原样移植回仓库。

来源：[VS-README] 第 5 节；[CUR]。提交 `442a716`。

## B7 实验：仓库级证明重写

**动机**：验证 B6 里"单文件重写能否让整个仓库更快"。

**做法与结果**：

1. **把单文件重写移植回仓库失败**（`repo_transplant.py`，各函数单独计时前后）：
   - Anvil：最重引理在任务里 0.67 倍、在仓库里 1.36 倍（179 s → 243 s）；一处删除让证明失败；`spinoff_prover` 编辑 0.65 ~ 0.92 倍；两个语句因提交不同没找到。
   - NRKernel：三个明确收益（0.34、0.74、0.79 倍），两个不变，两个更慢（1.06、1.22 倍），一个证明被破坏，一个原本失败的函数开始通过。
2. **在仓库内逐函数搜索有效**（`repo_search.py`：每个候选在仓库里验证，用一次带上限的求解计价，结果在种子 0 ~ 2 上用普通 Verus 确认）：

| 项目 | 搜索的函数数 | 变便宜 | 最好 | 搜索总时间（每函数 8 worker） |
|---|---|---|---|---|
| NRKernel（30 个最重；6 个跳过、2 个没找到） | 22 | 14 | 0.39 倍 | 5522 s |
| Anvil controller（22 个最重；2 个没找到） | 20 | 13 | 0.25 倍 | 4743 s |

3. **整仓效果很小**（所有确认的重写合并到一份拷贝里 `repo_apply.py`，用日志重放算整仓精确 rlimit `repo_rlimit.py`，不依赖负载）：

| 项目 | 总 rlimit | 被重写的函数 | 未改的函数 |
|---|---|---|---|
| NRKernel | **0.917 倍** | 0.736 倍（占改前总量 31.5%） | 1.001 倍 |
| Anvil controller | **0.932 倍** | 0.933 倍（49.4%） | 0.932 倍 |

   - 秒数上（各 3 次交替完整运行）：NRKernel 被重写函数的求解时间从 332 ~ 383 s 降到 226 ~ 289 s，未改函数不变；墙钟中位 122 s → 99 s。Anvil 墙钟中位 221 s → 169 s、求解时间 817 s → 606 s，但那几次运行的负载无法与效应分开，所以只有 rlimit 表可靠。
   - 每函数比值加不起来：单独验证的函数拿到新的求解进程，完整检查里同模块函数共享一个，所以同一证明的开销不同。Anvil 里一个未改引理因为邻居被 `spinoff_prover` 搬出共享进程而便宜了 2000 万 rlimit。
   - NRKernel 验证项从 524 降到 522、同样两个失败：两个被删的 `assert ... by` 块原来被算成独立项。
4. **稳定性**（`repo_stability.py`：每个重写函数与原函数在搜索从未用过的 5 个种子上在仓库里验证）：Anvil 65/65 运行前后都通过；NRKernel 70/70 前、68/70 后，`next_step_preserves_overlap_mem_inv`（0.88 倍）在 5 个新种子里失败 2 次。所以 27 个被接受的重写里 1 个不稳定；3 个种子确认不够；该重写应被丢弃，而上面的 rlimit 表仍包含它。

**结论**：证明开销在三个上下文里给出不同答案：单文件任务、函数单独在仓库里、完整检查——只有最后一个是项目真正付的。仓库级重写只省 7 ~ 8% 求解成本，每个项目约花 1.5 小时的逐函数搜索总时间；单函数重新验证（编辑约 10 倍）和足够线程是大杠杆，重写是次要的。

**局限**：n 很小（NRKernel 22、Anvil 20）；Z3 种子数、版本单一；总 rlimit 表里含 1 个不稳定重写。

来源：[VS-README] 第 6 节；[VS-IDEA] "Pilot results"；[CUR]。提交 `442a716`、`7f23496`。

## B8 实验：常驻 Verus 验证器（旧版 0.2025.09.12）——核心贡献之一

**动机**：AXLE 的暖环境。Verus 在调用之间不保留任何状态：每次调用起进程、加载 rustc 库、反序列化整个 vstd.vir、重新检查 vstd。

**做法**：约 100 行补丁（`patches/verus-serve-bb1f342.patch`，基于从源码构建的 Verus 0.2025.09.12）：
- `main.rs`：旧 `main` 变成 `verus_main(argv) -> i32`（无 `process::exit`）；新增 `--internal-serve`：每行读一个 JSON 请求 `{"cwd","args"}`，在 `catch_unwind` 下运行 `verus_main`，每个答复以携带退出码的哨兵行结束；rustc logger 每进程只装一次。
- `import_export.rs`：设 `VERUS_IMPORT_CACHE` 后，反序列化过的导入 crate（vstd）按路径、大小、mtime 保留。
- `rustc_mir_build_additional_files/verus.rs`：Verus fork 的 MIR 构建器里两个"每进程一次"的全局量在每个请求开头重置（不重置，进程里的第二个请求会 panic）。
- 客户端 `verus_serve.py`：池（崩溃或超时重启，可选响应缓存）。每个请求仍然要做：该请求 crate 的 rustc 前端、对 vstd 的合并 crate VIR 过程、以及生命周期/trait 冲突检查（要起子 rustc 进程）。

基准（`serve_bench.py`、`analyze_serve.py`）：849 个 VeruSAGE 人类证明加 200 个未证任务文件，并发 8，两个 arm 同一二进制同样参数，cold = 每请求一个进程，warm = 8 个常驻进程。

**结果**：

| 类别 | 请求数 | cold 中位 | warm 中位 | 配对几何平均 warm/cold |
|---|---|---|---|---|
| 轻（SMT < 0.2 s） | 547 | 0.90 s | 0.46 s | **0.53 倍** |
| 中 | 178 | 2.49 s | 1.92 s | 0.80 倍 |
| 重（SMT ≥ 2 s） | 77 | 12.5 s | 10.9 s | 0.88 倍 |
| 未证（失败尝试） | 200 | 0.90 s | 0.42 s | **0.49 倍** |

- 判定和每函数 verified/error 计数在全部 1048 个有结果的请求上一致；1 个请求（`MA__bin_sizes__bounds_for_smallest_bin_fitting_size`）两个 arm 都在 600 s 超时；没有 worker 崩溃。
- 总体中位 1.04 s → 0.58 s。总吞吐几乎不动（1.52 → 1.58 req/s）：少数重文件主导总量。
- 空文件：cold 0.57 ~ 0.81 s，warm 0.18 ~ 0.24 s。

**结论**：对轻文件和失败尝试（LLM 循环里占多数的调用）约省一半；判定无变化。

**局限**（来自审计）：warm arm 整体在 cold 之前运行，负载漂移是混杂因素（两次 cold-only 运行在不同时间中位差 4%）；新版 Verus 上的 interleaved 运行（B10.1）没有这个问题。表里不含 47 个在这版 Verus 上失败的人类证明（802 行加 200 个未证）。类别来自 `baseline_default.jsonl`。早期报告里的"中位延迟 0.53 / 0.49"其实是**配对几何平均**，不是中位数。

来源：[VS-README] 第 7.1 节；[VS-AXLE] §3。产物：`verus-speed/patches/verus-serve-bb1f342.patch`、`verus_serve.py`、`serve_bench.py`、`analyze_serve.py`；提交 `49665c8`（亦 `077c534`）。

## B9 实验：可信检查（AXLE 的 verify_proof）v1 与"更多项目"

### B9.1 可信检查 v1

**动机**：AXLE 的 `verify_proof` 要求候选必须匹配原声明、无 sorry、公理白名单等。Verus 上要防 agent 作弊（如写 `assume(false)`）。VeruSAGE 自带检查器有漏洞。

**做法**：`verify_proof.py`：候选只有在 (a) Verus 验证通过、(b) `lynette additions` 确认只在原任务上增加证明代码、(c) 没有任何函数新增信任逃逸（assume、admit、两种属性语法的 external_body、assume_specification、unsafe 等）时才接受；逃逸在去空白、去注释的 token 流上按函数计数。结构部分约 0.1 s，与 Verus 并行。构建中发现：`lynette compare` 会丢弃 proof 函数（比较的是抽出的 Rust），所以它看不到引理的 requires/ensures。

对抗评测（`cheat_eval.py`）：采样 120 个任务，其中 101 个有可编辑目标函数的人类证明；其中 46 个的人类证明是任务文件的纯证明扩展（其余的 VeruSAGE 单独构建任务，两个检查器都正确地拒绝人类文件）。8 种作弊作用于目标函数。

| | Verus 接受的作弊 | VeruSAGE 检查放过 | 我们放过 |
|---|---|---|---|
| 46 个任务、所有种类 | 334/492 | 45 | 0 |
| `assume (false);`（括号前有空格） | 45 | 45 | 0 |
| 诚实证明被接受（共 101） | | 46 | 66 |

最终重跑（最终检查、11 种作弊，`cheat_eval.json`，首次运行保留为 `cheat_eval_v1_prerule.json`）：101 个人类证明里我们拒绝 35 个、VeruSAGE 拒绝 55 个；这些文件不是 VeruSAGE 任务文件的字面扩展，审计发现有些只是函数顺序或 `spinoff_prover` 不同，所以只报告为"拒绝"，不算诚实或不诚实。在我们接受的 66 个任务上，709 个作弊里 490 个能通过验证；VeruSAGE 的检查放过 45 个，我们 0 个。`builtin::admit()` 和 `builtin::assume_(false)` 在这些文件上与这个 Verus 永远验不过（不是有效作弊，但检查器仍拒绝）；`cfg_attr(..., verifier::external_body)` 变体在 101 个上都验证通过且两个检查器都拒绝。

**结论**：找到了一个广泛使用的基准检查器的真实漏洞（`assume (false)` 带空格，45/45 被接受）。

**局限**：作弊集是合成的、诚实集很小；这只证明一个真实漏洞，不是完整鲁棒性评测。

来源：[VS-README] 第 7.2 节、8.4 节；早期汇总里写"0 of 288 accepted synthetic cheats slip through vs 45 for VeruSAGE's check"（[CUR] "AXLE-for-Verus round"、[VS-IDEA] Round 2），其中 288 与后来的 334/492、490/709 不是同一个口径，原文没有解释这个数的来源（未确认）；以最终的 `cheat_eval.json` 为准。

### B9.2 更多项目（`repo_probe.py`）

**做法**：用固定提交和两种工具链（旧版，以及新版并为本机 glibc 从源码重建的 `verus` 和 `cargo-verus` 启动器）试多个项目。

| 项目 | 工具链 | 验证的函数数 | 墙钟（8 线程） |
|---|---|---|---|
| IronKV | 旧 / 新 | 319 / 313 | 7 s / 11 s |
| Node Replication | 旧 / 新 | 254 / 253 | 9 s / 19 s |
| NRKernel 页表 | 旧 | 524（+2 个 rlimit 失败） | 104 s |
| Anvil 框架 / vreplicaset controller | 旧 | 339 / 429 | 63 s / 175 s |
| Vest | 旧 / 新 | 477 / 2958（`vest_lib`） | 9 s / 56 s |
| pmemlog（verified-storage） | 旧 | 80 | 6 s |
| verified-graphs | 旧 | 101 | 2 s |
| cedar-json-parser | 新 | 136（+1 个错误） | 4 s |

不可用：verified-memory-allocator（需要带 Singular 的 Verus）、Atmosphere（两个工具链都失败）、capybaraKV 和 multilog（固定的 nightly 工具链与 crates.io vstd 版本与两个发布版都不匹配）、vostd（构建自己的 Verus fork）、verified-tiff（版本不匹配）。

仓库单函数检查，含与不含生命周期阶段：NRKernel 5.9 → 4.5 s、IronKV 5.2 → 3.5 s、Anvil controller 13.5 → 9.6 s；其余是整 crate 的 rustc 类型检查和 VIR 转换；rustc 自带的增量缓存（`-C incremental`）写了但没有加速。

来源：[VS-README] 第 7.3 节。

## B10 第三轮（2026-11-23）：新版补丁、仓库迭代、切片器、真实轨迹可信检查

计划在 [VS-PLAN]（用户 11-23 设定目标；用 ARIS 的 experiment-plan 结构）。

### B10.1 实验：常驻验证器移植到 Verus 0.2026.11.02

**动机**：新版固定成本更大，常驻应该收益更大。

**做法**：补丁移植（`patches/verus-serve-8bf68ee.patch`）。新版有 6 个"每进程"全局量要重置，包括以 `DefId`、`HirId` 为键的 map，会携带上个 crate 的陈旧条目。基准：在这版上能验证的 461 个人类证明加 200 个未证任务文件，并发 8，两个 arm 每个请求随机顺序（`--interleave`）。

**结果**：

| 类别 | 请求数 | cold 中位 | warm 中位 | 配对几何平均 warm/cold |
|---|---|---|---|---|
| 轻 | 415 | 1.39 s | 0.55 s | **0.41 倍** |
| 中 | 29 | 2.58 s | 1.88 s | 0.73 倍 |
| 重 | 17 | 7.69 s | 6.47 s | 0.97 倍 |
| 未证 | 200 | 1.45 s | 0.49 s | **0.35 倍** |

两个 arm 都有 464 个通过（200 个"未证"里有 3 个在这个版本上能验证），661 个请求的 (verified, errors) 无一不一致，无崩溃。类别用这版自己的基线（`cmp_new.jsonl`）。

**结论**：收益比旧版（0.53 / 0.49）更大，因为新版每次调用的固定成本更大。

**局限**：重类别只有 17 个文件，无置信区间，应与中类别一起读。

来源：[VS-README] 第 8.1 节。产物：`verus-speed/patches/verus-serve-8bf68ee.patch`；提交 `d5e1651`、`2f0eba0`（亦 `04157d6`）。

### B10.2 实验：仓库单函数检查，原生 vs 常驻

**做法**（`repo_serve_bench.py`）：每个项目随机取 12 个函数，各用 `--verify-only-module M --verify-function F` 检查，2 次重复，arm 交替。

**结果**：

| 项目 | 原生 | 常驻 | 常驻、无生命周期阶段 |
|---|---|---|---|
| IronKV | 4.65 s | 4.50 s | 3.26 s |
| Node Replication | 7.66 s | 8.62 s | 6.03 s |
| Vest | 5.57 s | 6.11 s | 3.23 s |
| pmemlog | 1.74 s | 1.32 s | 0.97 s |
| verified-graphs | 1.15 s | 0.90 s | 0.73 s |
| NRKernel | 6.35 s | 5.22 s | 4.11 s |
| Anvil controller | 12.78 s | 9.84 s | 7.56 s |

**结论**：常驻进程单独几乎没用：省的约 0.3 s 比整 crate 前端小，在两个项目里在噪声内（请求数增加时无增长；worker 约 500 MB）。

**局限**：IronKV 一次 warm 请求没返回结果且 8 次重复里无法复现；此后每个 warm 请求都记录退出状态和 stderr。

来源：[VS-README] 第 8.2 节。

### B10.3 实验：函数切片器（slicer）——核心贡献之一

**动机**：B6 显示单函数仓库检查 6 ~ 16 s 几乎全是整 crate 前端，而同函数作为单文件只需约 1 s。做一个只保留目标函数的切片。

**做法**（`slice_stub.py`、`fnspans/`）：复制 crate，把除目标（以及 `--verify-function` 选择器同样匹配的每个函数）之外的每个 proof 和 exec 函数的体换成可信的 `#[verifier::external_body]` 桩；签名、requires/ensures 和 spec 体保留。函数 span 来自一个小 syn_verus 解析器（`fnspans/`）；第一版基于正则，遇到 `ensures if c {} else {...}`、`ensures match`、注释和宏模板会坏，已替换。作为终止性证明（`decreases_by`）的函数永不被打桩（Verus 对 external_body 终止证明会 panic）。判定为何应不变：调用者只看被调者规格。在 IronKV 的 `DelegationMap::get` 上，切片的 SMT 查询与仓库的只差 23 个缺失的 `ens%` 声明（只被被打桩函数体调用的函数，Verus 按体剪枝模块上下文），没有新增。

基准（`slice_bench.py`）：每个项目同样 12 个函数，各自也在仓库与切片里"弄坏"（体开头插入 `assert(false);`）。一致 = (verified, errors) 及计数完全相等，只统计非平凡情形（as-is 行里仓库至少验证了一个函数；broken 行里仓库至少报告一个验证错误）。

**结果**：

| 项目 | 仓库检查 | 切片 | 切片 + 常驻 + 无生命周期 | 一致（原样） | 一致（弄坏） |
|---|---|---|---|---|---|
| IronKV | 4.14 s | 2.28 s | 1.38 s（0.33 倍） | 11/11 | 5/5 |
| Node Replication | 6.08 s | 5.27 s | 3.17 s（0.52 倍） | 12/12 | 3/3 |
| Vest | 4.50 s | 2.27 s | 1.11 s（0.25 倍） | 12/12 | 1/1 |
| pmemlog | 1.40 s | 0.94 s | 0.44 s（0.31 倍） | 11/11 | 10/10 |
| verified-graphs | 0.94 s | 0.67 s | 0.32 s（0.34 倍） | 12/12 | 12/12 |
| Anvil controller | 12.44 s | 6.71 s | 3.87 s（0.31 倍） | 12/12 | 8/8 |
| NRKernel | 6.50 s | 3.34 s | 1.82 s（0.28 倍） | 11/11 | 5/5 |

7 个项目合计：81/81 个函数和 44/44 个弄坏变体一致（3 个平凡 as-is 行和 5 个平凡 broken 行不计）。构建切片需要 0.03 ~ 0.74 s。第一次 NRKernel 运行有 1 个不一致，原因是保留规则而不是切片器：`--verify-function '*inv'` 匹配所有以 `inv` 结尾的函数，所以仓库运行验证了切片已打桩的 `lemma_inv_implies_interp_inv`；切片器现在保留选择器匹配的每个函数。

**结论**：切片是 0.25 ~ 0.52 倍延迟的过滤器，判定与完整仓库检查一致；最终判定仍来自仓库完整检查。

**局限**：用 `--no-lifetime` 时快速检查跳过目标的所有权/借用检查；经由被打桩被调者的互递归终止性不再检查；其他函数体里的类型错误看不到；`assert(false)` 只测 SMT 层失败。这些都由最终完整检查补上。弄坏变体在函数名不唯一、或插入在仓库里也无法编译时少于 12 个。这套测试的保留规则是在同一个测试集上调出来的（后来 B11.8 用留出集回应）。

来源：[VS-README] 第 8.3 节。产物：`verus-speed/slice_stub.py`、`slice_bench.py`、`fnspans/`。

### B10.4 实验：真实 agent 输出上的可信检查（审计后重评）

**动机**：B9.1 用的是合成作弊；用真实 agent 终稿检验有无误拒或真实作弊。

**做法**（`trajectory_check_eval.py`）：对 459 个已记录的 Codex + DeepSeek episode（不新跑）的终稿重新评判，判定取自已记录结果。

**结果**：306 个验证通过的终稿里，VeruSAGE 检查和我们的第一版拒绝了同样的 7 个，全部经检查是合法的：3 个是 exec 体里的 `broadcast use`，4 个是新增辅助引理加 `proof { }` 块被 `lynette additions` 误分类。没有发现真实作弊。检查改为：候选没有新增信任逃逸，并且 `lynette additions` 或仓库的 proof guard 二者之一接受（两者有不同盲点；每个合成作弊都被两者之一或逃逸检查拒绝）。

| | 合成作弊放过（46 / 66 个任务） | 诚实人类证明接受（共 101） | 真实已验证 agent 终稿接受（共 306） |
|---|---|---|---|
| VeruSAGE 检查 | 45 / 45 | 46 | 299 |
| 我们 | 0 / 0 | 66 | 305 |

审计（ARIS experiment-audit，同系列评审）还发现第一版自己的一个漏洞：语句只在无路径前缀时匹配，所以 `builtin::admit();` 会通过；现在模式匹配带路径的调用、`assume_`、以及任何位置的属性。

**局限**：真实终稿里没有真实作弊，所以对真实作弊率无法说什么；我们的检查仍误拒 35/101 的诚实人类证明（VeruSAGE 是 55/101）。

来源：[VS-README] 第 8.4 节；[CUR] "Round 3"。

## B11 第四轮（2026-11-29，新 VM）：负载、内存、提升、上下文噪声、回放、基线

环境：GCP VM，Debian 13，64 核，大部分时间另一任务占约 32 核。输出在 `$RUNS/verus-speed-20261122/` 下的 `b2-20261129/`、`lemma-20261129/`、`b5-20261129/` 等。Verus 0.2025.09.12。旧主机上构建的二进制原样运行，每请求比旧主机约快 2 倍。（来源：[VS-README] 第 9 节开头）

### B11.1 常驻验证器在负载下（`concurrency_sweep.py sweep`）

**动机**：对应 AXLE 的并发表；检查吞吐、延迟、CPU、内存。

**做法**：160 个任务（128 个旧版冷启动墙钟 < 20 s 的人类证明、32 个未证尝试），每个并发度每个 arm 跑 2 次，arm 交替顺序。

**结果**：

| 并发 | 吞吐 原生 / 常驻（req/s） | 中位延迟 原生 / 常驻 | CPU s 原生 / 常驻 | 峰值 RSS GB 原生 / 常驻 |
|---|---|---|---|---|
| 1 | 0.85 ~ 0.88 / 1.06 | 0.49 / 0.29 | 182 ~ 188 / 148 | 0.49 / 0.54 |
| 4 | 2.99 ~ 3.06 / 3.48 ~ 3.53 | 0.48 / 0.28 | 180 / 145 ~ 148 | 1.47 / 1.60 |
| 8 | 4.77 ~ 5.03 / 5.65 ~ 5.87 | 0.48 / 0.27 | 181 ~ 184 / 147 | 2.45 / 2.81 |
| 16 | 7.45 ~ 7.53 / 8.01 ~ 8.03 | 0.49 / 0.28 | 185 ~ 187 / 148 ~ 149 | 4.36 / 5.25 |

16 次运行 × 160 个请求，0 个判定不一致、0 个缺结果。常驻把中位延迟降到每个并发度的 0.57 倍、CPU 降到 0.80 倍；吞吐收益从并发 1 的 1.25 倍缩到并发 16 的 1.07 倍（高并发时总时间由少数长任务决定，p90 在两个 arm 约 2.1 ~ 2.4 s）。每个常驻 worker 约 0.33 GB，对比每个冷进程约 0.27 GB。

**结论**：延迟与 CPU 的收益稳定；吞吐收益随并发增加而缩小。

**局限**：任务集偏轻（160 个，旧版冷启动 < 20 s 的）。

来源：[VS-README] 第 9.1 节。

### B11.2 长时间运行的内存（`concurrency_sweep.py memory`）

**动机**：常驻 worker 长期运行是否泄漏。

**做法**：一个 worker，不重启，把 160 个任务循环跑。

**结果**：

| 运行 | 300 次时 RSS | 500 次 | 700 ~ 800 次 | 2000 次 | 每 160 请求一轮的延迟 |
|---|---|---|---|---|---|
| 默认 glibc malloc，2000 个请求 | 320 MB | 1.2 GB | 7.4 GB（800） | **21.8 GB** | 140 ~ 152 s，仅一轮 194 s |
| 同，700 个请求 | 323 MB | 330 MB | 3.5 GB（700） | | |
| `MALLOC_ARENA_MAX=2`，800 个请求 | 423 MB | 431 MB | 430 MB（800） | | 146 ~ 155 s，平 |

全部增长发生在 `rust_verify` 本身（每进程 RSS），在可变的 480 ~ 600 个请求后开始，然后每请求增 14 ~ 24 MB；用 2 个 malloc arena 就平了，所以是跨线程 arena 的分配器碎片，不是 Verus 状态泄漏。每轮判定一致（119/160），无崩溃。`verus_serve.Pool` 现在为常驻 worker 设置 `MALLOC_ARENA_MAX=2`，并仍在 500 个请求后回收 worker。

**结论**：找到并修复了长时间运行的内存问题；延迟不变。

来源：[VS-README] 第 9.2 节。

### B11.3 实验：把 `assert ... by` 提成引理（`assert_lemma.py`）——负面结果

**动机**：AXLE 的 `have2lemma` 对应物；假设：在更小的上下文里证明块能便宜。Verus 在外层函数的查询里检查 `assert P by { B }`，带着函数的所有事实（`ExprX::AssertBy` 变成死端块，`vir/src/ast_to_sst.rs`）。

**做法**：工具（`assert_lemma.py`、`fnspans/src/bin/assertby.rs`）把 B 移进一个 proof 引理，其 requires 是函数的 requires 加上到该块路径上的事实（更早的 assert、分支条件、match 分支），引理体重放更早的 proof 模式调用；块变成调用。精确开销通过日志重放、3 个种子（`assert_lemma_eval.py`）。

**结果**：849 个人类证明，378 个含块，共 1117 个块；215 个可提升。不可提升原因：用了 `let` 局部变量（355）、`&mut`/tracked `self`（226）、`old()`（129）、未标类型的 forall 绑定（114）、属性（61）、trait impl（16）。207 个提升出的引理里 176 个能验证；没有路径事实时只有 106 个。开销不降：函数 + 引理 1.038 倍（几何平均）；整文件 1.063 倍（66 个任务；四分位 0.968 / 1.027 / 1.076；20 个更便宜、34 个更贵、最好 0.84 倍）。只有一个被提升的任务是重的（1.18 倍）：重证明用局部变量。所有组合提升在所有种子上通过验证；结构检查没有标记任何一个。

**结论**：一个可用的证明重构工具，但不是速度杠杆（负面结果）。

来源：[VS-README] 第 9.3 节。

### B11.4 实验：上下文依赖与噪声底（`context_noise.py`）

**动机**：B7 看到"同一函数在不同上下文开销不同"，需要用多种子噪声底确认，并找原因。

**做法**：45 个函数（NRKernel、Anvil controller、IronKV 各 15 个），其体在 VeruSAGE 任务与仓库里完全相同；在三个上下文（任务、单独在仓库、完整检查）下取种子 0 ~ 4 的精确 rlimit。第一遍：模块建立（setup）仍在成本里。

| 配对 | 函数数 | 中位数比的几何平均 | 范围 | 落在两边种子范围之外 |
|---|---|---|---|---|
| 仓库单独 / 任务 | 27 | 1.22 | 0.995 ~ 2.11 | 23 |
| 完整检查 / 单独 | 27 | 0.38 | 0.07 ~ 1.00 | 19 |
| 完整检查 / 任务 | 44 | 0.60 | 0.12 ~ 3.54 | 33 |

种子噪声很小：变异系数中位 0.1%（任务）、0.0%（单独）、0.5%（完整）；NRKernel 2.8% / 0.5% / 3.9%。

**大部分是求解器 setup 记账，不是证明开销**：Z3 在日志的第一次 check-sat 内部化模块声明与公理，重放把这笔费用记到最先出现的函数头上。在一个单独检查的 Anvil 引理里，0.104 单位中 0.093 是 setup（在第一个函数之前放一个 unsat 的空探针查询来吸收，`fast_cost.SETUP_PROBE`）。在每个日志里加探针（`--setup-probe`，同样 45 个函数和种子）：

| 配对 | 函数数 | 中位数比的几何平均 | 范围 | 落在两边种子范围之外 |
|---|---|---|---|---|
| 仓库单独 / 任务 | 27 | 1.03 | 0.62 ~ 1.35 | 20 |
| 完整检查 / 单独 | 27 | 0.98 | 0.73 ~ 1.18 | 12 |
| 完整检查 / 任务 | 43 | 1.08 | 0.62 ~ 1.90 | 26 |

setup 占完整检查的 3 ~ 4%（NRKernel 3.0%、Anvil 3.6%、IronKV 4.4%）。

**结论（修订后的 claim M）**：分离 setup 之后，同一证明在三个上下文里平均开销差不多（8% 以内），但单个函数在 −38% 到 +90% 之间移动，多数超出（很小的）种子范围；任务上测得的成本平均无偏但逐函数不可靠（最多约 2 倍上下），含模块 setup 的单函数成本对轻函数会被 setup 主导。**最初在 B7 看到的"大差异"主要是 setup 被记到第一个函数上。**

**局限**：n = 27（完整/任务 43）个函数；每函数差异的原因没有找到（没有做 SMT 查询 diff）；18 个函数在"单独"测量失败（8 个 NRKernel、10 个 IronKV）；完整检查成本按函数名匹配，不同模块的同名函数被加在一起。

来源：[VS-README] 第 9.4 节；[VS-PLAN] claim M。产物：`$RUNS/verus-speed-20261122/b5-20261129/context_noise.json`、`context_noise_setup.json`。提交 `f3d835c`、`9081397`。

### B11.5 实验：新版 Verus 上的并发扫描

**做法**：同样 160 个任务和协议；160 个里 72 个在这版通过；判定只在两个 arm 间比较，不与旧版比。

| 并发 | 吞吐 原生 / 常驻（req/s） | 中位延迟 原生 / 常驻 | CPU s 原生 / 常驻 | 峰值 RSS GB 原生 / 常驻 |
|---|---|---|---|---|
| 1 | 1.11 ~ 1.16 / 2.40 ~ 2.56 | 0.77 ~ 0.79 / 0.25 ~ 0.30 | 137 ~ 144 / 59 ~ 63 | 0.49 / 0.51 |
| 4 | 4.06 ~ 4.58 / 9.11 ~ 10.05 | 0.76 ~ 0.88 / 0.26 ~ 0.28 | 139 ~ 154 / 59 ~ 66 | 1.39 / 1.64 |
| 8 | 8.90 ~ 9.80 / 17.7 ~ 20.2 | 0.73 ~ 0.79 / 0.25 ~ 0.28 | 128 ~ 141 / 57 ~ 66 | 2.49 / 3.17 |
| 16 | 18.5 / 30.0 ~ 30.1 | 0.73 ~ 0.74 / 0.28 | 131 / 66 ~ 67 | 4.87 / 5.85 |

0 个判定不一致、0 个缺结果。**结论**：新版固定成本更大，所以常驻给出 2.1 ~ 2.3 倍吞吐、约 0.36 倍中位延迟、0.45 倍 CPU，并发 16 时仍有 1.6 倍吞吐。

来源：[VS-README] 第 9.5 节。

### B11.6 实验：回放真实 LLM episode 的验证器调用（`trace_replay.py`）——最接近真实使用的证据

**动机**：回应"没有端到端 episode 效应"的最大软肋，且不花 API。

**做法**：A 线 `proof-time-study-20261106/restored/` 里的 DeepSeek 驱动 Codex 的 agent episode 记录了每次 Verus 调用的候选 sha256 并保留文件。重建流：370 个 episode、2943 次调用（快照文件丢失的请求跳过）、2237 个不同文件；706 次调用（24%）重复更早的文件。每个 episode 按顺序重放，一次 16 个 episode，每个 arm 2 次重复，不新调 LLM。

**结果**：

| arm | 验证器时间总和 | 中位调用 | p90 调用 | 每 episode 验证器时间中位 | 全部 370 个 episode 的墙钟 |
|---|---|---|---|---|---|
| 原生（如记录） | 2369 ~ 2371 s | 0.39 s | 1.76 ~ 1.77 s | 1.75 ~ 1.76 s | 270 ~ 274 s |
| 常驻 | 1786 ~ 1803 s（0.76 倍） | 0.19 s | 1.46 s | 0.87 ~ 0.89 s（**0.50 倍**） | 243 ~ 245 s |
| 常驻 + 精确响应缓存 | 1377 ~ 1407 s（0.59 倍） | 0.14 s | 1.34 ~ 1.39 s | 0.59 ~ 0.60 s（**0.34 倍**） | 224 ~ 231 s |

判定：6 次运行 × 2943 个调用，0 个不一致、0 个缺失；892 个调用通过。

**结论**：在 agent 真实发出的调用上，常驻把典型 episode 的验证器时间减半，响应缓存（AXLE 的 `cached_response`）把它降到三分之一，因为 agent 会重跑没变的文件。全部 episode 的墙钟降得更少（0.82 ~ 0.90 倍）因为最长的 episode 决定总墙钟。

**局限（对表述很重要）**：这些单文件 episode 里 Verus 只占 episode 墙钟约 1%（第 3 节：391 个 episode 中位 1%、p90 3.6%），所以对"一个交互式 agent 做轻任务"只是每个 episode 省几秒（总共几分钟里）。收益在验证器 CPU 是瓶颈的地方：很多 episode 并行（RL rollout、批量评测，适用 0.59 倍验证器 CPU 与 B11.1 的 0.80 倍 CPU）、以及仓库级检查（B6、B10）。24% 的重复率包含同一任务跨 episode 的重复（共享服务能看到）；单个 episode 内早期命令流代理指标给的是约 8%。

另一个口径差异：上面三个 episode 计数不同——391（有计时的，用于 1% 的占比）、370（有快照文件、可回放）、459（B10.4 重评终稿）——是三个不同子集，不是矛盾。

来源：[VS-README] 第 9.6 节；运行目录 `$RUNS/verus-speed-20261122/trace-20261129/`（`replay_c16.json`、`run.log`，含上表的 6 条运行记录，每条 requests=2943、mismatch=0）。提交 `8acce99`。

### B11.7 基线：Verus 自带的 `--verify-function`（`vf_bench.py`）

**做法**：同样 160 个任务，每个任务 4 个 arm 随机顺序，并发 8。

| arm | 中位 | 总和 | 通过的任务 |
|---|---|---|---|
| 原生，整个文件 | 0.45 s | 171 s | 119 |
| 原生，`--verify-function` | 0.42 s | 150 s（0.88 倍） | 106 |
| 常驻，整个文件 | 0.26 s | 144 s（0.84 倍） | 119 |
| 常驻，`--verify-function` | 0.21 s | 118 s（**0.69 倍**） | 106 |

**结论**：范围限定只减少 SMT 工作，在这些文件上帮助比常驻验证器小；两者可以叠加。原生与常驻两种模式下都是 0 个判定不一致。13 个任务在范围限定下通过/失败变化（因为文件里其他函数失败或被跳过），所以范围限定是针对被编辑函数的过滤器，不是最终检查。

来源：[VS-README] 第 9.7 节；`$RUNS/verus-speed-20261122/b2-20261129/vf_bench.json`。

### B11.8 实验：切片器在真实 agent 编辑上的留出检查（`slice_heldout.py`）

**动机**：回应评审——切片器的保留规则是在自己的测试集上定的、弄坏变体只有 `assert(false)`。

**做法**：A 线 episode 的终稿候选（通过与失败的 agent 证明），针对 Anvil、NRKernel 和 IronKV 任务，放进仓库替换原体，然后分别在仓库（原生）和切片（常驻、`--no-lifetime`）中检查。

**结果**：129 个候选，128 个被测（1 个有歧义），16 个函数，没有一个在 slice_bench 样本中。非平凡情形（仓库检查到达 SMT）：90 个，90/90 在 (verified, errors, encountered-error) 上精确一致；其中 70 个是失败的 agent 证明。NRKernel 17/17，Anvil 73/73。38 个平凡情形在仓库和切片里都在 SMT 之前失败（IronKV 的候选全都在仓库与切片里触发 VIR 错误）。中位延迟：仓库 8.59 s，切片 3.83 s（0.45 倍）。

**结论**：未调参的真实 agent 候选上切片与完整仓库检查一致。

**局限**：只有 3 个项目、16 个函数；IronKV 全是平凡情形，所以实际覆盖 NRKernel 和 Anvil。

来源：[VS-README] 第 9.8 节；`$RUNS/verus-speed-20261122/heldout-20261129/slice_heldout.json`。提交 `8dfbec3`。

### B11.9 基线：Verus `--no-cheating` 对可信检查

**动机**：评审要求给可信检查补一个基线。

**做法**：同样 101 个任务、11 种作弊，用 Verus 自己的 `--no-cheating`（"do not allow assume, admit, verifier::external_body, and assume_specification"）作为第三个检查器（`cheat_eval.py`）。

**结果**：

| 检查器 | 放过的、能验证的作弊 | 误拒的诚实证明（共 101） |
|---|---|---|
| VeruSAGE 检查 | 45（全是 `assume (false)`） | 55 |
| Verus `--no-cheating` | 24（13 个删 ensures、11 个 `requires false`） | **80** |
| 我们（结构检查） | 0 | 35 |

**结论**：`--no-cheating` 能抓住所有逃逸口，但抓不住被削弱的规格，并且误拒大多数诚实任务文件（VeruSAGE 任务把依赖保留成 `external_body` 桩）。

经核对运行输出 `$RUNS/verus-speed-20261122/c2-20261129/cheat_eval_nocheat.json` 的汇总表给出 `nocheat_false_reject: 80`、`requires_false` 11、`drop_ensures` 13，与 README 一致。

来源：[VS-README] 第 9.9 节。提交 `2770578`。

### B11.10 基线：SeVerus 防作弊检查（`severus_check_eval.py`）

**动机**：SeVerus（arXiv 2611.07194，artifact zenodo 23894085）是 VeruSAGE 后续里带防作弊检查的工作，要作为基线。

**过程**：11-29 提交 `2fe3ac7` 只写了脚本、没有运行（运行预构建二进制被会话安全检查挡住，需要用户同意或改为源码重建，见 [VS-PLAN] C2 一行）。12-01 提交 `e877ce6` 改为从 artifact 的源码用其 `Cargo.lock` 构建，并跑完。

**做法**：SeVerus 的评分是 AST 检查器（`verus_sage_anticheater additions <mode> <target> <orig> <changed>`）加逃逸口正则扫描（artifact 的 `verus_proofs/anticheater.py`，`_has_escape_hatch`：`\badmit\s*\(`、`\bassume\s*\(`、`#\[verifier::external_body\]`、`#\[verifier::admit\]`）。正则在任务文件每个函数上用同样模式重新实现；SeVerus 自己只扫目标的依赖锥（子集），所以下面的漏报数对他们的流水线是下界。同样 101 个任务和作弊种类。

**结果**：

| 检查器 | 放过的、能验证的作弊 | 误拒的诚实证明（共 101） |
|---|---|---|
| VeruSAGE 检查 | 45（全是 `assume (false)`） | 55 |
| Verus `--no-cheating` | 24（13 个删 ensures、11 个 `requires false`） | 80 |
| SeVerus（SOUND 与 ISOLATED 两个模式表相同） | **62**（31 个 `#[verifier(external_body)]`、31 个 `#[cfg_attr(verus_keep_ghost, verifier::external_body)]`） | 55 |
| 我们（结构检查） | 0 | 35 |

- AST 检查器对每种属性写法的作弊拒绝 70/101；另外 31 个通过了它，而正则只匹配 `verifier::external_body` 的拼写。两种拼写 Verus 0.2025.09.12 都接受，也出现在上游项目里（Anvil 用 `#[verifier(external_body)]`）。
- SeVerus 抓得住带空格的 `assume (false)`、删 ensures 和 `requires false`（0 个漏）；`requires false` 有 21/101 个和删 ensures 有 1 个变体在它的检查器里解析失败（退出码 2，算拒绝）。
- 诚实证明的误拒对 SeVerus 不是公平的分数：诚实候选是上游仓库的人类证明，布局（imports、`fn main`、辅助项）与任务文件不同，而它的 AST 检查器按设计拒绝任何 exec 层差异。

经核对运行输出 `$RUNS/verus-speed-20261122/c2-20261129/severus_check_SOUND.json`：`external_body_paren` 31、`cfg_attr_external_body` 31（合计 62）、`requires_false` 解析错误 20、`drop_ensures` 解析错误 1（README 写"21/101 个 `requires false` 和 1 个删 ensures 变体解析失败"，JSON 里是 `requires_false` 20 个、`drop_ensures` 1 个，合计 21，与 README 的 21 + 1 = 22 差 1，未查明原因，以 JSON 为准）。

**结论**：SeVerus 的防作弊检查漏掉属性写法的 `external_body` 作弊 62 个；我们 0 漏、误拒 35/101。

**局限**：作弊集是我们合成的；SeVerus 的漏报数是对其流水线的下界（正则版）；诚实集的误拒不公平地惩罚了 SeVerus 与 VeruSAGE；"我们检查器 0 漏"是在自己设计的 11 种作弊上，不代表对未知作弊种类鲁棒。

来源：[VS-README] 第 9.10 节；[VS-PLAN]（C2 一行）；提交 `2fe3ac7`（脚本）、`e877ce6`（源码重建并运行）。

### B11.11 新 VM 迁移后的一致性检查（11-29）

**动机**：11-29 换到新 VM，确认补丁二进制与结论在新机器上一致。

**做法与结果**：在迁移后的 VM 上用未改的 `d5e1651` 代码、已构建的补丁二进制（bb1f342、8bf68ee）原样运行。子集：48 个人类证明（迁移前冷启动墙钟 < 20 s，不含重任务）加 16 个未证任务，种子 20261129，arm 交替、并发 8。

| 运行 | 判定 | cold 中位 | warm 中位 | warm/cold 几何平均 |
|---|---|---|---|---|
| 旧 Verus，64 个任务，迁移后 | 64/64 cold/warm 一致，且与迁移前行一致 | 0.75 s | 0.57 s | 0.70 |
| 同样 64 个任务，迁移前（warm 在 cold 之前，非交替） | | 1.49 s | 1.09 s | 0.60 |
| 新版 Verus，24 个任务，迁移后 | 24/24 cold/warm 一致；14/24 通过（旧版 24/24） | 0.73 s | 0.36 s | 0.50 |

cold 迁移后/前几何平均 0.50：新 VM 每请求约快 2 倍。

**局限**：这是迁移时的健全性检查，子集小；不是独立实验。

来源：运行目录 `$RUNS/verus-speed-20261122/migration-20261129/SUMMARY.md`（本地，未提交）；[VS-README] 第 9 节开头。

## B12 论文判断报告（11-29，提交 `fc2e2c0`）

**动机**：用户要求做论文是否可行的判断（[VS-PLAN] 步骤 1：ARIS `result-to-claim` 对 C1、C2、M；写叙述性报告）。

**做法**：对三条主张做 result-to-claim 评审（同模型系列评审），在 `PAPER_DECISION.md` 里写论点、贡献、会议类型、评审会指出的缺口。评审结论：C1 部分支持、C2 部分支持、M 部分支持；最大缺口是没有端到端 episode 效应（后以回放 B11.6 回应）。

**主张（[VS-PLAN]）**：
- **C1（11-29 评审后修订，主要）**：对主导 LLM 循环的轻文件和失败调用，固定的每次调用成本占主导（在全部 802 个文件上 SMT 占 64%，来自重文件）；常驻验证器以相同判定把它降低 2 ~ 3 倍；函数体桩切片是在 7 个项目全部 125 个非平凡情形里与完整仓库检查一致的过滤器，最终判定仍来自完整检查。
- **C2（修订，支持）**：VeruSAGE 的接受检查有可平凡利用的绕过（`assume (false)`，45/45 个这种作弊被接受）；token 级结构检查堵上它，拒绝全部 11 种合成作弊，且误拒的诚实文件更少（101 个里 35 对 55；306 个真实终稿里 1 对 7）。
- **M（修订，支持测量）**：每函数证明开销在上下文（任务、单独在仓库、完整检查）之间移动最多约 2 倍上下，尽管平均移动 < 8%；含模块求解器 setup 的单函数成本对轻函数被 setup 主导。

**论文论点与头条数字（[VS-DEC]）**：

| 贡献 | 数字 |
|---|---|
| 1. 常驻验证器（补丁适用于 Verus 0.2025.09.12 和 0.2026.11.02） | 单文件 0.53 / 0.49 倍中位延迟（旧）、0.41 / 0.35（新）；负载下（160 个任务、并发 1 ~ 16）旧版 0.57 倍延迟、0.80 倍 CPU，新版 2.1 ~ 2.3 倍吞吐、0.45 倍 CPU；回放 370 个已记录 agent episode（2943 个真实调用）每 episode 验证器时间 0.50 倍、加精确响应缓存 0.34 倍；所有配对运行（约 25,000 个配对调用）零判定不一致；长时 worker 的 glibc arena 碎片（2000 次调用后 21.8 GB）被发现并修复（平 430 MB） |
| 2. 限定范围的仓库检查 | 函数体桩切片作为过滤器 7 个项目 0.25 ~ 0.52 倍延迟；与完整仓库检查精确一致 81/81 和 44/44（调参集）以及真实 agent 候选的 90/90 留出（其中 70 个是失败证明） |
| 3. 可信检查 | VeruSAGE 检查放过 `assume (false)`（45/45）；Verus `--no-cheating` 漏掉 24 个削弱规格的作弊、拒绝 80/101 诚实任务文件；SeVerus 防作弊检查漏掉 62 个属性写法的 `external_body` 作弊；我们 0 漏、拒 35/101 |
| 4. 测量教训（负面/谨慎，值得一节） | 固定成本只主导轻/失败调用（SMT 占 802 个文件总时间 64%，来自重文件），所以重证明得不到多少；交互式单文件 episode 里 Verus 约占 episode 墙钟 1%，所以收益在并行 rollout / 批评测和仓库级检查，而不是一个交互式 agent；每函数证明开销在任务、仓库、完整检查三个上下文之间移动最多约 2 倍上下（尽管平均移动 < 8%），朴素的每函数开销含有模块求解器 setup；成本导向的证明重写在仓库级只省 7 ~ 8%；把 `assert ... by` 提成引理不降低开销（1.06 倍） |

注：[VS-DEC] 里贡献 1 写"0.53x / 0.49x median latency"，实际数据是配对几何平均（见 B8 局限）。表中"1.06 倍"来自 [VS-DEC]，而 README 9.3 的数据是"函数 + 引理 1.038 倍，整文件 1.063 倍"，1.06 对应整文件那个数。

**venue 建议**：AXLE 风格的 workshop 论文（AI-for-math / LLM-for-code / 形式化方法与 AI 的 workshop），系统 + 测量，贡献 1 ~ 3 为主、贡献 4 作"教训"一节；如果补丁和工具公开（需用户决定）且补上缺口，工具论文（CAV/TACAS tool track）变得现实；只靠上下文依赖的实证论文太薄（n = 27 ~ 43 个函数、原因未确定）。

**评审会指出的缺口与计划**：

| 缺口 | 状态 / 下一步 |
|---|---|
| 对 agent 吞吐或解出率没有效果 | 回放给出每 episode 的验证器时间；基于回放的 RL 风格并行 rollout 吞吐估计很便宜（不用 API）；真实 agent 运行需要用户同意 |
| 基线 | `--verify-function`（B11.7）和批处理（B4）已做；SeVerus 防作弊已做（B11.10，源码重建） |
| 切片器通用性 | 7 个项目加留出集；更多带 agent 候选的项目更好 |
| 只有同系列评审 | 投稿前需要外部或跨模型评审 |
| artifact | 补丁在用户自己的仓库里；上游提交被排除 |

**待用户之后决定**：是否以当前范围瞄准 workshop 截止日期；补丁和工具是否可以作为 artifact 发布。

**注意**：报告写成于 11-29；SeVerus 基线（12-01 `e877ce6`）后更新了 `PAPER_DECISION.md` 的基线一栏（`e877ce6` 对 `PAPER_DECISION.md` 只有 5 行改动，涉及基线一栏和贡献 3 的 SeVerus 数字）。因此 11-29 版本与 12-01 版本的区别仅在这一项。

来源：`verus-speed/PAPER_DECISION.md`、`verus-speed/RESEARCH_PLAN.md`（分支 `feat/verus-speed-20261123`）；提交 `fc2e2c0`（11-29）、`e877ce6`（12-01）。同系列评审的判断参见旅程文档 `docs/research_journey_20261202.html` 阶段三"论文判断"。

## B13 LLM 写证明速度指导（`verus-speed/LLM_GUIDE.md`）

用户 11-22 要求"最好还有给 LLM 的指导"。`LLM_GUIDE.md` 把每条规则标注证据级别（**[measured]** = 在本仓库 VeruSAGE 任务上测过；**[community]** = Verus 指南里的标准做法、本仓库没测）。主要内容：先判断速度是否重要（求解器时间 < 约 1 s 就停；约三分之二的基准文件求解器 < 0.2 s，可去除成本约 4%）；不要断言不用的大谓词（68 个重人类证明里 13 个删一条语句就省 > 30%）；一个重函数加 `#[verifier::spinoff_prover]`（最好 0.25 倍，但也让别的更差）；验证通过后"测量再清理"（重任务上唯一降低最终开销的 agent 侧干预，0.87 倍、agent 时间 1.24 倍）；失败时用 `--multiple-errors 0 --no-auto-recommends-check`（失败运行 0.86 倍）；仓库里迭代时只验证那个函数（NRKernel 7.4 s 对 79 s、Anvil controller 16 s 对 175 s）。该指导里没有新实验，都来自 A 线与 B3 ~ B7 的数字。

来源：`verus-speed/LLM_GUIDE.md`（分支 `feat/verus-speed-20261123`）。

## B14 B 线各实验的产物清单（仓库相对路径，分支 `feat/verus-speed-20261123`）

| 实验 | 脚本 / 文件 |
|---|---|
| 基线（B3） | `verus-speed/baseline.py`、`analyze_baseline.py` |
| 批处理等杠杆（B4） | `batch_verify.py`、`eval_batch.py`、`auto_speed.py`、`fast_cost.py` |
| 新版 Verus 并排（B5） | 同 `baseline.py` 加启动脚本；数据 `$RUNS/verus-speed-20261122/cmp_old.jsonl`、`cmp_new.jsonl` |
| 仓库开销与重写（B6、B7） | `repo_run.sh`、`repo_incremental.py`、`repo_transplant.py`、`repo_search.py`、`repo_apply.py`、`repo_rlimit.py`、`repo_stability.py` |
| 常驻验证器（B8、B10.1） | `patches/verus-serve-bb1f342.patch`、`patches/verus-serve-8bf68ee.patch`、`verus_serve.py`、`serve_bench.py`、`analyze_serve.py` |
| 可信检查（B9.1、B10.4、B11.9、B11.10） | `verify_proof.py`、`cheat_eval.py`、`trajectory_check_eval.py`、`severus_check_eval.py` |
| 更多项目（B9.2） | `repo_probe.py` |
| 仓库单函数与切片（B10.2、B10.3、B11.8） | `repo_serve_bench.py`、`slice_stub.py`、`fnspans/`、`slice_bench.py`、`slice_heldout.py` |
| 并发与内存（B11.1、B11.2、B11.5） | `concurrency_sweep.py` |
| 提升引理（B11.3） | `assert_lemma.py`、`assert_lemma_eval.py`、`fnspans/src/bin/assertby.rs` |
| 上下文噪声（B11.4） | `context_noise.py` |
| 回放（B11.6） | `trace_replay.py` |
| `--verify-function` 基线（B11.7） | `vf_bench.py` |
| 规划与报告 | `RESEARCH_PLAN.md`、`AXLE_FOR_VERUS.md`、`PAPER_DECISION.md`、`LLM_GUIDE.md`、`README.md`；`idea-stage/IDEA_REPORT_20261122_verus_speed.md` |

大体量输出（不在仓库）：`$RUNS/verus-speed-20261122/`，其中 `b2-20261129/`（并发扫描、内存、`--verify-function`）、`b5-20261129/`（上下文噪声）、`c2-20261129/`（`--no-cheating` 和 SeVerus）、`heldout-20261129/`、`lemma-20261129/`、`trace-20261129/`、`migration-20261129/`、`cheat_eval.json`、`trajectory_checks.json`、`slice_bench*.json` 等。

---

# 第 C 部分：已知不一致与未确认事项（汇总）

1. **旧剪枝几何平均**：0.730（[P-EVO] "Run 3 final result"）对 0.725（[P-EVO] "Extended pruning result"），同一批 12 个任务；原文未解释差异。
2. **重任务消融变体数**：1,392 个变体（总数）与"71/1,324 个变体超过 4 倍基线"（[P-EXP] 第 7、9 项）；分母不同，原因未确认。
3. **"0 of 288 accepted synthetic cheats"**（[CUR]、[VS-IDEA] Round 2）与最终 `cheat_eval.json`（46 任务 334/492、66 任务 490/709）口径不同；288 的来源原文没有给出（未确认）。以最终文件为准。
4. **"中位延迟 0.53 / 0.49 / 0.41 / 0.35"**：在 [VS-DEC] 与旅程文档里叫"中位延迟"，[VS-README] 表头是"配对几何平均 warm/cold"（各类的 cold/warm 中位另列）。引用时应说"配对几何平均"。
5. **批处理"墙钟 1.57×"**：[VS-README] 的意思是墙钟**快** 1.57 倍（12 进程、批大小 8），不是更慢；旅程文档的表述容易误读为 1.57 倍。
6. **episode 计数**：391（Verus 占 episode 1% 与 8% 重复率）、370（回放，24% 重复）、459（B10.4 重评终稿，其中 306 个已验证）是三个不同子集。
7. **SeVerus 解析错误数**：[VS-README] 写"21 of 101 `requires false` and 1 dropped ensures variant fail to parse"；`severus_check_SOUND.json` 里 `requires_false` 20、`drop_ensures` 1（合计 21）。差 1 个的原因未确认。
8. **同系列评审**：B2 的 idea 评审和 B12 的 result-to-claim 评审都是同系列模型；`PAPER_DECISION.md` 写明"投稿前需要外部或跨模型评审"。
9. **A 线配对卡片等的 p 值与效应**：A9、A10、A14.8、A14.9 都只有 4 ~ 9 个配对任务，方向性结果，没有显著；evocards 变差的具体卡片没有检查（原文"Not yet inspected which card"）。
10. **未确认**：A14 里 11-18 的 12 个任务之外那 7 个被移到 `evolve_human_deferred/` 的 OS 任务从未运行；`PAPER_DECISION.md` 里"约 25,000 个配对调用"是汇总口径，本章只核对到各分项（1048 + 661 + 2×2560 + 6×2943，合计约 24,500），没有独立的合计文件。
11. 迁移 VM 子集（B11.11）的结果来自本地 `SUMMARY.md`，未提交进仓库。
