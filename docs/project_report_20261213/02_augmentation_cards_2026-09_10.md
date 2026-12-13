# 第 2 章　Skill learning 主线（下）：轨迹增广、卡片与检索，2026-09-01 至 2026-11-05

> 本章是[项目完整汇报档案](README.md)的一部分。

本章覆盖这段时间内仓库里记录过的全部实验。9 月初的主题是"怎么衡量一条证明轨迹有没有进展"，随后分成两条线：用 Qwen 做长预算扩展测试，以及用 DeepSeek V4 Pro 做"轨迹增广 + 技能卡片"。10 月的主线是把增广流程扩到 38 个训练题，并反复检验"卡片到底有没有用"，到 10 月下旬转为研究卡片的组织形式和索引写法。11 月 1 日到 11 月 5 日仓库里没有任何提交或实验记录（最后一个提交是 10 月 28 日，下一个是 11 月 7 日的证明时间研究，属于下一章）。

## 0. 阅读说明

**记号约定。**

- `$RUNS/<目录名>` 表示实验运行目录（不入库，放在外部的运行根目录下）。
- 来源路径都是仓库相对路径；注明了分支的，是只在该分支上存在的文件。读取方式：`git show origin/<分支>:<路径>`。
- 费用数字都是"按账本估算的 API 费用"，不是发票。
- "dual pass / 双验证" 指同一份候选证明同时通过 Verus（形式化验证器）和 Lynette（检查证明改动有没有动到可执行代码、规格的保真检查）。
- 评测集合：固定划分为 train40（40 题训练）、validation20（20 题验证）、test20（20 题封存测试）。本章的"验证"几乎都是 validation20；它在 10 月里被反复用来开发，已经不是没接触过的确认集。封存的 test20 在本章所有新方法实验中都没有被打开。
- 项目缩写：AC = Anvil 控制器（Kubernetes 控制器证明），AL = Anvil 库，IR = IronKV。
- trace / 轨迹：agent 解一道题的完整对话和工具调用记录。checkpoint / 检查点：轨迹中某个中间代码状态。
- 续跑（continuation）：从某个检查点起开一个新会话继续解题，新会话看不到原来的对话前缀。
- hint：由 teacher（能看到已验证最终证明的模型）写的、不直接给答案的提示。
- 卡片（card）：一小段带触发条件、动作、理由、验证方法、不适用情形的经验文字。
- Executive：放在 skill 开头、给解题 agent 的通用工作规则文件。
- SkillOpt：用 LLM 从训练轨迹里分析成败、提出对 skill 文本的修改、再经验证闸门筛选的优化框架。学习对象是文本，不是模型权重。
- 记录里出现的"独立审查"，指另一轮独立的审核读取（卡片、轨迹、合同），不是新的实验。

**本章的一个总体事实。** 这段时间里没有任何一个实验证明"轨迹增广得到的卡片能稳定提高新题成功率或降低成本"。最接近的正面信号是 validation20 上 31/40 → 32/40（差 1 次，置信区间包含 0 和负值）。多数"提速"结果在更大样本或重跑时缩小或消失。下面每个实验都会写清楚这一点。

---

## 1. 总览表

| 编号 | 日期 | 实验 | 核心数字 | 结论一句话 |
|---|---|---|---|---|
| E1 | 9-08 | 双格式轨迹解析器 | 258 份旧日志 + 1,399 份结构化轨迹可读 | 数据管道，非实验结果 |
| E2 | 9-08 | 验证器门控 Patch-F1 进度度量审计 | 99 条成功轨迹 427 个检查点；AUC 0.889 | 可作描述性进度指标；验证器档位必须保留 |
| E3 | 9-08 | Anvil borrowing 进度图 | 16 个状态 | 解释性案例 |
| E4 | 9-08~09 | 输出 token 覆盖 + 贪心剪枝试点 | 18 次验证器调用；删去 12/22 行 | 单题案例，事后分析 |
| E5 | 9-10 | Qwen3.8 六题长预算（64k） | 1/6 | 更多预算没救回难题 |
| E6 | 9-11 | Qwen3.8 六题统一 128k | 3/6 | 不单调；环境修复混杂 |
| E7 | 9-11~12 | Qwen3.8 128k 三次 rollout，pass@3 | 3/6、3/6、5/6；pass@3 = 5/6 | 题间差异大；send 题 0/3 |
| E8 | 9-12 | GLM-5.3 对 Qwen3.8 六题对比 | GLM 5/6 对 Qwen 3/6、3/6、5/6 | 描述性，非受控 |
| E9 | 9-11~13 | 两题三组 checkpoint 续跑（完整 F / 精简 F / 无参考） | 24/24 双验证 | 有参考组沿用原策略，无参考 IR 出现替代路线 |
| E10 | 9-14~18 | 带初始 skill 的 hint v1/v2 续跑 | v1 18/19，v2 18/19 | 成功率不等于信息量 |
| E11 | 9-19 | 匹配的无 hint 续跑 | 19/19 | hint 无明显增益，也不能说有害 |
| E12 | 9-22 | hint 可见的 SkillOpt 分叉卡片诊断 | 6 张提议 → 4 张卡 | 机制在原轨迹里都已出现 |
| E13 | 9-22 | 成本感知的整题 vs 检查点聚焦提卡 | B 4 张、C 4 张 | 一个样本，不是方法排名 |
| E14 | 9-17~22 | 混淆（obfuscation）/ 认证改写原型 | 3 个谓词连续改写通过；12 个 AC 文件中 10 个可覆盖 | 工程可行，未证明变难或有训练价值 |
| E15 | 9-23 | 匹配的原始卡 vs 增广卡 validation20 评测 | 计划 200 次，实际记录 8 次后停 | 因 trace 保真度标记而停止审计 |
| E16 | 9-26 | 证据感知卡库 + 自主检索小试验 | 两条件都 1/3 | 无增益；检索暴露不均 |
| E17 | 9-26 | 冻结 IR 卡片的检查点机制诊断 | 18/18 通过 | 局部提醒有用；不能证明增广优于原始 |
| E18 | 9-26~29 | 论文方向、消融矩阵与组会 | — | 计划与对齐，非实验 |
| E19 | 10-01 | 40 题实验计划与预算设计 | — | 计划与代码审计 |
| E20 | 10-01~02 | DeepSeek train40 1800 秒重跑 | 39/40 | 与历史 23/40 的差别混杂了工具链和预算 |
| E21 | 10-02 | 四条件增广主实验（第一版） | 评测 0 | 与组会方法对不上，已停止 |
| E22 | 10-02 | train39 进展平台与回退统计 | 38 题；平台 37 段；回退标记 40 个 | 描述性统计 |
| E23 | 10-03 | 纳入辅助引理的进度修复 | 25 个辅助组件 | 修正一个盲区 |
| E24 | 10-03 | 可替换检查点选择器 + 原生 SkillOpt 卡片适配器 | 40 源 × 3 点 = 120 个种子 | 工程开发，未花钱评测 |
| E25 | 10-06~07 | 38 源 hindsight 分叉 + 原生卡片 + validation20 四条件 | 31/40、31/40、31/40、32/40 | 提升不确定；增广成本更高 |
| E26 | 10-07 | 紧凑索引与一次真实 trace 演示 | 索引字节 −45.8% / −46.7%；1 次演示通过 | 工程验证 |
| E27 | 10-08~09 | 卡片修正 + 短索引 + 标准库权限，完整 validation20 | 15/20 → 16/20 | 组合改动，不能拆分归因 |
| E28 | 10-09 | 检索机制审计与"可选检索引导"对照 | 16/20 → 13/20 | 负面结果 |
| E29 | 10-09 | 依据轨迹的任务范围与诊断优先修复 | 4 个本地探针 | 机制成立，模型是否遵守未测 |
| E30 | 10-09~10 | diagnostic-first Executive：精选六题试点、完整 80 次（中断）、完整重跑 | 9/12 → 11/12；14/20 → 15/20 | 试点提速在全量上没有复现 |
| E31 | 10-10 | 冻结检查点的卡片暴露四臂诊断 | 3/4、3/4、3/4、2/4 | 搜索工具零调用；"读到"≠"用对" |
| E32 | 10-10 | 成功/超时 token 普查与结果综合 | 304 条记录：234 成功、70 超时 | 汇总与口径澄清 |
| E33 | 10-10~11 | DeepScientist 自主研究试点 | 四臂各 6/8 | 无成功率分离 |
| E34 | 10-11 | 十月卡片与轨迹的归档发布 | 208,842 个路径 | 数据发布 |
| E35 | 10-11~14 | 卡片组织：扁平 78 卡 / 聚类整篇 / 聚类按需 | 13、14、14、14（/20） | 无稳定优势 |
| E36 | 10-15~22 | 提示链提卡与七臂比较（10 张卡） | 12/16 到 14/16 | 新内容略好，表示形式无一致优势 |
| E37 | 10-24~28 | 索引 v2、主文 G1、前提句 G2 | 5/8→6/8；9/12→10/12；10/12→8/12 | G2 不保留；G1 仅作暂定基线 |

---

## 2. 9 月上旬：轨迹解析与"进展"度量

**背景与动机。** 7、8 月的路线（InfoGain、整篇 skill 演化、SkillOpt）都缺一个能回答"这条轨迹这一步到底有没有往前走"的度量。9 月 8 日起，用户明确 trace 分析、skill 学习、自我演化是并行工作流，当前重点是 trace 分析；InfoGain 降为离线辅助。

### E1. 双格式轨迹解析器（9-08）

- 动机：历史上有两种轨迹格式。旧的 Sonnet 4.5 终端日志只保留输入和最终源码，中间编辑是渲染后的文字，不能精确还原；新的结构化运行（`conversation.json`、事件流、快照、桥接账本）可精确还原每个候选。需要一个统一的数据契约，并且不能把两种保真度悄悄混在一起。
- 做法：新分支 `feature/trajectory-progress-parsers-20260908`，两个适配器输出同一种 `verus-trajectory-v1` 记录，字段里明确标出 `source_format` 和 `reconstruction_fidelity`。本次只提取证据，不打分。
- 数据盘点：可读的标准 Sonnet 4.5 训练日志 258 份（Anvil 104、IronKV 154）；外部 SkillOpt 运行树下的结构化预测目录 1,399 个（快照 34,797 个），当前被忽略的运行树下另有 217 个（快照 3,628 个）。真实烟测：Sonnet 日志解析出 37 条 assistant 消息、24 次报告的代码编辑、9 次其他工具调用、22 次验证器调用，并保留"部分保真"警告；结构化烟测找到 19 个精确候选快照，哈希全部出现在事件流中。
- 测试：聚焦测试 12/12 通过；全仓库 113 通过、2 个旧有的 Trace2Skill 供应商运行时哈希失败（该分支没有改那块代码）。
- 结论：产出数据契约；风险是把不同保真度的轨迹当作等价比较。
- 局限：本机的运行根目录当时指向仓库内部，需要改到外部才能产出正式结果；schema 尚未在分层抽样上冻结。
- 产物：分支 `feature/trajectory-progress-parsers-20260908`，提交 `cffd026`（docs/代码："add dual trajectory parsers"）；烟测输出在 `$RUNS/skillopt-verusage/trajectory-parser-smoke-20260908-v3/`。
- 来源：`research_memory/projects/verus_self_evolving/decisions/20260908-042154-dual-trajectory-parser-branch-and-data-contract/ENTRY.md`；`research_memory/CURRENT.md` "Dual Trajectory Parser Branch"。

### E2. 验证器门控 Patch-F1 进度度量审计（9-08）

- 动机：需要一个离线指标，描述一个检查点比起点"更接近已验证的最终证明"的程度，并且在同一题有不同合法证明时不翻车。
- 指标定义：对起点 B、检查点 C、已知的已验证最终参考 F，把规范化后的"新增/删除行"做成多重集 A(B,C) 与 A(B,F)，patch F1 = 它们重合部分的调和平均。最终的进展值不是加权标量，而是字典序键 `(verifier_tier, patch_f1)`；验证器档位 0 = 编译失败或未解析，1 = 证明失败，2 = 验证通过。
- 做法：只用固定 80 题里 train 部分的 160 条精确结构化运行（101 条解出、59 条未解出）。主要时间序列审计用其中 99 条解出且至少有两个不同验证检查点的轨迹，共 427 个检查点（79 条 Anvil、20 条 IronKV）。对照指标：整文件相似度、归一化编辑距离、最终补丁召回、单独的验证器档位。评估项：与检查点顺序的 Spearman 相关、终点是否唯一最大、换另一份合法证明当参考时曲线是否一致、留一轨迹的终点结果 AUC、通过边界的方向。
- 结果：

| 指标 | 与顺序的 Spearman | 终点唯一最大占比 | 跨参考曲线 Spearman | 结果 AUC |
|---|---:|---:|---:|---:|
| 整文件相似度 | 0.936 | 0.970 | −0.632 | 0.520 |
| 相对编辑进度 | 0.945 | 0.970 | −0.491 | 0.805 |
| patch recall | 0.964 | 0.909 | 0.953 | 0.892 |
| patch F1 | 0.964 | 0.970 | 0.954 | 0.889 |
| 仅验证器档位 | 0.758 | 0.677 | 无 | 无 |

  - 按项目：Anvil 79 条 Spearman 0.967，IronKV 20 条 0.954。
  - 终点分数中位数：99 条解出轨迹 0.472，19 条可用的未解出轨迹 0.041。
  - 在 100 次"失败到通过"的转移上，patch F1 单独 98 次上升、1 次持平、1 次下降；4 次"通过到失败"的回退里，patch F1 只有 3 次下降，另一次（IronKV：删掉一个有效的序列相等辅助、换成失败的显式量词）patch F1 反而上升。验证器档位在 4/4 回退和 100/100 前进上方向都对。
  - 进度单元测试与解析器测试 19/19 通过；全仓库 120 通过、2 个旧的供应商哈希失败。
- 结论：把"验证器档位 + patch F1"作为暂定的描述性进度指标；整文件相似度和直接编辑距离不能单独用，因为同题换一份合法证明就会反向。验证器门控是必须的（那个 IronKV 回退是直接证据）。
- 局限：这是描述性试点，不是因果奖励验证；patch F1 依赖参考，绝对值只在同题内可解释；编译失败和"未解析"被合在档位 0；Sonnet 终端日志必须先精确重建中间源码才能打分；可用的未解出对照只有 19 条。下一步是对分层小样本做盲人工标注一致性审计，之后才能用于增广或路由训练。
- 产物：分支 `feature/trajectory-progress-parsers-20260908`，提交 `8a9eb84`（"verifier-gated progress metric"）；图 `$RUNS/skillopt-verusage/trajectory-progress-audit-fixed80-train-20260908-v1/figures/verifier_gated_patch_f1_ironkv_regression_v2.png`；检查点表 427 行。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260908-091848-verifier-gated-patch-f1-progress-metric-audit/ENTRY.md`（"Results"、"Interpretation"）；`research_memory/CURRENT.md` "Verifier-Gated Patch-F1 Progress Metric"。

### E3. Anvil borrowing 进度图（9-08）

- 用固定 test-20 里的 `AL__leads_to_by_borrowing_inv`（GLM-5.3 S2 轨迹）画"验证器门控 patch F1"曲线：16 个不同候选哈希都有精确的快照与 Verus 结果锚点；曲线显示空证明体失败、语法/证明失败交替、临时去证明一个更强的嵌套后缀命题，最后转向有辅助引理链的通过。
- 限制：这是 test-20 的任务，仅作定性说明，不得进入度量选择、阈值调整或增广。GLM Trace 那一例只有 2 个不同的验证器锚定状态，太稀疏画不成过程图。
- 产物：提交 `4dbc6b9`、`3b7c1d6`、`21b896c`（同一分支）。
- 来源：`research_memory/CURRENT.md` "Anvil Borrowing Proof Progress Figure (2026-09-08)"。

### E4. 输出 token 的证明覆盖与贪心剪枝试点（9-08~09）

- 动机：问"以验证器调用为采样点、以累计输出 token 为横轴、以对'经验证剪枝后最终证明'的行覆盖为纵轴，能不能看出搜索停滞"，同时避开输入 token 累积带来的混淆。零假设：贪心删除找不到可独立删除的行。
- 做法：同一条轨迹（fixed test-20、`AL__leads_to_by_borrowing_inv`，GLM-5.3 S2）。对最终证明体里新增的非空行按源码顺序做贪心删除，只有重新跑 Verus 通过才接受删除；最后用 Verus 与 Lynette 复核保留版本。账本没有时间戳，用结构化的 `input_item_types` 的函数调用计数差对齐验证器调用与累计输出 token。
- 结果：
  - 18 次实际验证器调用，对应 16 个唯一代码状态（两次重复调用保留为单独点）。
  - 完整账本的输出 token 总计 15,379；第一次验证成功是第 16 次调用，累计 14,474；其后两次通过后的验证调用再耗 905。
  - 贪心不动点剪枝删去 22 个非空目标证明行中的 12 个（54.5%），保留版本通过全新的 Verus 与 Lynette。被删的 12 行里 7 行是 assert（58.3%），另外 5 行是 2 个 let 绑定、2 个控制流行、1 个块分隔符。共 54 次新的 Verus 试删。
  - 严格定义下有 5 段"有输出 token 消耗、覆盖与验证档位都不变"的停滞段，最长是第 9~12 次调用：2,561 token，覆盖 70%，档位 1；覆盖曾经从 70% 暂时降到 60% 才成功。
  - 聚焦测试 17/17 通过。
- 结论：单个例子上，用"验证器调用 + 输出 token + 剪枝参考覆盖"能把长平台与真正构造区分开。
- 局限：这是行召回，不是语义等价；贪心剪枝不保证全局最小；仅对 test-20 的一个例子做事后分析，不能用来调参。下一步是在训练集分层样本上套用冻结的指标并做人工一致性审计。
- 产物：分支 `feature/trajectory-progress-parsers-20260908`（也是 `origin/main` 的头），提交 `3366229`（"Add verifier-call proof coverage analysis"）；输出在 `$RUNS/skillopt-verusage/trajectory-progress-anvil-borrowing-outputtokens-pruned-20260908-v1/`；脚本 `scripts/analyze_proof_progress.py`、`src/verus_self_evolve/proof_progress.py`。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260908-215823-verifier-call-output-token-proof-coverage-and-greedy-pruning-pilot/ENTRY.md`；`research_memory/CURRENT.md` "Output-Token Proof Coverage And Greedy Pruning Pilot (2026-09-09)"。

---

## 3. 9 月中旬：Qwen3.8-27B 六题长预算扩展

**共同背景。** 8 月的四模型 test-20 里，Qwen3.8-27B 在 blank/S1/S2 三个条件下只解出 3/5/6 题（20 题里）。这一组实验问：如果把 token 预算和时间大幅放宽，Qwen 能解出多少之前解不出的题？S2 是 8 月 SkillOpt 被接受的技能（SHA-256 `1549611562e3…`）。三次运行共用同一批六道题，来自固定 test-20，所以全部是"反复使用的 test-20 诊断"，不是新的留出验证，也不是 S2 的因果对比。

| 题号（缩写） | 任务 | 选取理由 |
|---|---|---|
| bf1053a7… | AL `leads_to_shortcut_temp` | 此前晚期、不稳定的成功 |
| ce0c878c… | IR `delegation_map_v::impl4::empty_key_range_is_consistent` | 此前晚期、不稳定的成功 |
| 4e372ec4… | AL `leads_to_by_borrowing_inv` | 一贯未解出/停滞 |
| 0a8f681e… | AC `vreplicaset_controller … lemma_list_pods_request_returns_ok_list_resp_containing_matching_pods` | 一贯未解出/困难 |
| a31ea1f8… | IR `marshal_v::impl3::lemma_serialize_injective` | 一贯未解出但有积极编辑 |
| 826687f9… | IR `single_delivery_model_v::impl2::send_single_cmessage` | 一贯未解出/困难 |

模型与环境相同：Qwen3.8-27B BF16，tensor parallel 4（4 张 GPU），4 个并发 actor，上下文 262,144 token，独立 Verus + Lynette 判定。分支 `run/qwen38-scaling6-20260910`。（9-24 之后用户明确不再使用本地 GPU，所以这是最后一批 Qwen 运行。）

### E5. 64k 长预算诊断（9-10）

- 做法：每题停止条件 = 首次验证通过、3,600 秒、或 64,000 累计输出 token。对 8k/16k/32k/64k token 与 600/1,200/2,400/3,600 秒做检查点分析。此前专门加了每题 token 上限的代码（`b516e90`）。
- 结果（运行于 9-10~11，2026-09-11 05:15 UTC 结束）：6 题里只解出 1 题。

| 题 | 结果 | 停止原因 | actor 秒 | 保留结果的输出 token | 完整账本输出 token |
|---|---|---|---:|---:|---:|
| `AL__leads_to_shortcut_temp` | 解出 | 验证通过 | 2,552 | 62,247 | 62,247 |
| `IR…empty_key_range_is_consistent` | 未解 | 3,600 s | 3,600 | 37,515 | 55,171 |
| `AL__leads_to_by_borrowing_inv` | 未解 | 3,600 s | 3,600 | 27,740 | 41,694 |
| AC list-pods 题 | 未解 | 3,600 s | 3,600 | 35,330 | 35,763 |
| `IR…marshal_v::impl3::lemma_serialize_injective` | 未解 | 3,600 s | 3,600 | 24,685 | 41,522 |
| `IR…send_single_cmessage` | 未解 | 64k 上限 | 2,587 | 64,000 | 64,000 |

  完整桥接账本记录 239 次上游请求、300,397 输出 token、零 provider 错误；保留结果的输出 token 合计 251,517，差 48,880 token 来自四个超时 actor 被停掉之后才返回的在途生成（真实算力成本，但不属于轨迹进展）。保真度分类：4 个 `V1_TRUNCATED`、2 个 `V2_TRACE`、无 `V0_INVALID`。
- 结论：长预算没有解出四道一贯困难的题；两个"不稳定成功"的题里只有一个再次解出（用了 62,247 token、约 42.5 分钟），另一个回退为超时。更多搜索不会单调地救回之前的成功。
- 局限：每题只有一个并发样本；此前运行已经有运行间方差；超时任务的实际消耗 token 只有"保留结果用量"这个上界，需要把事件与账本对齐才精确。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260910-222609-qwen3-8-six-task-long-context-scaling-diagnostic/ENTRY.md`（分支 `run/qwen38-scaling6-20260910`）；`research_memory/CURRENT.md`（该分支）"Qwen3.8 Six-Task Long-Budget Scaling Diagnostic"。
- 产物：分支 `run/qwen38-scaling6-20260910`，提交 `b516e90`（token 上限）、`6bb1e63`、`73a7f63`（结果）；运行目录 `$RUNS/skillopt-verusage/qwen38-s2-scaling6-3600s-64k-20260910/`。

### E6. 统一 128k 重跑（9-11）

- 动机：64k 运行之后，把每题上限提到 128,000 completion token、14,400 秒看门狗。注意：中间发现隔离 actor 里 Verus 启动有问题，提交 `25b95dc`（"Fix Verus startup in isolated actors"）修复，所以 64k 与 128k 之间不只是预算不同。
- 结果（2026-09-11 08:49:34 UTC 完成；正式运行目录带 `-retry1` 后缀，之前的环境诊断运行不算正式结果）：3/6 解出，无 actor 超时，3 个题耗尽 128k。

| 题 | 结果 | 输出 token | actor 分钟 | 保真度 |
|---|---|---:|---:|---|
| borrowing_inv | 解出 | 110,204 | 95.2 | V2 |
| marshal injective | 解出 | 11,862 | 7.8 | V2 |
| delegation_map empty_key_range | 解出 | 35,693 | 20.8 | V2 |
| list-pods | 未解 | 128,000 | 114.6 | V2 |
| shortcut_temp | 未解 | 128,000 | 118.9 | V2 |
| send_single_cmessage | 未解 | 128,000 | 132.2 | V0 |

  完整账本 244 次请求、541,759 completion token，send 题有一次无计量的上游超时，因此该条 V0/provider 无效，但其最终候选通过了 Lynette、独立 Verus 失败，没有造成误判解出。
- 结论：解出数从 1/6（64k）升到 3/6；但上次解出的 shortcut 题回退为未解，且两个新的低于 64k 的解出发生在环境修复之后。所以更多预算能暴露晚期成功，但单次随机重跑里并不单调；也不能把差异全部归于 token 缩放。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260911-103213-qwen3-8-six-task-unified-128k-rerun/ENTRY.md`。
- 产物：分支 `run/qwen38-scaling6-20260910`，提交 `e899e54`、`7c4eb22`；运行目录 `$RUNS/skillopt-verusage/qwen38-s2-scaling6-rerun-14400s-128k-20260911-retry1/`。

### E7. 128k 三次 rollout 与 pass@3（9-11~12）

- 做法：同一合同再跑两次（repeat 2、repeat 3，各四并发），共三次正式 128k 尝试，计算每题成功次数、empirical pass@1（总成功/18）和 pass@3（六题中至少成功一次的占比）。
- 结果：三次解出数 3/6、3/6、5/6，共 11 个有效解出/18 个任务尝试；5/6 的题至少解出一次，pass@3 = 5/6 = 83.3%；empirical pass@1 = 11/18 = 61.1%（若排除那一次 provider 无效失败则 11/17 = 64.7%）。

| 题 | 成功/3 | 三次输出 token |
|---|---:|---|
| borrowing_inv | 3/3 | 110,204；9,870；22,560 |
| marshal injective | 3/3 | 11,862；70,854；54,486 |
| delegation_map empty_key_range | 3/3 | 35,693；28,258；43,262 |
| list-pods | 1/3 | 128,000；128,000；114,873 |
| shortcut_temp | 1/3 | 128,000；128,000；45,839 |
| send_single_cmessage | 0/3 | 128,000；128,000；128,000 |

  三次运行合计 731 次请求、1,443,761 completion token；repeat 2 与 3 全部 V2 有效且无 provider 错误。在 64k 预算处，pass@1/pass@3 为 44.4%/66.7%；128k 处 61.1%/83.3%（用成功终点的 token 数作为保守阈值，不声称精确的首次验证 token）。
- 结论：任务层面方差很强：三个题稳定 3/3，list-pods 和 shortcut 是 1/3，send 是 0/3。严格的"三次有效尝试"口径没有完全闭合（send 第 1 次 provider 无效），这不会抬高 pass@3，但意味着轨迹集不是全部有效；若要发表，需为 send 补一次替换运行。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260911-201338-qwen3-8-six-task-128k-pass-at-3-repeats/ENTRY.md`、`PLAN.md`、`CHECKLIST.md`。
- 产物：提交 `e6e212e`（合同）、`9f8888b`（结果与图）；运行目录 `$RUNS/skillopt-verusage/qwen38-s2-scaling6-rerun{2,3}-14400s-128k-20260911/` 与聚合目录 `qwen38-s2-scaling6-128k-pass3-20260911/`；图脚本 `figures/scripts/plot_pass_at_3_scaling.py`。

### E8. GLM-5.3 与 Qwen3.8 在同一六题上的对比（9-12）

- 数据：历史最终对齐的 GLM-5.3 S2 运行在这六个题上解出 5/6，六个保留结果合计 43,031 completion token；Qwen 三次分别解出 3/6、3/6、5/6，合计 541,759、492,982、409,020 token。两个模型至少一次覆盖的是同样五题，都没解出 send。
- 局限：这只是描述性比较——GLM 是一次 600 秒运行，Qwen 是三次 14,400 秒运行、128k 上限；provider 分词器、prompt 哈希、actor 环境、reasoning 设置都不同。
- 产物：提交 `2aceaac`；对比表 `glm53_qwen38_six_task_comparison.md/.csv` 在运行聚合目录里（未入库）。
- 来源：同 E7 的 ENTRY.md "Results" 末段；`research_memory/CURRENT.md`（该分支）"Qwen3.8 128k Pass@3 Result"。
- 另见：9-30 组会转写里有人口述"Qwen3.8 从 6/20 到 17/20，归因于大幅增加 token 预算"，记录里**没有找到对应的运行或配置**；它不能与 8 月 26 日的 blank/S2/Trace2Skill 5/20、7/20、6/20 混为同一轮（`research_memory/projects/verus_self_evolving/meetings/20261001-144332-…/ENTRY.md` "Transcription and interpretation cautions"）。**未确认。**

---

## 4. 9 月中下旬：DeepSeek V4 Pro 的轨迹增广

**主线动机。** 用 hint 分叉给 SkillOpt 制造"同一道题、同一状态附近、不同选择的对比经验"，希望分析器能看到"在什么状态下哪种动作更省搜索"，写出带触发条件的卡片。固定的核心设定：模型 DeepSeek V4 Pro；训练题来自固定 train40；原始轨迹是 step_0001 的初始训练轨迹；续跑每个检查点一次、限时 600 秒；双验证（Verus + Lynette）判定。

### E9. 两题三组 checkpoint 续跑（9-11~13）

- 动机：问"给 teacher 一份已验证的最终证明（F）作参考，续跑会不会只是照抄；不给参考会不会找到不同的证明路线"。
- 做法：从 train40 里取两题——IR `set_map_union`（6 个检查点）、AL `tla_exists_and_equality`（2 个检查点），AC 题 0 个。检查点由原提取器给出（只读 verifier 事件、全局按哈希去重、排除原最终源码哈希；已通过的状态也保留）。三组、每组每检查点续跑 1 次共 8 条，共 24 条，但只有 2 道独立题。模型 DeepSeek V4 Pro，blank skill，high reasoning，600 秒。三组的起点源码 SHA 逐点一致；续跑看不到原对话前缀。

| 组别 | 给模型的参考 | 双验证通过 |
|---|---|---:|
| 完整 F | 原始最终证明 | 8/8 |
| 精简 F | 验证通过的精简证明 | 8/8 |
| 无参考 | 不给最终证明（隔离重跑的 IR 6 条 + 旧无参考 AL 2 条，不含旧的受污染 IR 样本） | 8/8 |

- 结果与观察（均为 24/24 终点通过）：
  - 完整 F 组 CP2–6 和精简 F 组 CP4/6、无参考 CP6 与原 F 逐字一致；完整 F 组有 6 条终点对原 F 的 Patch F1 = 1。
  - 无参考 IR：CP1/2/4 改为直接调用 vstd 库定理（CP2 的整个证明体只有一行 `s1.lemma_map_union_commute(s2, f);`），CP3 改成量词成员等价的辅助引理，CP5 保留见证路线并拆出辅助引理，CP6 只修宏路径兼容性。所以是 4 条出现两类替代路线，不是 4 种新数学策略。这些无参考 IR 终点对原 F 的得分：CP1/2/4 为 0，CP3 为 0.109。
  - IR CP4 的逐调用账本输出 token：完整 F 组 10,825，精简 F 组 11,605；完整 F 用 5 次修改，精简 F 用 3 次修改——更多修改并未对应更多输出。
  - 精简/完整 F 两组 16 条已做过程审计：实际源码修改分别 12/16 次，共 28 次，每次都有真实 Verus 反馈；9 条主要是整段参考引导构造、3 条局部修复、4 条兼容/告警清理。16 条按"起始代码 + 实际修改 + 工具反馈、排除模型自述"可作后续 optimizer 材料。
  - 审计发现的自述不可靠案例：精简 IR2 漏报失败次数；精简 IR6 把继承结构说成独立构造；精简 AL2 误述 implies 语法；完整 AL1 声称与参考有实际上不存在的规格差异；完整 IR4 把某处诊断消失解读过强。
- 结论：有参考组倾向沿用原证明策略，"沿用"指核心策略相同，不是重复原试错顺序；无参考 IR 出现相对原轨迹的替代路线；更像原 F 不代表更正确。已得到可用于生成 skill 的训练材料，但尚未检验 SkillOpt 收益。
- 局限：完整 F 两题和无参考 IR 启用了 main 隔离，精简 F 与旧无参考 AL 没有；精简 IR CP3 存在越界搜索、读取了其他续跑产物，这一问题"暂搁置，没有声明澄清或修复"；AL CP2 起点已通过，三组主要做警告清理，不是新策略证据。AL 的无参考审计没有发现读取答案内容，但这不等于系统强制隔离。因此只适合描述性比较，不足以隔离"是否给 F"的因果效应。
- 产物：分支 `feat/deepseekv4pro-augmentation-20260911`，提交 `d3b53a1`（9-13，"Publish two-task DeepSeek augmentation comparison and continuation code"）；文件 `docs/deepseekv4pro-augmentation-20260911/`（README、AUDIT、CHECKPOINT_CONTRACT、CODE、IR_FINAL_PROOFS、results.json、tasks.json、两张 token 曲线图）。冻结提取器 `scripts/audit_trajectory_progress.py` SHA-256 `642f76ab…`。
- 来源：`docs/deepseekv4pro-augmentation-20260911/README.md`（"实验设置与结果"、"核心发现"）、`AUDIT.md`、`CHECKPOINT_CONTRACT.md`、`CODE.md`。

### E10. 带初始 skill 的 hint v1/v2 续跑（9-14~18）

- 动机：自动生成 hint 来给同题创造"成功与失败的对照经历"。**成功率不是信息量**：典型的失败也有价值，多条相似的成功可能只贡献一个经验主题。
- 做法：
  - 训练题：固定 train40 里的三题——IR `set_map_union`（6 个检查点）、AC `list-response to create-response`（6 个）、AL `seq_equal_preserved_by_add`（7 个），共 19 个检查点（Train40 SHA-256 `0e42aad8…`）。
  - hint agent：DeepSeek V4 Pro，high reasoning，单次原生 Responses 请求（max_output_tokens 8192、请求超时 540 秒）；能看原题、完整原轨迹、当前检查点和已验证的原 F；要求给"缺什么事实/前提、下一步目标、为什么及如何检查"，不输出整段答案代码。宿主做 schema、证据 ID 和内容筛查。v1/v2 是两版 system prompt，v2 要求独立检查有证据支持的兼容问题。19 对 hint 都分别重新生成，正文均不同。
  - actor：DeepSeek V4 Pro、high reasoning，每条 600 秒；拿到任务规格、完整检查点代码、hint 和原 initial skill（838 字节，SHA-256 `96a55758…`；原 initial skill 是 8 月起一直用的 Executive 风格 skill）；不回放原对话；actor 无法访问 hint-private、原轨迹、凭据与参考目录。
  - 样本：每个检查点、每个版本 1 次，共 38 条续跑。没有装备相同 skill 的匹配无 hint 组（那是 E11）。
- 结果（初始 skill 的 38 条续跑）：

| 题 | v1 最终双通过 | v2 最终双通过 | 源码变化次数 v1→v2 | actor 输出 token 变化 |
|---|---:|---:|---:|---:|
| IR set_map_union | 6/6 | 6/6 | 7→11 | −0.6% |
| AC list-response→create-response | 5/6 | 5/6 | 35→28 | −15.5% |
| AL seq_equal_preserved_by_add | 7/7 | 7/7 | 17→12 | −17.1% |
| 合计 | 18/19 | 18/19 | 59→51 | −12.5% |

  - 失败：AC v1 CP1 与 AC v2 CP3 是真实超时，最终 Verus 失败、Lynette 通过；AC v1 CP2 经历 hint 格式筛查误报，人工审查后使用原 hint 补跑并成功。38 条 actor 均实际读取了同一 initial skill。
  - 内容核对（9-18 补充）：19 对 hint 逐字比较、38 条 actor 输入一致性核对通过；纠正此前对 AC v1 CP4（第二段已提醒下一层见证）和 AC v2 CP5 的错误评述。teacher 输出 token：v1 → v2 合计 46,443 → 56,001（+20.6%）；teacher reasoning 36,049 → 44,851（+24.4%）；actor 输出 222,926 → 194,976（−12.5%）；teacher + actor 合计 269,369 → 250,977（−6.8%）。不含输入 token 和费用，不是总账单比较，也不证明"计算从 actor 转到 teacher"。
  - 信息增量审计（人工模拟 optimizer 阅读）：IR 两版多次库定理复用主要是同一个新增主题；AL 大多重演原路线；v1 有更清楚的独有成功（AC CP5 的状态层 helper 分解），v2 的 AC CP3 泛型 helper 失败提供互补的失败对照。倾向"两版按主题去重混合，不整组优选"。这是人工判断，不是训练结果。
  - 较早的 blank skill 轮次（只在研究日志里，不在发布包里）：IR 六个 v1 续跑、AC 6 个与 AL 7 个 v1 续跑最终都通过（19/19）；v2 三题 19 个续跑里 18 个通过（AC CP1 超时）。该轮 v2 对 v1 的 actor 输出变化 IR −35.9%、AL −44.8%、AC +11.8%（与上面初始 skill 轮的 −0.6%/−17.1%/−15.5% 不同，因为是不同的轮次）。
- 结论：观察到 hint 的数学目标被落实，也观察到延迟落实、转用其他路线和未完成。不能概括为"更强 hint 总能减少试错"。v2 在 AL 较集中，在 AC 降低总成本但失败点改变，在 IR 反而多次返工。
- 局限：三题、每检查点每条件一次采样，同题检查点不独立；没有装备相同 skill 的匹配 No-Hint 组（当时）；旧 blank 组不能当净 hint 效应的严格对照；未运行 SkillOpt 训练。
- 产物：分支 `feat/deepseekv4pro-augmentation-20260911`，提交 `04bfc9b`（9-17 发布）、`4f05ead`（9-18，hint 内容核对，带标签 `skillopt-original-three-20260922`）、`76f75da`（9-22，发布全部 38 条续跑的完整记录：2,543 个文件、完整结构化与原始事件流）。目录 `docs/hint-augmentation-20260916/`。
- 来源：`docs/hint-augmentation-20260916/README.md`、`HINT_CONTENT_COMPARISON.md`、`INFORMATION_VALUE_AUDIT.md`、`REPRODUCIBILITY.md`、`SKILL_PARITY.md`、`results.json`（38 条）；`research_memory/CURRENT.md` "0916 core experiment publication"、"Initial-skill matched rerun"、"Hint v2 three-task semantic audit complete (2026-09-17)"、"IR Generated-Hint smoke"、"AC/AL hint continuation process audit"。

### E11. 匹配的无 hint 续跑（9-19）

- 动机：E10 缺一个装备同 skill 的无 hint 对照。
- 做法：分支 `feat/skillopt-fork-packets-20260918`。同样的 19 个检查点（逐一核对 SHA）、同 initial skill、DeepSeek V4 Pro/high、600 秒，没有 hint、没有历史前缀，新增 19 条续跑。
- 结果：

| 项目 | 检查点 | 双验证通过 | 唯一最终源码 | 与 v1/v2 任一最终源码完全相同 |
|---|---:|---:|---:|---:|
| IR | 6 | 6 | 4 | 2 |
| AC | 6 | 6 | 6 | 1 |
| AL | 7 | 7 | 7 | 2 |
| 合计 | 19 | 19 | 17 | 5 |

  19 条全部 provider 有效（`V2_TRACE`）、预算内完成；账本 457 次请求，无错误或无计量请求；估算 API 费用 USD 2.246749。无 hint 组的 actor 输出总量比任一 hint 组更多。AC CP6 无 hint 时自己诊断并删除了两条不支持的 `#![auto]`，说明这次晚期修复不需要 teacher hint。
- 结论：hint v1、v2 各 18/19 对比无 hint 19/19，是单样本，不能说明 hint 降低或提高成功率。
- 局限：无 hint 运行用的 Codex CLI 是 0.153.0 而历史是 0.146.1，Lynette 二进制也是重新构建的，只有 Verus 版本完全一致；5/19 终点与 hint 终点逐字相同，其余 14 条源码不同但不一定是不同数学策略。运行时漂移与搜索方差使效率比较不干净。
- 产物：`docs/skillopt-fork-packets-20260918/NO_HINT_RESULTS_20260919.md`；完整无 hint 轨迹在 `$RUNS/skillopt-fork-no-hint-20260919/`（外部，未入库）。
- 来源：`docs/skillopt-fork-packets-20260918/NO_HINT_RESULTS_20260919.md`；`research_memory/CURRENT.md` "Matched no-hint continuation arm complete (2026-09-19)"。

### E12. hint 可见的 SkillOpt 分叉卡片诊断（9-22）

- 动机：看 SkillOpt 读到"原轨迹前缀 + 原后缀 + hint/无 hint 的新后缀"后，能提出什么卡片。
- 做法：分支 `feat/skillopt-fork-packets-20260918`，提交 `698970f`（固定 hint 回放与诊断）、`aa8e35c`（改用历史已恢复的 hint 轨迹）。原三题的完整原始轨迹从公共 GitHub Release `skillopt-original-three-20260922` 取回（1,260,734 字节、241 个文件，SHA-256 `e3ebeb10…` 与传输清单一致）。导出 3 题、19 个检查点、57 条续跑分支（38 条 hint + 19 条无 hint），原事件数 IR 104、AC 148、AL 94；原前缀 + 后缀能还原完整事件流，所有拷贝分支哈希核对通过。优化器：GPT-5.6 Sol/high（Codex 后端）、initial skill 作为种子、每题 1 个 Reflect 项、每题最多 2 条提议、原生 failure merge、最多 4 次编辑。
- 结果：三个 analyst 调用提出 6 张候选卡；第一次通用 merge 把卡片压成散文、丢掉了 4 个必需字段标签，被自动审计拒绝（保留为被拒证据）。改用"保留四字段、只追加"的 fork 专用 merge prompt，复用同样的三个任务反思，得到 4 张卡（3,901 字节，SHA-256 `a88338dc…`），通过自动审计；共 5 次成功的原生优化器尝试（3 个 analyst + 2 个 merge）。CLI 报告累计输入 2,581,891 token、输出 25,226 token。卡片主题：源码见证的激活与提升、证明导入的安全漂移、不被支持的内层 trigger 属性、公共后缀的序列消去。
  - 独立审查：4 张卡对比普通 train-40 stage-1 skill，操作更具体但覆盖主题更少；**4 个机制在原轨迹里都已出现，多个无 hint 分支也能复现**。原始 merge 理由把部分 AC 案例错记成 IR，审查旁注已更正（见证支持 IR+AC，导入支持 IR+AL，unsupported-auto 支持 AC，序列支持 AL）。
  - 用户澄清后补充：有价值的 skill 应该捕捉"检查点局部提示 → 后续搜索大幅减少"，即使原轨迹最终发现了同一机制。离线补充发现 IR CP06、AL CP03、AC CP01 v2 在同检查点成功分支上 actor 完成次数明显更低，但单样本、运行时漂移，不能归因于 hint。
  - 单元测试：21 通过、6 个子测试通过。
- 结论：卡片是证据支持的诊断输出，但没有建立"增广独有的机制"，也没有下游效用。
- 局限：普通 train-40 参考来自 40 题，这个诊断只来自 3 题，二者不匹配；没有匹配的"只用原始轨迹"提炼对照；后端没有完整的 analyst 文件读取记录，不能证明每个文件都被实际读过。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260922-212237-hint-visible-skillopt-fork-card-diagnostic-from-complete-historical-traces/ENTRY.md`；`docs/skillopt-fork-packets-20260918/README.md`；`research_memory/CURRENT.md` "Hint-visible SkillOpt diagnostic and independent-reviewer audit complete"、"SkillOpt augmentation trajectory integration review (2026-09-18)"、"Complete historical hint traces recovered from Git (2026-09-22)"。

### E13. 成本感知的"整题 vs 检查点聚焦"提卡（9-22）

- 动机：用户澄清卡片目标是"检查点局部的搜索节省"。比较两种提卡方式，并加入配对的成本与绕路证据。
- 做法：沿用 E12 的 3 题 / 19 检查点 / 57 分支包，不重跑 actor。参照 A = 历史标准提炼；B = 读全部检查点分叉并显式写配对成本和绕路问题；C = 同 prompt 与成本证据，但优先读每题 2 个选定检查点（最强的相对 actor 完成数下降 + 一个不利检查点）。冻结的配对：IR CP06/CP03、AC CP01/CP03、AL CP03/CP02。两者任务权重 1、每题 2 条提议、Sol/high、最多 4 张合并卡、4,000 字节上限。
- 结果：两个新运行各 3 次 analyst + 1 次 merge，共 8 次原生优化器尝试全部成功。B 提 4 张、保留 4 张（3,168 字节，SHA-256 `049a146c…`）；C 提 5 张、合并成 4 张（3,279 字节，SHA-256 `c57cda8c…`）。9 个定量提议旁注与记录的 actor 计数、成功标记、冻结的 teacher 计数表全部匹配。独立审查推荐以 B 为本试点基底（C 漏掉"非法 trigger → 见证"的中间决策，并含一个 teacher 计入后输出 token 反而超过无 hint 的弱 IR CP03 对比）；两个合并结果都丢了首条"先验证保留"检查；另有一份标注为"事后审查衍生物"的 4 卡版本（3,478 字节），不是未修改的优化器输出。最终卡片主题：改已验证的证明前先验证保留；先修非法 trigger 再判断见证事实；证明剩下的时序见证桥；清掉猜测的 helper 名再修新暴露的义务。C 累计优化器输入/输出比 B 少。单元测试 22 通过、6 个子测试通过。
- 结论：偏向"带显式成本/绕路证据"的目标；本样本里 B 优于 C 作起点。
- 局限：一个样本、每方法一次，不是稳定的方法排名；不推断下游成功率或 token 改进；普通 train-40 参考更宽（基础设施、循环、封闭式、lemma 规划、回滚指导）、暴露不匹配。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260922-215101-cost-aware-task-versus-checkpoint-focused-skillopt-card-extraction-pilot/ENTRY.md`（该目录在主工作树的 `experiments/` 下没有同名 ENTRY.md 以日期前缀 `20260922-215101-`，读取以该路径为准）；`research_memory/CURRENT.md` "Cost-aware extraction comparison complete (2026-09-22)"。

### E14. 混淆（obfuscation）与认证改写原型（9-14~22）

- 动机：另一种制造训练经历的方式是改变题目的写法（"obfs"），让 agent 学到对写法更稳健的策略。用户 9-17 起要求：不只是改标识符名，要对规格做逻辑改写，并且每个改写要有"与 actor 隐藏的等价证书"；通过 Verus 与 Lynette 只是必要条件，不能证明改写前后语义等价。
- 做了什么（均为工程与文献，没有 actor 运行，没有数据增广结果）：
  1. 规划（9-14/17，分支 `feat/obfuscation-hindsight-replay-20260917`，提交 `2c3b698`）：反事实分组轨迹增广与 oracle rescue hint 的提案，随后被收窄为"VeruSAGE 全上下文混淆探索"。
  2. 等价性门（9-19，提交 `d24d0fd`）：区分词法混淆（重命名，只是对语义名和检索线索依赖的对照）与证明向混淆；设计了 clean / rename / logical-definitional / combined 四臂。
  3. 单规则原型（9-19~22，提交 `cead0dd`）：`obfuscation-verusage/`（Rust + `syn_verus`），规则 `P ==> Q` → `!(P) || (Q)`，只在 `spec fn` 体或 `ensures` 内；冻结选定 AST 区间外的所有字节；结构清单、独立规则引理、三次非零的 Verus 检查（clean、transformed、证书）。9 个 Rust 测试、5 个 Python 验证测试通过；一个已审查的 AL 已验证终点冒烟：三项检查都是 1 verified、0 errors，Verus `0.2025.09.12.bb1f342`。对 fixed train40 的只读盘点：支持的候选 12/12 AC、8/14 AL、6/14 IR（"选择性盘点，不是终点准入"）。
  4. 文献（9-19、9-22，提交 `0771ab2`、`0d33324`）：发现已有"认证定理增广"先例（Lean 中 5,726 个双向证书变体）与"LLM 提出 + 可信构造器验证"的做法，把后续方向改为"受限的、LLM 提出的 `open spec fn` 改写 + 确定性等价义务构造"，而非封闭规则表。
  5. 认证布尔改写（9-22，分支 `feat/obfuscation-certified-predicates`，提交 `2ec5b86`）：`obfuscation-verusage/src/boolean.rs`，模型可提议对冻结领域原子的有界布尔组合，可信构造器重建精确的代码编辑与独立的无假设等价引理；可运行生成器用 Shannon 余因子与反转分支。准入要求：精确重生成、穷举独立原子相等、每个原子的 bool 类型见证、四次非零 Verus 检查（clean、类型见证、独立证书、转换后终点）。训练集上的试点：AC 稳定性证明在不增加假设的情况下完成，随后在 4,863 行终点里连续重构三个共享谓词——`request_sent_by_controller_with_key`（5 个原子）、`resp_msg_matches_req_msg`（8 个）、`has_pending_req_msg`（3 个）。每一步都通过（clean/类型/转换后 2 verified、0 errors；证书 1 verified、0 errors）；一个非 Shannon 的自定义 JSON 提议通过同一闸门，一个错误等价被拒绝。15 个 Rust 与 13 个 Python 测试通过。覆盖盘点：10/12 个 AC 训练文件（64 个站点）、0/14 AL、1/14 IR（1 个站点）。
- 结论：证明了"带等价证书的改写"在工程上可行（AC 全文件冒烟连续 3 次通过）。
- 局限：只处理仅含表达式的布尔 spec 体；归一化后的 VC 差异、有效 trigger、证明难度、actor 解题率、训练收益都**没有测量**；冒烟目标使用冻结的可信引理，所以不能证明改写使证明变难；证书是可重放的 Verus 证明源码加结构证据，不是针对任意 Rust 变换的内核检查证明；任务导出与证明剥离（actor 任务制作）未实现；规则可能在 SMT 前被归一化掉。
- 产物：分支 `feat/obfuscation-certified-predicates`（提交 `2ec5b86`，上游含 `2c3b698`、`d24d0fd`、`cead0dd`、`0771ab2`、`0d33324`）；分支 `feat/obfuscation-hindsight-replay-20260917`（至 `0d33324`）；`origin/stash/obfuscation-research-notes-20260917`（提交 `f3266b7`，9-18 保存的 stash，仅含研究笔记的 CURRENT/INDEX 小改和一个 ENTRY）。代码 `obfuscation-verusage/`，说明 `obfuscation-verusage/BOOLEAN_REWRITES.md`。
- 来源：分支 `feat/obfuscation-certified-predicates`：`research_memory/projects/verus_self_evolving/experiments/20260919-005823-certificate-gated-implication-obfuscation-prototype/ENTRY.md`、`experiments/20260922-203758-certified-boolean-abstraction-for-shared-verusage-predicates/ENTRY.md`、`ideas/20260917-080013-verusage-full-context-obfuscation-exploration/ENTRY.md`、`literature/20260919-001522-…/ENTRY.md`、`literature/20260922-091023-…/ENTRY.md`；`research_memory/CURRENT.md`（该分支）"Certified shared-predicate obfuscation (2026-09-22)"、"VeruSAGE proof-oriented obfuscation exploration (2026-09-19)"。

---

## 5. 9 月下旬：技能验证、检索试点与组会

### E15. 匹配的原始卡 vs 增广卡的 validation20 评测（9-23，已停止）

- 动机：用户纠正"为什么没有测新卡的 token 节省，也没有和普通 train 轨迹提取的 skill 比较"。
- 设计：五个冻结条件——initial skill、原始轨迹三题提取的 skill（O）、增广三题提取的 skill（A）、普通 train-40 stage-1 skill（独立参考）、此前审查过的增广四卡（独立参考）。两个匹配提取各用同样的 Sol/high、prompt、种子、预算、4 卡/4,000 字节上限；原始候选 3,357 字节（SHA-256 `6205e0e0…`），增广候选 3,329 字节（SHA-256 `7c4eb22…`→记录原文为 `7c3dec0f…`，以记录为准）。评测集 validation20，每题 2 次，DeepSeek V4 Pro/high，600 秒，8 worker，计划 200 次，USD 30 本地估算守卫；15 次试点算作首轮。
- 结果：只完成了第一批的 8 个结果：3 个通过双验证但因 trace 保真度标记被分类为 V0，5 个超时；账本 234 次已结算请求，部分 actor 花费约 USD 0.82；9-26 复查时没有后台进程，状态 `stopped_for_audit`，8/200 条记录，无最终报告。
- 后来的根因诊断（E16 里记录）：每条 rollout 的两条"不完整 payload"记录其实是被忽略配置项 `model_supports_reasoning_summaries` 的警告；旧记录不改，新 actor 去掉了该配置。
- 结论：没有可用的效用结果。
- 局限：保真度标记只是配置警告，仍需单独的审计才能用这些记录。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260923-211513-matched-original-versus-augmented-skills-validation20-utility-evaluation/ENTRY.md`；`research_memory/CURRENT.md` "Matched skill validation launched (2026-09-23)"、"Validation status rechecked: stopped (2026-09-26)"、"Resource constraint: no local GPU (2026-09-24)"。

### E16. 证据感知卡库合并 + 自主检索小试验（9-26）

- 动机：先让合并阶段拿到完整证据，再用一个最小的下游试点检查"读卡检索"是否可运行、是否有信号。
- 做法：复用 E15 的冻结分析，各做一次 Sol/high 合并（`evidence_bank` 模式：完整旁注、绑定来源卡身份、必须写 Why、不做全局四卡截断）。原始仅 6 张卡，增广 5 张卡（只合并了"保持"类提议）。部署时：同一主 skill、依赖项最少的词法 search/read（search 最多返回 3 个标题/trigger，read 返回 1 张卡）；私有旁注不放进部署包。两条件、同样的每个 IR/AC/AL 字典序第一个 validation 题，每条件每题 1 次共 6 次；DeepSeek V4 Pro/high、600 秒、3 worker、USD 5 本地估算守卫。
- 结果：两个条件都只解出 AL，IR 与 AC 超时（各 1/3）。2 个成功是 V2_TRACE，4 个超时是 V1_TRUNCATED，无 V0、无不完整 payload。唯一共同成功的题上增广记录了更多输出 token。检索实际行为：原始 IR 搜索 2 次但未读完整卡，原始 AC/AL 完全不用 search/read；增广 AC 搜索并读 2 张卡，AL 搜索并读 1 张，**增广 IR 直接读了整个 5 张卡的 JSON 和 helper 源码，绕过了指定的检索接口**；AL 的"时序归纳"查询返回了"容器身份"卡，说明匹配弱；AC 读卡后仍犯了一个量词前件错误，直到验证器反馈才纠正。两个仍有预留未结算，所以记录的成本不是最终账单。
- 结论：无普遍增益也无普遍劣势；此试点不能确立泛化或 token 效率。
- 局限：三个题、一次尝试；文件级访问无法限制每次暴露；检索片段本身就是暴露。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260926-214543-evidence-aware-card-bank-merge-and-autonomous-retrieval-pilot/ENTRY.md`；`research_memory/CURRENT.md` "Evidence-aware card retrieval pilot complete (2026-09-26)"。

### E17. 冻结 IR 卡片的检查点机制与排除来源的迁移诊断（9-26）

- 动机：用户要求先弄清"每张卡为什么存在、是否真的修好原轨迹的问题、能否泛化"，再谈规模。
- 做法：把"IR 保持类"提议（来自原始/增广两个匹配分析）冻结。三条件：共享的 Executive 种子（无卡）、种子 + 原始 IR 卡、种子 + 增广 IR 卡；卡片直接附在 prompt 末尾。IR CP06 每条件 3 次（9 次），AL CP07 每条件 1 次（3 次），两个合成的 IR 边界案例每条件 1 次（6 次），共 18 次。DeepSeek V4 Pro/high，600 秒，2 worker；全部从冻结的检查点开始，看不到历史对话、未来续跑、hint、参考修复。
- 结果：18/18 通过独立 Verus 与保持检查（V2_TRACE、无不完整响应）。IR：6 次有卡的尝试都是一次最小的导入/限定宏编辑并保持已建立的证明；无卡 3 次里 2 次同样，第 3 次做了 7 次编辑、重建了正在工作的证明、还试探了不可用的可选格式化工具，这一次大绕路拉高了无卡均值。AL：各条件都删除了不用的导入、没多加 helper 调用；无卡输出最少；增广在其单次尝试里输入更少、估算费用更低。假断言边界：全部修好证明、没有盲目套用导入清理（增广选了库引理改写，输出比其他条件的简单删除多）。混合改动边界：两张卡都在一次编辑里同时还原主体并修复导入，无卡需要两次。
- 结论：两张卡都表现出局部提醒作用；**增广并不优于原始提取**（主比较）。原始与增广的 IR 卡片描述的修复在原轨迹里都已可见；增广措辞更明确，但增量效用未建立。
- 局限与偏差：无卡 IR r0 虽然通过双验证，但违反"只编辑 candidate.rs"的指令，写了临时诊断/包装文件（对受保护位置的写入被拒）；保留其原始 V2 标签和费用，单独记录过程合规性；其余 17 次未见额外写入。18 次继承的可见性清单里"初始候选"字段陈旧（检查点替换前抓的），已用独立旁注核对；AL 虽被 IR 卡排除，但是研究者从已知训练轨迹中挑出的；合成边界很容易；不是盲留出、不是自主检索、不是完整历史回放。实际 actor 估算约 USD 0.62（201 次已结算请求）。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20260926-231847-frozen-ir-card-checkpoint-mechanism-and-source-excluded-transfer-diagnostic/ENTRY.md`；`research_memory/CURRENT.md` "Complete: controlled card application diagnostic (2026-09-26)"。

### E18. 论文方向、消融矩阵与 9-29 组会（计划类）

这几项是计划与对齐，没有新增实验结果：

- 9-26 论文方向：短主 skill + 离线生成的可扩展卡库 + agent 自主检索。近邻文献（ExpeL/Memp、D2Skill、BASM、CaSKG）说明"检索"或"边界字段"本身不构成新意；待验证假设是"执行过的检查点替代路径比原始总结或等预算无引导采样教出更可迁移、范围恰当的决定"。（`research_memory/projects/verus_self_evolving/ideas/20260926-213201-branch-augmentation-skill-bank-paper-hypothesis-and-evaluation-plan/ENTRY.md`）
- 9-26 优化器分支意识审计：增广提炼的三个 per-task 会话与一个 merge 会话里，可见消息显式辨认出检查点分支、成对的 hint/无 hint 续跑、失败/更慢的替代路径；但 merge 阶段没有收到 per-task 的 `card_evidence`，这就是 E16 里"证据完整合并"要修的缺口。（`notes/20260926-optimizer-branch-awareness-audit/ENTRY.md`）
- 9-22 路线图对齐审计：确认"混淆"当时没有已命名的实现；原始/hint/无 hint 的三条路线存在，但没有"增广卡 + 受控下游比较"。（`notes/20260922-202342-…/ENTRY.md`）
- 9-29 组会（`research_memory/projects/verus_self_evolving/notes/20260929-181050-group-meeting-augmentation-status-and-from-scratch-scaling-gates/ENTRY.md`）：
  - 用户修正：续跑产生的是增广训练经历；**主要的 skill/卡效用评测必须从零开始**；之前的 18 个检查点局部测试只是辅助，不能证明整题收益。
  - 跨分支只读审计更正"没有混淆实现"这一旧说法：`feat/obfuscation-certified-predicates` 的 `2ec5b86` 已实现认证布尔改写。
  - 提出 ExVerus（一个已验证的混淆/变体生成方法）与我们后加的严格等价闸门是两回事。
  - 学习管线偏好：以 SkillOpt 为基底、Trace2Skill 为比较；SkillOpt 流程（成功/失败分池、每组 ≤ 8 条轨迹、每组 ≤ 4 条提议、合并后选 top-L 条编辑、验证闸门决定是否接受）。
- 9-29 消融矩阵（`docs/augmentation-experiment-plan.md`、`research_memory/projects/verus_self_evolving/ideas/20260929-211321-…/ENTRY.md`）：用户要求尽量少跑昂贵的 160 条轨迹实验。矩阵 A–J：A 原始 40 题 / 40 条已有轨迹，比较分组（正负例 / 随机）与格式（卡片 / 普通 skill）；B 原始 10 题；C 无引导重采样 10 题（共 20 条、新增 10 条）；D hint 增广 10 题、停滞/回退选点；E 同但随机选点；F obfs 增广 10 题；G–I 是 40 题放大版（共 80 条、新增 40 条）；J 可选的"每题 4 条轨迹 = 160 条"。统一规则：**每题保留 1 条原始、只新增 1 条**；所有下游评测从零开始；同轨迹数比较学习收益，计算效率另需完整成本。此矩阵后来被 10-01 组会降级为"历史候选"（见 E19）。
- 9-30 的汇报文件 `Meeting - 260930.md`（仓库根目录）：给出 SkillOpt 流程图、"方法"流程图（跑训练 → 分析停滞/回退 → 选代表状态 → 生成替代经历 hint/obfs → 按来源题分组 → SkillOpt 反思 → 提卡 Trigger/Action/Why/Validate/Avoid When → 合并/去重/选择/验证 → 冻结 skill/卡库）和 A–G 七行实验表（"40 题 → 160 条混淆"、"40 条轨迹 → 160 条增广"等）。

---

## 6. 10 月：40 题增广主线

### E19. 10-01 组会与 40 题实验方案（计划与审计）

- 组会（`research_memory/projects/verus_self_evolving/meetings/20261001-144332-…/ENTRY.md`）：近期优先级收敛为"**先把最基础的增广方法扩展到 40 道训练题，与 SkillOpt 在近似匹配的学习预算下做一次可信的下游比较，再补全面消融**"；先不要求 N=10 消融；对齐结果分享目标是 10 月 9 日。"双方各 10 美元"是预算匹配的举例，不是批准金额。DeepSeek 优先，暂不让 Qwen 长预算运行成本卡住主实验。
- 方案（`docs/augmentation-main-experiment-20261001.md`）：固定 train40/val20/test20，四个条件：S0 冻结的 initial skill、S 原生 SkillOpt（40 条原始）、O 同样 40 条原始但同题分析后形成卡库、H 同样 40 条原始加至多每题一条 hint 续跑形成卡库；评测 validation20 × 4 条件 × 2 次 = 160 次（不是 160 道题）。历史 600 秒 train40 只有 23 题成功，所以 hint 的 eligible 上限最多 23，总轨迹数是 40 + m（m ≤ eligible ≤ 40）。成本估算：Pro 低峰每百万 token 缓存命中 / 未命中 / 输出 为 USD 0.022 / 0.66 / 1.98，高峰为两倍；历史 train40 的 actor 费用 USD 8.035293 含两次 val20（1.722547、1.844379），train40 约 USD 4.468367；建议规划 USD 40–80 的 API 现金空间，不是批准上限；每学习方法参考成本上限 USD 25（其中至多 USD 5 提炼）也只是提案。还列出管线就绪审计的缺口：fork packet 导出按项目而非来源题键控、`evidence_bank` 对超过 8 个来源题直接报错、hint actor 写死 high/600、teacher/extractor 没有统一的现金准入、native 请求缺 `max_output_tokens` 时 bridge 用 131,072 估预留但没写进 payload，等。
- 来源：`docs/augmentation-main-experiment-20261001.md`；`docs/augmentation-experiment-plan.md` 顶部状态更新；`research_memory/projects/verus_self_evolving/notes/20261001-160745-…/ENTRY.md`（预算与就绪审计）。
- 产物：分支 `feat/skillopt-fork-packets-20260918`，提交 `ecc018e`（"Record recent SkillOpt augmentation research and tooling"）、`67e8c0f`、`acb6a62`（"Document forty-task experiment plan and readiness audit"）、`a517845`（"Meeting notes"）。

### E20. DeepSeek V4 Pro train40 的 1800 秒重跑（10-01~02）

- 动机：增广主比较需要一份合同统一的 40 条原始轨迹（含失败）。历史的 600 秒 train40 只有 23/40。
- 做法：用户授权新跑一次完整 train40：DeepSeek V4 Pro、reasoning max、每题 1,800 秒（不是整体预算）、固定 train 清单（SHA-256 `0e42aad8…`；40 个唯一来源，26 个 Anvil、14 个 IronKV）、initial skill 838 字节（SHA-256 `96a55758…`）、正式 Verus release `0.2025.09.12.bb1f342`、原生 Responses、请求输出上限显式冻结为 131,072 token、USD 30 整体保护。运行前修复一个 bridge 缺陷（缺省 cap 没有转发到 provider）。先 4 个 worker，用户随后授权提高并发，平滑过渡到 8 个 worker，不重跑任何未完成题。
- 结果（2026-10-02 01:16:28 UTC 完成）：40 个任务结果，**39 个通过独立 Verus + Lynette（97.5%）**，全部预算内。唯一未解题是 `AL__eliminate_always`（`8722b35e…`），超时、候选通过保持检查。按项目：AC 12/12，AL 13/14，IR 14/14。保真度：39 个 V2、1 个 V1。账本 1,286 次已结算请求，无错误，估算费用 USD 5.675279016；总墙钟 51 分 38 秒。仍有一个未结算的开放预留 USD 1.83904512（超时后 bridge 终止，可能产生未计量的计费）。
- 对历史的配对：22 题保留成功、17 题新增成功、1 题回退（那个 AL 题此前曾解出），净 +16。
- 结论：39 条成功原始轨迹（不是 40 条成功 hint）可作为增广来源。
- 局限：时间上限（600→1800 秒）、修复后的工具链、显式输出上限都与历史不同，所以不能把 23→39 解释成预算的单因素效应，也不是学习收益。
- 产物：外部运行 `$RUNS/skillopt-verusage/train40-pro-initial-1800s-20261001-KjQXKA/`；分支 `feat/skillopt-fork-packets-20260918`（基于 `a517845`）。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261001-191318-deepseek-pro-train40-1800s-rerun/ENTRY.md`；`research_memory/projects/verus_self_evolving/notes/20261001-190017-train40-initial-budget-and-failure-audit/ENTRY.md`；`research_memory/CURRENT.md` "Completed DeepSeek V4 Pro train40 rerun (2026-10-01 local time)"。

### E21. 四条件增广主实验第一版（10-02，已停止、仅作诊断）

- 做法：用户授权后，在上面的 train40 来源上启动 `augmentation-main-20261002-Ws4keW`：全部角色 DeepSeek V4 Pro；原始/hint actor max/1800 秒，下游评测 600 秒；整个 campaign 的新 API 花费 USD 80 上限；四条件（initial、native SkillOpt、原始卡 O、原始 + hint 卡 H）；每个符合条件的来源题最多 1 条 hint 续跑。
- 结果：运行在 2026-10-02 19:06:30 UTC 因"卡片缺失或超出字节上限"异常停止；快照：36 条 hint 续跑完成、3 条 hint 被拒、O 有 4 个来源的提议、H 有 3 个，**下游评测 0**；估算 USD 5.076593324，812 次已结算请求。随后的"组会—实现对齐审计"发现根本性偏离：选点用的是"验证器计数相等的平台 / 中间点回退"（39 个选点里 17 个平台、22 个中间回退），而组会要求"用已验证最终证明做逐行剪枝参考，按目标证明行覆盖选点"；只用一条分支而不是原始 + 多分支；提炼是每源独立而不是两题八条轨迹的分组反思；每题最多 2 张卡、每张 ≤ 700 字节的硬限（组会没有规定）才是停止的直接原因；等等。随后用户授权做有限的代码修复：移除计数/中间点选择器、接入已有的验证器门控贪心剪枝与目标行覆盖、增加精确的前缀/后缀对照视图、去掉未批准的卡片限制、加入包含全部卡片 ID/标题/trigger 的 agent 可见索引、关闭付费入口等待设计评审；93 个测试、13 个子测试通过。
- 结论：该 campaign 不是被接受的主实验，只作参考/诊断；不得重启。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261002-114224-four-condition-deepseek-augmentation-main/ENTRY.md`、`MEETING_ALIGNMENT_AUDIT.md`、`REPAIR.md`、`RUN.md`；`research_memory/CURRENT.md` "Meeting alignment failure: campaign stopped, do not resume (2026-10-02)"。
- 产物：外部 `$RUNS/skillopt-verusage/augmentation-main-20261002-Ws4keW/`；修复代码在分支 `feat/skillopt-fork-packets-20260918`（10-07 的提交 `25efc78`、`c3f238b` 等）。

### E22. train39 进展平台与回退统计（10-02）

- 动机：在选检查点之前，先搞清 39 条成功原始轨迹的进展曲线上有多少"平台"（连续验证器调用之间覆盖不变）与"回退"。
- 做法：39 条成功原始轨迹全部画曲线；主统计用 38 条有"经新鲜验证器与保持检查门控的贪心剪枝参考"的任务；1 个昂贵控制器目标（`lemma_from_after_receive_ok_resp_to_send_delete_pod_req`，`67a6f714…`）因剪枝超时，只有未剪枝的已验证参考，单列为补充，不混入主分布。第 40 个失败源没有参考，不在统计里。平台 = 两次记录的验证器调用之间目标覆盖相同的最大连续段，在首次目标通过之前、且有正的输出 token 消耗；"状态感知平台"还要求两端同一非通过档位。
- 结果（38 题主统计）：

| 首次目标通过前的平台数 | 仅覆盖：题数 | 覆盖 + 档位：题数 |
|---|---:|---:|
| 0 | 18 | 21 |
| 1 | 15 | 9 |
| 2 | 2 | 2 |
| 3 | 1 | 3 |
| 4 | 1 | 1 |
| 5 | 0 | 1 |
| 6 | 1 | 0 |
| 7 | 0 | 1 |
| ≥ 3 | 3 | 6 |

  - 35/38 没有三个独立的仅覆盖平台，32/38 没有三个状态感知平台。
  - 平台输出 token 长度：仅覆盖 32 段、最小 107、中位 1,875.5、最大 95,414、总和 286,293；状态感知 38 段、最小 107、中位 2,223、最大 95,414、总和 235,729。
  - 回退标记 40 个（4 个覆盖下降、38 个档位下降，其中 2 个重叠）；23/38 题至少有 1 个标记；39 个发生在首次通过前。每题回退数分布：0:15、1:15、2:2、3:4、4:1、5:1。
  - 有 12 次转移在 7 个任务中覆盖持平但报告错误数下降（其中 7 次严格在通过前）——说明辅助引理进展没被目标体覆盖度量捕获。
  - 补充任务：26 次调用、109,853 输出 token；未剪枝参考下 2 个仅覆盖平台、4 个状态感知平台（长度 318、14,450、962、1,165）；原证明新验证约 50 秒（超出第一批 30 秒限制），120 秒剪枝重试记录 3 次个别删除超时后被终止。
  - 校验：39 条快照链、368 次调用的精确快照；所有 39 个参考都有新鲜通过的 Verus 与 Lynette 日志；38 份主报告包含 2,077 次剪枝验证试验；范围内测试 99 通过。
- 结论：平台与回退确实存在，但按"至少三个独立长平台"选检查点行不通——多数题没有。零平台不等于零难度。
- 局限：全部是回顾性统计，没有"哪些干预有用"的因果结论；平台长度没有最小阈值；文本覆盖不等于语义进展。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261002-211430-train39-proof-progress-plateau-regression-and-checkpoint-case-audit/ENTRY.md`、`RESULTS.md`、`CASE_STUDIES.md`、`HELPER_PROGRESS_PROPOSAL.md`；`research_memory/CURRENT.md` "Authorized train39 checkpoint investigation (2026-10-02)"。
- 产物：外部 `$RUNS/skillopt-verusage/train39-progress-reviewed-20261002-YeOZGq/`。

### E23. 纳入辅助引理的进度修复（10-03）

- 动机：E22 只统计目标函数的证明体，漏掉 agent 额外新增的辅助 lemma；改为结合"目标 + 最终编译依赖闭包内的相关辅助证明"。
- 结果：39 条成功原始轨迹共 368 次验证器调用；10 题在最终编译依赖闭包里有 25 个新增/修改的辅助组件；另有 11 个闭包外的修改证明作为探索证据保留，不进入分母。38 题主统计（目标 vs 目标 + 相关辅助）：

| 指标 | 仅目标（同参考） | 目标 + 辅助 |
|---|---:|---:|
| 仅覆盖：0 平台的题数 | 18 | 19 |
| 仅覆盖：1–2 个平台 | 17 | 15 |
| 仅覆盖：≥ 3 个平台 | 3 | 4 |
| 仅覆盖：平台总数 | 32 | 37 |
| 仅覆盖：每段输出 token 中位数 | 1,875.5 | 1,871 |
| 仅覆盖：最长段 | 95,414 | 95,414 |
| 仅覆盖：段内输出 token | 286,293 | 239,614 |
| 状态感知：0 个平台的题数 | 21 | 21 |
| 状态感知：1–2 个 | 11 | 12 |
| 状态感知：≥ 3 个 | 6 | 5 |
| 状态感知：段总数 | 38 | 38 |
| 状态感知：段中位数 | 2,223 | 2,057.5 |
| 状态感知：段内输出 token | 235,729 | 208,810 |

  - 回退标记仍是 40 个（4 个覆盖下降、38 个档位下降，2 个重叠，39 个在首次验证前）；加上补充任务的 3 个共 43。
  - 在 4 个任务里，13 次严格通过前的转移"目标覆盖不变但合并覆盖上升"（全迹清单是 7 个任务 19 次）；即使合并目标与辅助，仍有 7 次平线转移伴随错误数下降。
  - 候选可用性：仅 13/39 个任务有至少 3 个不同的验证器调用候选；39 题全部至少有 3 个通过前的上下文边界（排除首次通过的代码哈希后最少 5 个），但只有 23/39 有 3 个不同代码状态——所以对一些短轨迹需要用不同上下文前缀复用同一代码。
  - 验证：39 个最新解析器作用域与 368 个曲线值可由精确快照重现；新试验 1,313 次、接受 168 个行/块单元（删去 183 行），每个都通过完整 Verus 与 Lynette；范围内测试 110 通过。
- 结论："曲线平"不能直接当作"没有进展"；辅助引理盲区已修正。
- 局限：文本覆盖不是语义进展；46,679 token 的仅覆盖减少是区间重分类，不是节省；稀疏的验证器采样限制解释。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261003-021134-helper-inclusive-proof-progress-and-checkpoint-selection-analysis/ENTRY.md`、`RESULTS.md`、`CHECKPOINT_PROPOSAL.md`；`research_memory/CURRENT.md` "Helper-inclusive repair and local reanalysis complete (2026-10-03)"。
- 产物：外部 `$RUNS/skillopt-verusage/train39-helper-reviewed-20261003-EGEcwN/`；代码提交 `25efc78`（10-07，"add helper-aware proof progress and extensible checkpoints"）。

### E24. 可替换的检查点选择器与原生 SkillOpt 卡片适配器（10-03，开发验证）

- 做了什么：`checkpoint_selection.py`（可替换、有版本名的有序提供者，共享资格/排序/可见前缀身份/编译回合去重；优先级：最长的联合平台 → 显式编译回退之后 → 验证器失败 / 实质性读取 / 初始 / 管理性读取的备用档）；`checkpoint_prepare.py`（把 39 个已审阅报告加上失败源 1 个绑定；Lynette 门控的 120 个种子；唯一 fork 任务）；`native_card_update.py`（完整原始/后缀、实际失败/超时结果、每题权重 1、原生 `run_minibatch_reflect` 以 M=2——两题八条逻辑轨迹，由模型返回逐轨迹分析与卡片，卡片 sink 替换通用 normalise/merge/rank/apply）；`augmentation_campaign.py`。用户约定的假设：两题八条轨迹 = 两条原始 + 六条续跑，每题三个检查点。
- 离线选择结果：40 个来源、**120 个点、每源恰好 3 个**；21 个联合平台起点、15 个显式编译回退点、84 个标记为上下文备用；每源的"核心点数"（平台/回退）分布 0:20、1:10、2:4、3:6；38 个剪枝参考、1 个已验证未剪枝补充、1 个失败原始（无参考）；108 个唯一种子状态检查：80 通过、28 拒绝（13 个解析失败、15 个 Lynette 差异）；最终 120 个选择种子都通过 Lynette 审计。选择结果 SHA-256 `67878b98…`。
- 验证：142 个测试和 13 个子测试通过（用真实的原生 Reflect 入口加伪传输）；用全部 40 条真实原始轨迹和假 provider、零输出卡片做的冒烟：20 个原生批次，最大用户输入 826,938 UTF-8 字节；相邻来源配对在批次 11 前就超出保守准入（编码后的原始证据 1,276,875 字节），改用"最大原始配最小原始"的确定性配对解决。
- 结论/局限：开发/集成证据，没有新付费 hint、actor 分支、模型卡片、下游评测。后备点不是"停滞"证据。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261003-123847-extensible-checkpoint-selector-and-native-skillopt-two-task-card-batches/ENTRY.md`、`RESULTS.md`；`research_memory/CURRENT.md` "Extensible three-point selector and native card adapter implemented (2026-10-03)"。
- 产物：外部 `$RUNS/skillopt-verusage/checkpoint-rule-v1-20261003-dev03/`；代码提交 `25efc78`、`c3f238b`（"add autonomous card discovery and offline routing review"）、`f3d0c36`（"integrate hindsight forks with native SkillOpt and recovery"），均在分支 `feat/skillopt-fork-packets-20260918`。

### E25. 38 源 hindsight 分叉 + 原生卡片 + validation20 四条件（10-06~07）

这是 10 月的主实验。

- 动机：执行经用户重新对齐后的"原始 + 多分支 → 同题分组 → 原生 SkillOpt Reflect 提卡 → 从零下游评测"管线，并和"初始 skill、原生 SkillOpt、只用原始轨迹的卡"并排比较。
- 做法：
  - 来源题：**38 个训练源**（用户语音指示：先排除原始超时的 1 题，和逐行剪枝长期超时的那个"已验证但剪枝未完成"的补充题，两者推后；所以不是 40 也不是 39）。
  - 检查点：每源 3 个、共 **114 个检查点**，实际分布：平台起点 18（15.8%）、编译回退后 12（10.5%）、上下文补点 84（73.7%）；备用点覆盖 34 个题，其中 20 个题只有备用点。
  - hint 分叉：teacher（DeepSeek V4 Pro）看已验证的最终答案、当前状态、停滞上下文，给 hint；续跑 actor 只获得过去上下文、当前代码和筛查过的 hint，不直接获得最终证明（实际进程里 teacher 私有文件、卡库、参考在 actor 进程根里被确认不可见）。38 原始 + 114 分支 = 152 条逻辑轨迹（不是 160；160 是下游评测次数）。续跑 actor max、1800 秒；下游 600 秒。
  - 卡片提炼：每个 batch 分析两题、每题一条原始加三条分支共 8 条逻辑轨迹，共 19 个 batch；用原生 SkillOpt Reflect 入口的 cards-only 适配（不是未修改的完整 SkillOpt 训练）。最终原始卡 **63 张**、增广卡 **78 张**，另有冻结的原生 SkillOpt 基线。每张卡含 Trigger / Action / Why / Validate / Avoid when。
  - 评测：validation20、4 条件（initial / native SkillOpt / 原始卡 / 增广卡）× 每题 2 次 = 160 次；DeepSeek V4 Pro/max，600 秒。卡片使用方式：自主读取——部署只给 title/Trigger 索引和任意 ID 的 reader，没有固定检索排序或 top-k，没有强制读取。
- 过程中的基础设施事件（均在日志里完整记录，结果未被改写）：一次共享存储 ENOSPC 磁盘空间耗尽、第 5 次请求没有响应也没有账本记录（保守未知上界 USD 2.67611124，单独记录）；augmented 006 号卡被独立审查发现把"含变量的 trigger 模式"与"ground 匹配实例"混淆而被拒绝，整批 006 配对用原生 Reflect 重生成（不手改）；在 160 次评测期间，一次上游 SSE `IncompleteRead`（2026-10-07 04:00:20Z）使共享 bridge 的错误锁存，已保存 64 条结果（48 个 V2、12 个 V1、4 个 V0），60 条技术有效；只重跑 4 个因传输而无效的整题 + 96 个未运行的槽位，于 09:08:27Z 完成，共 13 个排空的批次、无新的传输重试、无新的未知用量；不重跑普通失败/超时。
- 结果（validation20，每臂 20 题 × 2 次）：

| 条件 | 预算内成功 | 含晚到最终双通过 | 超时 |
|---|---:|---:|---:|
| Initial | 31/40（77.5%） | 32/40 | 9 |
| 原生 SkillOpt | 31/40（77.5%） | 31/40 | 9 |
| 原始轨迹卡 | 31/40（77.5%） | 32/40 | 9 |
| 增广卡 | 32/40（80.0%） | 33/40 | 8 |

  - 主比较：增广减原始 = **+2.5 个百分点，95% 题目聚类 bootstrap 区间 [−5, +10] 个百分点**（20 个独立题、两次重复一起采样、10,000 次、种子 20261006）；两个题平均 +0.5 次、一题 −0.5、17 题持平。结论：**不确定，不能认定增广有效**。
  - 资源（选定的 160 次，已结算账本）：

| 条件 | prompt token | 输出 token | 估算 actor USD | actor 秒 |
|---|---:|---:|---:|---:|
| Initial | 44,406,584 | 911,426 | 6.493197744 | 10,297.9 |
| 原生 | 44,314,759 | 963,886 | 6.683933608 | 10,880.9 |
| 原始卡 | 44,595,108 | 922,273 | 6.743518232 | 10,401.0 |
| 增广卡 | 54,655,395 | 888,616 | 7.263744312 | 10,494.5 |

  - 在 16 个题上 30 对共同成功的配对：原始 vs 增广 prompt token 16,600,762 vs 24,460,074（+47.3%）、输出 371,270 vs 434,524（+17.0%）、actor USD 2.748865504 vs 3.508795312（+27.6%）、actor 秒 4,470.8 vs 5,238.1（+17.2%）；成功条件化，非无偏因果估计。（全部运行口径：增广相对原始耗时 +0.9%、费用 +7.7%。）
  - 检索使用：原始卡 13/40 次运行读了卡、共 32 次读取；增广卡 19/40 次运行、61 次读取；原始卡 1 次被标记的直接读库。
  - 三个"不一致配对"（两个只有增广成功，一个只有原始成功）逐条复核：a23/r1 与 b9/r2 两侧在 600 秒前已有安全的已验证证明，之后的清理/收尾造成相反的超时差距；9ee/r2 增广的证明在其唯一一次 052 号卡正文读取之前已完整。因此净多出的那 1 次及时完成并非"检索或学习"的孤立因果证据。
  - 一个预选的匹配案例（a23a4969…，重复 1）：增广正确拒绝 029/047（缺 helper/稳定性对象），部分采用 057 并加入蕴含桥，202.723 秒正常完成；原始读 025 但证明了两个新 helper，485.617 秒首次安全通过，随后清理回退再恢复，在 600.559 秒被截止，其最终证明通过但保存的 episode 是 V1/超时。
  - 费用（不是发票）：选定 160 次的 actor 指标投影 USD 27.184393896；恢复阶段新物理 2,680 次请求 USD 17.314755480；整个 campaign 的已知物理费用 USD 60.560649908（含学习、修复、无效父尝试、恢复，无重复投影）；四个历史未结算请求的保守上界 USD 6.627021720，单独记录；共享的 40 源原始采集 USD 5.675279016（另有其未结算上界 USD 1.83904512）。
- 结论：管线完成（被支持）；小幅正向得分（描述性被支持）；**下游改善不确定；效率改善没有建立**；最优检查点选择、hint/检索的因果收益、封存泛化均未建立。
- 局限：84 个上下文备用点（73.7%），20 个题只有备用点，所以不是"每题三个真实长停滞点"的干预；进度只是相对于真值的文本代理；每条件只学到一个卡库、只用 validation 评测；源匹配但不是算力匹配（增广与质量修复的预算不同）；没有学习随机种子的方差覆盖；同题的三条分支不是三个独立任务；缺同检查点、同预算的无 hint 对照（114 条分支全部终点双验证，17 条分支最终文本与原始相同，不能证明 hint 的因果收益）；卡库的独立支持弱：78 张卡里 71 张只有一个独立源题、7 张有两个源题；另有 7 张卡只有原始轨迹证据。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261006-024326-authorized-hindsight-hint-forks-grouped-native-cards-and-downstream-campaign/RESULTS.md`、`ENTRY.md`、`PLAN.md`、`CASE_STUDIES.md`；`research_memory/CURRENT.md` "Authorized campaign narrowed to38 training sources (2026-10-06)"、"Authorized hindsight campaign COMPLETE: validation20 evidence (2026-10-07 09:08 UTC)"、"Evaluation transport failure"、"Storage failure"。114 点分布与 71/7/7 的数字来自 `research_memory/projects/verus_self_evolving/notes/20261011-010654-…/REPORT.md` 第四节和 `research_memory/CURRENT.md` "Prior augmentation utility audit"/"Retrieval guidance validation and paired failure analysis" 段。
- 产物：分支 `feat/skillopt-fork-packets-20260918`，提交 `25efc78`、`c3f238b`、`f3d0c36`、`65f6228`（"export saved full traces and audit campaign results"）、`4d29af0`（"record recent campaign results and inference-card review"）；外部运行 `$RUNS/skillopt-verusage/train38-hindsight-native-20261007-aQfE7o/`、`$RUNS/skillopt-verusage/evaluation-resume-20261007-ri57is/`（汇总 `analysis/hindsight-summary/summary.json`，SHA-256 `91d0860a…`）。

### E26. 紧凑索引与一次真实 trace 演示（10-07）

- 动机：原来的索引和卡片 title/Trigger 重复，入口很长，且读卡发现次数有限；先做工程层面的瘦身，并让用户看到一条真实的 trace。
- 做法 1（`20261007-180217`，辅助/开发，无 live 评测）：把标题等于 Trigger 或没有标题的条目去重、默认保留完整 Trigger、可选的独立审查过的描述映射；用 7 个合成开发状态、不使用验证任务或封存测试。
- 结果 1：原始 63 卡入口 UTF-8 字节 26,462 → 14,336（−45.8%），增广 78 卡 35,342 → 18,836（−46.7%）；全部 ID 可见性与精确的卡片正文读取不变（141 → 141、141 → 141 次 reader 子进程返回，完全等于源卡内容）；新部署的 `cards.json` 哈希等于冻结卡库哈希；123 个测试通过（首次用系统 Python 有 9 个缺 `openai` 的导入失败，不是逻辑回归）。七个适用性案例是由卡片前提推导的"假设判定"，观察字段留空，不能报告"7/7 准确"。
- 做法 2（`20261007-183017`，用户授权的恰好一次真实演示）：一个已被分析过的 validation 题 `599792dd13f472f45fa4`（`AL__always_distributed_by_and`），增广 78 卡 + 紧凑索引。
- 结果 2：actor 70.58 秒（含独立验证共 71.55 秒），最终 Verus 1 verified、0 errors，保持检查通过，V2_TRACE；正文读取 0、直接读库 0；14 次 provider 请求均计量；prompt token 257,002（缓存命中 247,424、未命中 9,578；跨全部轮次累计，不是初始 prompt 大小）；completion 5,278（含 reasoning 3,786）；估算 USD 0.022215248。
- 结论：支持"干净部署、可执行"；agent 看到了完整索引但从未读正文，所以没有"读→采纳"链；不能说明卡片因果。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261007-180217-compact-autonomous-card-index-and-offline-applicability-review-implementation/ENTRY.md`；`research_memory/projects/verus_self_evolving/experiments/20261007-183017-one-real-deepseek-pro-compact-index-trace-demonstration/ENTRY.md`；提交 `c3f238b`。

### E27. 卡片修正 + 短索引 + 标准库读取权限：冒烟与完整 validation20（10-08~09）

- 动机：独立审查发现若干张卡的条件/语义有错（006/015/018/023/057/069/071/072），入口还很长（35,342 字节），并且 actor 无法读安装的 vstd。
- 做法：人工修改 8 张卡正文（006、015、018、023、057、069、071、072），给全部 78 张卡写短路由描述（入口缩到 11,545 UTF-8 字节、索引 1,217 个空白分词），加一个窄范围的"只读已安装 vstd 目录"权限；同时启用公共 provider 响应的完整捕获。"旧"条件 = 原冻结 augmented78，"新"条件 = 修正包。**这是一个组合改动**，不能归因于索引本身。
- 冒烟（4 个已分析过的 validation 题，各条件 1 次，共 8 次）：4/4 对 4/4；old/revised 请求 142/66，prompt token 5,854,198/1,499,842，completion 85,775/30,569，actor 秒 1,027.188/381.056，估算 USD 0.733946/0.264058；总 USD 0.99800448、208 次计量请求、无错误。
- 完整 validation20（再跑剩下 16 题 × 2 条件 = 32 次，加上冒烟 8 次共 40 次；10-09 06:09:36 UTC 结束）：

| 指标 | 旧（augmented78） | 修正新版 |
|---|---:|---:|
| 双验证通过 | 15/20 | 16/20 |
| 600 秒超时 | 5 | 4 |
| prompt token | 30,081,083 | 24,188,312 |
| 缓存未命中 token | 622,523 | 502,552 |
| completion token | 512,492 | 396,488 |
| actor 秒 | 6,477.041 | 5,063.193 |
| 估算 USD | 2.591690 | 1.944083 |

  - 配对：15 题两边都通过、仅修正新版通过 1 题（`62ff0a3c…`，过滤序列谓词引理：旧超时，新 113.769 秒双通过）、0 题回退、4 题两边都超时。变化：actor 时间 −21.8%、费用 −25.0%。冒烟 4 题 vs 其余 16 题：其余 16 题估算费用 USD 1.857743 → 1.680025（约 −9.6%），远不如冒烟 4 题那样显著。共同成功的 15 对：actor 秒 3,474.586 → 2,547.423，估算 USD 1.540484 → 0.961708。可见的读正文 episode 数：旧 10/20，新 2/20。合并花费 USD 4.535772824（1,178 次计量调用，无错误、无未知费用）。
- 结论：这是值得保留的工程修正（总体 +1 题、省钱省时），但幅度收缩、并且是组合改动。
- 局限：权限、索引、正文改动、随机探索、缓存/顺序/价格时段都没有分离；仍是开发验证，不是无偏确认；没有证明读卡被正确采纳或因果受益。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261008-195632-reviewed-card-repair-short-routing-full-provider-capture-and-validation-smoke/ENTRY.md`；`research_memory/projects/verus_self_evolving/experiments/20261008-234208-frozen-repaired78-full-validation20-continuation/ENTRY.md`；`research_memory/CURRENT.md` "Card repair and reviewer-gated validation COMPLETE (2026-10-08)"、"Frozen repaired78 full validation20 COMPLETE (2026-10-09)"。
- 产物：提交 `3c39643`（"Preserve reviewed card repair and completed validation20 baseline"）；外部 `$RUNS/skillopt-verusage/card-repair-validation-20261008-3gtA3H/`、`$RUNS/skillopt-verusage/full-validation20-20261008-6kHSjI/`。

### E28. 检索机制审计与"可选检索引导"对照（10-09）

- 动机：想弄清"读卡到底有没有用、应该怎么读"，并测试"给一段可选的诊断驱动检索提示"能否提高读卡的有效使用。
- 做法：先做离线审计（`scripts/audit_card_trace_use.py`、`scripts/audit_augmentation_evidence.py`），再对 validation20 做同期对照：control = repaired78，对比 = 同卡库、同索引、同权限、同模型，加入 1,644 UTF-8 字节的可选 `DIAGNOSTIC_RETRIEVAL_GUIDANCE`；DeepSeek V4 Pro/max、600 秒、2 worker，各 20 题 × 1 次共 40 次。
- 审计发现：旧（augmented78）在 10 个 episode 里有 34 次正文返回，新（repaired78）在 2 个 episode 有 2 次；没有命令级的直接读库；公开 reasoning 引用了 024/038/042 号卡而没读正文，说明索引本身有影响；38 条原始、114 条分叉的终点双验证全部由独立脚本复现；17 条分叉的最终文本哈希与原始相同；同组文本多样性（1:1，2:7，3:8，4:22）；53 张卡同时引用原始与分叉、18 张只引用分叉、7 张只引用原始；71 张单题支持、7 张两题支持；点来源 84 上下文备用、18 联合平台起点、12 编译回退后，35 张卡只有备用点分叉引用、36 张含平台/回退引用、7 张无分叉；独立审查补充：20/38 组全是备用点、17/38 组三个上下文用同一源码哈希、7/18 个平台未知错误数、最小平台 107 token。
- 结果：

| 指标 | control | 带引导 |
|---|---:|---:|
| 预算内双通过 | 16/20 | 13/20 |
| 超时 | 4 | 7 |
| 估算 USD | 2.606243112 | 3.110040824 |
| 读卡正文的 episode | 1 | 5 |
| 正文返回数 | 3 | 13 |

  - 配对：12 题两边都过、3 题两边都不过、4 题只有 control 过（引导组"输"）、1 题只有引导组过。970 次调用，无上游失败，无 provider 无效。
  - 4 个"输"的题，引导组一个正文都没读，也没有直接读库命令：`aded…` 精确的负量词 trigger 匹配失败；`a23a…` 在没有反馈的情况下扩展未证明的泛型蕴含 helper，只在最后一次请求里想起读卡；`3ce…` 把已给定的外部体引理重新证明，并把"已有的受信背景"当成被禁止使用，转去找不存在的 assert；`9b9f…` 漏了 assert 括号、把语法错误当成时序关键字问题，直到约 467 秒。四个"输"的题 reasoning token 37,382 → 120,905；引导组 provider 活跃时间 2,345.54 秒，占 actor 总秒 2,402.07 的绝大部分。有 9 次 reader 返回命令报告的耗时是四舍五入的 0.0000 秒——没有观察到长时间的读文件延迟。一个"赢"的题 `b9e5384e…`：control 56 条命令项、没有补丁、超时；引导组 10 次补丁、12 次验证器命令，539.8 秒通过。
  - 结论：**不默认启用该引导；单次负面结果；读得多不等于改进**；"读卡浪费时间"也不成立。
- 局限：validation20 已被重用；一次随机运行；引导是否导致退化由多个因素混淆（可见索引、先验知识、随机路径）；读取次数和任务难度混淆。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261009-025529-augmentation-utility-retrieval-mechanism-audit-and-controlled-repair/ENTRY.md`；`research_memory/CURRENT.md` "Retrieval guidance validation and paired failure analysis COMPLETE (2026-10-09)"、"Prior augmentation utility audit and run-start snapshot (superseded)"。
- 产物：提交 `b567aa3`（"Add optional diagnostic retrieval guidance and matched validation audit"）、`85bc840`（"Record … audit checkpoint limitations and active guidance comparison"）；外部 `$RUNS/skillopt-verusage/retrieval-mechanism-audit-20261009-i8ZabJ/`。

### E29. 依据轨迹的任务范围与"诊断优先"修复（10-09，本地探针，无新模型调用）

- 做法：对 E28 里 4 个"输"的题与 1 个"赢"的题做轨迹层面的失败分析，并做 4 个本地（CPU + Verus 0.2025.09.12.bb1f342）探针，每个求解器 30 秒超时：(1) `3ce00a38…` 任务范围误解：保留给定的 2 个声明、只补短的已给引理链，Verus 0 verified/1 error → 1 verified/0 errors，Lynette 通过；(2) `9b9f6cce…` 诊断层误判：机械地给普通 assert 条件加括号，语法错误消失、Lynette 通过，但仍有 2 个语义断言未证；(3) `a23a4969…` 精确实例化与缺失假设：只补上 `lemma_entails_unfold`，该 helper 的失败消失（3 verified/2 error 组 → 4 verified/1 error 组），但主定理仍有两个前提依赖的引理没有构造前件；(4) `aded7990…` 数学等价不等于 trigger 等价：从已验证的 control 证明出发，把恰好一个 lambda 应用断言换成 beta 归约后的等价形式——失败（2 verified/1 error），换回精确项通过（3 verified/0 errors）。
- 随之实现：共享任务提示里"禁止**引入**绕过、保留已给的受信声明、允许基于契约调用"，"先做最小的解析/类型/模式/范围修正"；新增选择性使用的 `diagnostic-first-v1.md` Executive（1,899 UTF-8 字节，SHA-256 `99584a8a…`；原 `initial.md` 字节不变）。没有往部署的 skill 里放任何验证任务的编号、答案或证明代码。
- 结论：本地证据支持"任务范围"与"诊断/精确项"是真实的瓶颈；**模型是否因 prompt 遵守、解出率是否提高没有测**（没有新模型运行）。
- 局限：全部从已见到的 validation 轨迹推出；2 个探针完全验证，2 个有意保持部分结果。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261009-174435-trace-grounded-task-scope-and-diagnostic-first-repair/ENTRY.md`；`research_memory/CURRENT.md` "Trace-grounded task-scope and diagnostic-first repair COMPLETE (2026-10-09)"。
- 产物：提交 `c9bb14b`（"fix: clarify trusted proof background and diagnostic-first repair"，10-11）；外部 `$RUNS/skillopt-verusage/trace-grounded-repair-20261009-VyNDlm/`。

### E30. diagnostic-first Executive：六题试点、完整 80 次（中断）、完整重跑（10-09~10）

共同点：共同修正过的 TASK + repaired78 卡库/索引/reader/权限，只比较两个 Executive（原 initial vs diagnostic-first），DeepSeek V4 Pro/max/600 秒/2 worker；这不检验增广 vs 不增广，且两臂同享 E29 的任务范围修正，所以无法分离那项修正。

**(a) 精选六题试点（10-09，24 次）。** 六个被选的已见 validation 题 × 2 个 Executive × 2 次重复；2026-10-10 00:05:41Z 结束；874 次计量请求，无错误。

| 指标 | 初始 Executive | diagnostic-first |
|---|---:|---:|
| 预算内 Verus + Lynette 通过 | 9/12 | 11/12 |
| 含超时验证的最终双通过 | 10/12 | 11/12 |
| actor 超时 | 3 | 1 |
| actor 秒合计 | 4,092.825 | 3,069.678 |
| prompt token | 28,179,978 | 21,785,083 |
| completion token | 449,064 | 320,782 |
| reasoning token（completion 的子集） | 360,501 | 254,733 |
| 估算 USD | 1.734913576 | 1.342586212 |
| 读正文 episode / 次数 | 0/0 | 2/7 |

  变化：actor 秒 −25.0%、prompt −22.7%、completion −28.6%、费用 −22.6%；合计估算 USD 3.077499788。按题通过数（初始/新）：aded7990（量词 trigger）1/2、1/2；a23a4969 2/2、2/2；3ce00a38 2/2、2/2；9b9f6cce 1/2、2/2；b9e5384e 1/2、2/2；599792dd 2/2、2/2。配对：8 对两边都过、3 对只有新版过、1 对只有初始过。两个新版读卡的 episode，其余通过并没有读正文，不能把增益归于读卡。
  - 局限：选择的是已见题、只有两次重复，不支持留出或显著性；"在 b9e 的初始重复 1 最终双通过但 actor 超时，不算预算内成功"。

**(b) 完整 validation20 × 2 臂 × 2 重复 = 80 次（10-10，中断）。** 启动于 2026-10-10 05:17:42Z；06:20Z 停止，因 `6a728…` 题 repeat 0 的一次上游 HTTP `IncompleteRead`（4,083 字节）使 bridge fail-closed。已保存 28 条记录，26 条 provider 有效（13 对）、2 条无效，52 条未启动。仅有效记录：预算内双通过 初始 11/13、新版 9/13，超时 2 对 4；含无效的原始计数 11/14 对 10/14 不应当作有效效率计数。记录 USD 2.529862，一次错误请求无计量/无用量，所以账单不完整。**没有完整验证结论**，这批结果"停放"，不与下面的重跑混用。

**(c) 完整 validation20 单次重跑（10-10，40 次，全新运行，不复用 (b) 的结果）。** 2026-10-09 23:54:25 PDT 起，01:49:16 结束，114.85 分钟；40 个唯一单元，855 次计量请求，无上游错误。

| 指标 | 初始 Executive | diagnostic-first |
|---|---:|---:|
| 预算内 Verus + Lynette | 14/20 | 15/20 |
| 600 秒超时 | 6 | 5 |
| 20 题平均 actor 秒 | 319.49 | 342.75 |
| actor 秒总计 | 6,389.84 | 6,854.97 |
| prompt token | 14,503,327 | 15,080,213 |
| reasoning token | 274,854 | 289,247 |
| 请求数 | 422 | 433 |
| 估算 USD | 2.548294496 | 2.676944952 |
| 读卡正文的 episode / 次数 | 2 / 6 | 4 / 11 |

  新对旧：actor 时间 +7.28%、prompt +3.98%、reasoning +5.24%、费用 +5.05%；合计 USD 5.225239448。配对：14 题两边都过、5 题两边都不过、1 题只有新版过（`a23a4969…`：旧 600.36 秒超时，新 502.70 秒通过）、0 题只有旧版过。六题试点子集 3/6 对 4/6，其余 14 题两臂都是 11/14：**1 次的增益完全落在先前分析过的试点子集内，其余 14 题没有解出率差异；试点约 25% 的时间节省没有复现**。三个"都通过但变慢"的题（b97aaebc 216.3 → 520.8 秒、599792dd 133.7 → 350.4 秒、31ee3310 262.2 → 438.7 秒）都没有读卡正文，所以不能用读卡延迟解释。两臂都不过的 5 题：aded7990、3f17ea7c、0e8d3ca5、08d1a2c2、b9e5384e，全部 11 个未解 episode 都是普通 600 秒超时。
- 结论：解出率 +1/20（+5 个百分点）、资源略退步，没有证明更好；不能把 diagnostic-first 当成已证明的改进。
- 来源：(a) `research_memory/projects/verus_self_evolving/experiments/20261009-diagnostic-first-executive-pilot/RESULTS.md`；(b) `research_memory/projects/verus_self_evolving/experiments/20261010-executive-full-validation/ENTRY.md`、`INCIDENT.md`、`PILOT_CASE_AUDIT.md`；(c) `research_memory/projects/verus_self_evolving/experiments/20261010-executive-single-rerun/RESULTS.md`；`research_memory/CURRENT.md` "Fresh single-repeat40 rerun COMPLETE"、"Full validation20 Executive scale-up STOPPED / PARTIAL"、"Diagnostic-first Executive repeated pilot COMPLETE"。
- 产物：提交 `f35f011`（"add paired Executive validation and transport-safe checkpoints"）；外部 `$RUNS/skillopt-verusage/executive-pilot-20261009-NYYmFA/`、`$RUNS/skillopt-verusage/executive-full-20261010-YUSsK2/`、`$RUNS/skillopt-verusage/executive-single-20261010-I5C6Z6/`。

### E31. 冻结检查点的卡片暴露四臂诊断（10-10）

- 动机：弄清"发现、应用、搜索"哪个环节出问题。
- 做法（用户批准）：冻结同一 Executive、正文、TASK、代码检查点与工具权限，4 个保存的代码检查点 × 4 种卡片暴露方式各 1 次 = 16 次：①无卡；②直接给预先判断适用的卡（两个案例有已审阅适用建议 001 或 006/058；另两个没有确认的精确匹配，作为信息相同的负对照）；③repaired78 短索引、自主读卡；④同索引加可选的分页关键词/全文查询。DeepSeek V4 Pro/max，600 秒/actor，2 worker，费用只记录。续跑是同代码的新会话，不是精确的历史对话回放。
- 结果（2026-10-11 04:20:49–04:57:42 UTC，约 36 分 53 秒）：16/16 完成，全部 provider 有效，11 解出、5 个普通超时。

| 暴露方式 | 成功 | 超时 | 全尝试累计输入 | 累计输出 | 估算 USD |
|---|---:|---:|---:|---:|---:|
| 无卡 | 3/4 | 1 | 6,433,132 | 80,769 | 0.367015 |
| 直接给适用卡 | 3/4 | 1 | 3,961,564 | 88,965 | 0.329348 |
| 原短索引、自主读卡 | 3/4 | 1 | 8,051,672 | 76,020 | 0.412153 |
| 原索引 + 可选查询 | 2/4 | 2 | 8,049,378 | 121,120 | 0.512758 |

  总估算 USD 1.621274688。按案例时间（秒）：62ff 过滤包含 26.8/41.5/64.9/49.2 都过；a23 量词 rely 等价 310.8 过/190.6 过/142.5 过/600.4 超时；599 always 合取 70.7/116.3/91.7/79.4 都过；3f17 pod 保持 四组都 600.4 超时。
  - **搜索工具零调用**：没有任何 actor 调用 `card_query.py`，所以搜索排序算法没有被检验；原索引的 4 个 episode 没有 `card_read` 返回。
  - a23 失败的查询组：用旧 ID reader 读了 058、077、029、070、006、025 六张（包括预先确认适用的 006/058），约 171.5 秒才读卡、约 218 秒才首次改证明；正确按 006 把量词证明换成 `implies`，随后说"应用 058"，却添加了展开的布尔蕴含断言，没构造触发 `entails` 量词实例化所需的精确时序可满足项，并缺一层必要的 always 桥接，之后陷入 SMT 与语法试验并超时。成功版本含形如 `assert(spec.implies(always(lift_state(vrs_rely(other_id)))).satisfied_by(ex));` 的关键一步。
- 结论：**找到适用卡并不足以保证正确执行**；单个随机续跑不证明"增加搜索说明导致退化"，尤其搜索工具并未被调用；也无"增广或检索的普遍收益"结论。
- 局限：一个案例间的成败分歧；单次格；"058 的抽象表述没有传达精确项形状"是待验证假说。
- 来源：`research_memory/projects/verus_self_evolving/experiments/20261010-231609-frozen-checkpoint-card-routing-four-arm-diagnostic/RESULTS.md`、`ENTRY.md`；`research_memory/CURRENT.md` "Card routing CHECKPOINT DIAGNOSTIC COMPLETE (2026-10-11)"；`research_memory/projects/verus_self_evolving/notes/20261011-010654-…/REPORT.md` 第八节。
- 产物：提交 `17c0c4d`（"add checkpoint card routing diagnostics and token audits"）；外部 `$RUNS/skillopt-verusage/card-routing-diagnostic-20261010-231609/`。

### E32. 成功/超时 token 普查与 10 月结果综合（10-10~11，只读分析）

- 综合（`notes/20261010-133959-…`）：5 个已完成的下游比较共 **304 条**选定的完整记录：**234 成功、70 普通超时、0 无效**。构成：160（E25 的主比较）+ 40（E27）+ 40（E28）+ 24（E30a）+ 40（E30c）。（E27 冒烟的 8 次已包含在 E27 的 40 次里，不重复。）最新诊断另有 11 成功 + 5 超时（E31），合计 320 条有效、245 成功、75 超时，**只用于清点，不能当成一个总体成功率**。估算推理费用：304 条共 USD 45.739190（成功约 22.906873、超时约 22.832317，超时占 49.9%）；E31 另 USD 1.621275；合计约 USD 47.360465——这只是所选结果的推理费用，不是整个项目支出。
- 同轮"新版对旧版"汇总（时间是含超时的 actor 秒累计，不是并行墙钟）：

| 轮次 | 实际改动 | 成功旧→新 | 超时旧→新 | 累计耗时变化 | 费用变化 |
|---|---|---:|---:|---:|---:|
| 增广主比较（20 题 × 2 次） | 原始卡换增广卡 | 31/40 → 32/40 | 9 → 8 | +0.9% | +7.7% |
| 修正 smoke（精选 4 题） | 8 张正文 + 78 短索引 + 标准库许可 | 4/4 → 4/4 | 0 → 0 | −62.9% | −64.0% |
| 修正完整（20 题） | 上述组合 | 15/20 → 16/20 | 5 → 4 | −21.8% | −25.0% |
| 检索引导（20 题） | 加可选引导 | 16/20 → 13/20 | 4 → 7 | +24.3% | +19.3% |
| Executive 小实验（6 题 × 2 次） | diagnostic-first | 9/12 → 11/12 | 3 → 1 | −25.0% | −22.6% |
| Executive 完整重跑（20 题） | 同上 | 14/20 → 15/20 | 6 → 5 | +7.3% | +5.0% |

- 同题同重复、两版本都成功的配对（成功条件化，描述性）：

| 对比 | 配对数 | 输入 | 输出 | 耗时 | 费用 |
|---|---:|---:|---:|---:|---:|
| 原始卡 → 增广卡 | 30 | +47.3% | +17.0% | +17.2% | +27.6% |
| 卡片修正组合 | 15 | −35.0% | −28.8% | −26.7% | −37.6% |
| 可选检索引导 | 12 | +6.3% | +1.3% | +0.6% | +4.5% |
| Executive 精选 | 8 | +0.04% | −34.8% | −26.2% | −16.3% |
| Executive 完整重跑 | 14 | +30.8% | +21.7% | +20.2% | +23.0% |

- 成功 trace 的平均资源（K = 千 token，输入含多轮缓存）：主实验 initial 31 条平均输入 453.61K、输出 14.07K、actor 157.9 秒；原生 31 条 685.66K/15.19K/176.7；原始卡 31 条 667.35K/13.36K/161.2；增广卡 32 条 816.72K/14.75K/177.8；修正旧 15 条 1041.13K/18.87K/231.6；修正新 16 条 654.99K/13.10K/166.3；检索引导对照 16 条 554.52K/11.24K/211.4，引导 13 条 808.72K/11.99K/229.5；Executive 小实验旧 9 条 1378.96K/28.33K/254.6，新 11 条 1432.67K/23.78K/224.5；Executive 完整旧 14 条 451.90K/10.01K/199.1，新 15 条 605.98K/13.29K/256.9。
- 超时里曾经通过的证明：70 条超时中 4 条已核实在截止前完整候选 Verus 与 Lynette 都通过（其中 `b9e` 的一条在通过后读 052 号卡清警告、继续编辑，破坏已通过的证明后超时）；1 条只有宿主最终检查通过、预算前时点不能确认；其余 65 条没有观察到完整双通过证据。历史分数不改。启示："证明找到"与"任务及时成功结束"不同，保存已通过候选、恢复候选、适时结束值得测试，但不能把 4 条都当成新停止规则必然挽回的收益。
- 持续困难的题：`3f17…`、`0e8d…`、`08d…` 在四条件 × 2 重复 + 三个完整对比中各 0/14（是相关重复，不是 14 个独立任务）。
- 其他：10-10 的"卡片检索问题审计"指出当前部署是"完整短索引 + 自主 ID reader"，不是历史的词法 top-3 搜索；78 张卡正文无空白归一化后的完全重复为 0，但有重叠机制族（006/018/023/057/069/074 围绕量词前提与 trigger；045/047/062/071 围绕 always 合取稳定性；055/065/068 围绕证明宏和导入保持）；没有找到"匹配的 oracle 暴露 vs 自主搜索重放"。10-11 的综合 Chinese 阶段汇报 `REPORT.md` 列出的"尚不能成立的"：增广稳定提高成功率或节约成本；当前选点更优；多读或少读卡更好；读卡 I/O 是主要退化原因；精选提速可以外推；未见题泛化已经证明。
- 来源：`research_memory/projects/verus_self_evolving/notes/20261011-010654-deepseek-proof-augmentation-cards-and-inference-comprehensive-progress-report/REPORT.md`（第二、五、六、七、十节）、`EVIDENCE.json`；`research_memory/CURRENT.md` "Success-only token and timeout census COMPLETE (2026-10-10)"、"Authoritative results synthesis COMPLETE (2026-10-10 Pacific)"、"Card retrieval question audit COMPLETE (2026-10-10)"；`notes/20261010-133959-…/{ENTRY,TASK_MATRIX,TOKEN_TIMEOUT_STATISTICS,CARD_RETRIEVAL_DIAGNOSTIC}.md`。
- 产物：外部 `$RUNS/skillopt-verusage/success-timeout-statistics-20261010-reviewed/`。

### E33. DeepScientist 自主研究试点（10-10~11）

- 动机：用户想让一个独立的自动研究控制器（DeepScientist，一个自主做研究的框架）围绕"从长修复 trace 中提炼、迁移、使用经验"这个问题独立提出假设并做实验，用来对照主线。
- 做法：隔离的 1.6.0 覆盖版服务；控制器 gpt-6.1-sol/high，空白上下文开场；"独立开场"（`opening-independent-001`，约 379 秒）先冻结 9 个解释 / 4 个种子假设；随后（`trace-experience-autoresearch/`）实现训练包与评测适配器：8 个 metadata 选出的训练探针（AC3/AL3/IR2）、19 个捐献任务（18 成功 + 1 失败，经保守的模块/名字/哈希排除；历史源是 1800 秒、初始通用策略，有收集偏差）；4 个条件 N（无附加经验）/G（通用非轨迹清单）/B（给分析器的原始局部轨迹证据）/A（分析器提炼的条件动作证据边界字段）× 8 探针 = 32 次；actor DeepSeek V4 Pro/max、600 秒、2 worker、不做普通重试；分析器 DeepSeek V4 Pro/high、至多 4 次调用、400,000 输入字节、32,768 输出 token 预留；上下文预算 1,024 UTF-8 字节（保守上限，不是精确 token 匹配）；阶段性估算 USD 20 的 actor + 分析器上限（协调器选的，不是用户总预算）；控制器消耗单列。先完成两次无经验的管线冒烟（都通过 Verus/Lynette/安全检查）。随后由 DeepScientist 原生"autonomous"模式接管监控、分析和下一步，另派后续至多 40 次新尝试（总上限 74 次 = 2 冒烟 + 32 + 40）、可用 8 个训练探针与 20 个已暴露的验证任务。
- 结果：pilot-001 完成 32/32（10-11 04:29:59 UTC）：**N/G/B/A 四个条件各 6/8 成功、2 超时、0 无效**，没有成功率分离。协调器报告其原生分析里 A 的总 token 比 B 高 41.07%（这是"native analysis reports"，不是可迁移增益）。之后原生续跑启动了 `coverage-002`（8 个开发验证任务 × N/S/L = 24 次），10-11 的最新实时检查为 4/24 完成；**其最终结果在本仓库里没有找到——未确认。** 期间还发现一次完成的 run 仍被列为 active/running、之后没有新分析的"停摆"，已通过一次原生恢复消息处理，并额外加了一个生命周期守护进程 `watch_controller.py`（每 60 秒检查，闲置 300 秒后恢复，冷却 600 秒）；一个框架的原始 artifact 扫描错误（对 list 型 JSON 排序）经投影缓存修复。
- 结论：没有证据说明新方法或自主研究有效；服务能运行 ≠ 研究在运行。
- 局限：1,024 字节上下文上限不等于精确 token 匹配；原始窗口与提炼信息的差异待独立分析；训练探针研究不与 304 条下游比较或 16 条诊断混合。
- 来源：`research_memory/projects/verus_self_evolving/runs/20261010-192355-independent-deepscientist-trace-experience-research-kickoff/ENTRY.md`、`runs/20261010-222104-continuous-trace-experience-pilot-execution-and-case-analysis/ENTRY.md`；`trace-experience-autoresearch/README.md`；`research_memory/CURRENT.md` "DeepScientist stalled continuation recovered (2026-10-11 06:47 UTC)"、"Continuous DeepScientist lifecycle guardian active (2026-10-11)"、"DeepScientist NATIVE AUTONOMOUS ownership verified"。
- 配套文献：10-10 自动研究工具侦察（`literature/20261010-155158-autoresearch-tool-practical-shortlist-october-2026/ENTRY.md`；`literature/20261010-172803-expanded-autoresearch-tool-and-blog-review-including-deepscientist/ENTRY.md`；`ideas/20261010-160133-trace-analysis-research-objective-and-autoresearch-plan/ENTRY.md`）：文档层面的七工具清单（ARIS、ShinkaEvolve、EvoScientist 等），没有安装/冒烟/效率结论。
- 产物：提交 `f7a4600`（"feat: preserve independent trace research adapters and lifecycle guardian"）；代码 `trace-experience-autoresearch/{prepare_packet,evaluation_adapter,run_campaign,watch_controller}.py`。

### E34. 十月卡片与轨迹的归档发布（10-11）

- 内容：用户明确授权把完整卡片与轨迹上传到既有的私有仓库（后来仓库已公开）。范围：十月 SkillOpt 实验证据（原始训练、hint/fork、原生卡、下游轮次、恢复副本和中断尝试），不含不相关的旧项目或独立研究。`research_artifacts/deepseek-20261011/` 索引 208,842 个路径 / 29,110 个唯一内容 / 179,732 个重复引用 / 64 个来源目录（这是存储盘点，不是实验数）；100 个归档卷共 1,710,643,894 字节（每卷 ≤ 40 MiB），4 次归档推送通过；独立审计核对 29,027 个归档成员与别名、凭据/个人路径扫描；`cards/` 下可读的 `original63.json`、`augmented78.json`、`repaired78.json`；12 个聚焦测试通过。"中断尝试不是完成的评测；mock/preflight 记录保留原运行名，不能与测量过的实验混用。"
- 此前本地提交（不含推送）：四组源码 `c9bb14b`、`f35f011`、`17c0c4d`、`f7a4600` 与文档组 `510b849`；聚焦 55 个测试通过；扩展回归 1,048 通过 / 11 失败，其中 9 个因沙箱 socket 限制，在放行后的 10 个 mock 测试重跑里通过，2 个旧的供应商哈希检查在干净跟踪的归档上通过（本地忽略的字节码是差别）——**不是一次全绿的完整套件运行**。
- 提交：`f944ed0`、`2de2695`、`a7ad22e`、`26094a5`（"publish reviewed October trace archives (1–4 of 4)"）、`045b9b2`（"add card banks inventories and trace restoration tools"），均 2026-10-11，分支 `feat/skillopt-fork-packets-20260918`。
- 来源：`research_memory/projects/verus_self_evolving/notes/20261011-142445-complete-october-deepseek-card-and-trace-private-repository-publication/ENTRY.md`、`notes/20261011-031434-reviewed-recent-inference-diagnostics-and-research-commits/ENTRY.md`；`research_artifacts/deepseek-20261011/README.md`；`research_memory/CURRENT.md` "October DeepSeek card/trace private publication COMPLETE (2026-10-11)"、"Recent implementation and evidence LOCAL PUBLICATION (2026-10-11)"。

---

## 7. 10 月中下旬：卡片的组织与表示

此阶段的所有文件都在分支 `feat/skillopt-card-organization-20261014`（基于 `045b9b2`）。仓库里的写作者在这里把"用户推荐的基线"称为固定配方：**共同修正 TASK + 原始 Executive + repaired78 短索引 + 匹配的工具/库权限**。

### E35. 卡片组织：扁平 78 卡 / 聚类整篇读取 / 聚类按需读取（10-11~14）

- 动机：怀疑"卡太多、没去重、读卡暴露不合适"是瓶颈；借鉴 Trace2Skill 的组织思想（不是复现其算法）做离线重组。
- 构建（全部模型调用都用 DeepSeek V4 Pro/max；构建上限 USD 5，实际累计 USD 1.74243608）：离线 LLM 语义路由器把 repaired78 的 78 张卡分配到全局分类。第一次 Router 调用到 65,536 completion token 上限仍未完成（估算 USD 0.29765604）；用户批准一次 131,072 上限重试，成功（累计 USD 0.59339940）；Reducer 37 个组合共 USD 1.71858236（含两次 Router 成本）；两个不安全的合并被撤回为原正文并保留审计痕迹。结果：**78 张源卡 → 72 条规则 → 37 个 reference**；候选入口缩到 7,957 字节（compact-v1，原 2.729 × 控制字节）。
- 评测的三个包：A 扁平 78 卡（repaired78，可选地读单张卡）；B 聚类后整篇读取（37 个 reference 含 72 条规则，读一个 reference 就返回全部）；C 按需读取（同样的 37 组/72 条规则正文，但多规则 reference 先给目录，agent 再选读规则或请求全文；另外改写了 23 条规则的提示、给 21 个多规则组加关系说明、更正 5 处共享 Scope——所以 C 是"读取接口 + 导航修订"的组合干预，不是纯粒度消融）。
- 评测设置：validation20 × 1 次，DeepSeek V4 Pro/max，600 秒，2 worker，Codex 0.147.0，上下文 1,048,576、单请求输出 131,072 token；同一本机 Verus 0.2025.09.12.bb1f342（与历史构建的二进制哈希不同，已获许可）。R1 比较 A/B，R2 用新跑的 B 与 C（R1-B 与 R2-B 的技能包哈希相同）。运行中遇到：provider `IncompleteRead` 使 bridge 错误锁存、v3 的 detached 驱动丢失、v4 在 25/40 单元停下、v5 续跑 24 保留 + 16 新；一个 A 臂 episode 因 `cp` 备份写入 candidate.rs 违反编辑协议而被分类 V0（不是失败证明）。评测总上限由 USD 20 改为 USD 30。
- 结果：

| 实验组 | 成功 /20 | V2 合规成功 /20 | 超时 | 输入 token | 输出 token | actor 秒 | 统一费率 USD | 正文读取的任务 /20 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R1-A 扁平 78 卡 | 13（65%） | 13 | 7 | 17,844,587 | 523,776 | 6,583.8 | 1.727309 | 5 |
| R1-B 整篇读取 | 14（70%） | 13 | 6 | 18,987,848† | 514,759† | 6,710.9 | 1.739567† | 9 |
| R2-B 整篇读取重跑 | 14（70%） | 14 | 6 | 21,125,654 | 442,632 | 6,389.6 | 1.634772 | 11 |
| R2-C 按需读取 | 14（70%） | 14 | 6 | 22,634,876 | 455,460 | 6,506.1 | 1.718837 | 5 |

  † R1-B 保留的一次正常超时有晚到用量缺失，列的是已知累计量。统一费率沿用冻结口径：缓存输入 0.022、非缓存输入 0.66、输出 1.98 USD/百万 token，不是当前市场报价。
  - 相对扁平基线的胜负：R1-B 同做对 13、新增 1、丢失 0；R2-B 同做对 12、新增 2、丢失 1；R2-C 同做对 11、新增 3、丢失 2。10 题四臂都过、4 题四臂都超时。R1 唯一多出来的是 `IR__delegation_map_v__impl4__new`（`6a7283f1…`；B 123.00 秒通过，A 600.36 秒超时）——历史上该题不是"从未解出"（此前 repaired78 38.070 秒通过、初始 Executive 无卡库 33.011/44.460 秒通过），B 的原始命令显示它没有打开 reference 正文，所以不能归因于读 reference。
  - 同轮配对资源：R1（账本完整的相同题 19 对）输入 +2.33%、输出 +1.34%、时间 +2.13%、费用 +1.81%；R1 双方均成功 13 对 输入 +10.11%、输出 +27.77%、时间 +25.41%、费用 +18.37%；R2（20 对）输入 +7.14%、输出 +2.90%、时间 +1.82%、费用 +5.14%；R2 双方均成功 12 对 输入 +0.17%、输出 −7.97%、时间 −7.86%、费用 −2.74%。
  - bootstrap（按题、10,000 次、种子 20261006）：R1 成功差 +5 pp，95% 区间 [0, +15]；R2 差 0 pp，区间 [−20, +20]。R2 后臂独有成功：`AL__tla_forall_not_equality`、`IR…keys_in_index_range_agree`；前臂独有成功：`AL__unpack_conditions_from_spec`、`AL__always_distributed_by_and`。
  - 丢失任务读取审计（10-14）：R2 里相对 A 输的 3 个 episode 都有正文读取，并不是"没读"；其中 B keys 在同一份候选上 Verus 596.0 秒通过、Lynette 598.5 秒通过，actor 在 600 秒被终止（结果 `proof_solved` 与 `safety_passed` 为真，但 `within_budget` 为假）——它按"超时"计分，不是证明没构造出，但冻结分数不变。
  - 全尝试保守预算占用（不是确认账单，含历史未知上界，不含技能构建费）：R1 USD 9.499876，R2 USD 6.874793。R2 计分集的"时段费率"估算：B USD 2.389451，C USD 2.450653；统一 offpeak：B USD 1.634772、C USD 1.718837。
- 结论：第一轮 13 → 14 题，严格 V2 合规成功数持平；第二轮成功率持平 70%，按需读取没有显示整体成功率或效率收益（输入 +7.14%、费用 +5.14%）；R2 里正文读取 episode 11 → 5、目录暴露 0 → 4，这不等价于检索能力下降，也不能判断卡片是否被正确使用。
- 局限：开发验证集、单次重复、20 题；B 技能树两轮一致但两轮是独立运行，波动不能当配置收益；C 同时改动多项；直接文件访问只留审计标志；读取不等于使用。
- 产物：分支 `feat/skillopt-card-organization-20261014`，提交 `5376581`（10-14，"publish card organization skills and four-arm evaluation"）；`research_artifacts/card-organization-20261014/`（`skills/A-flat78`、`skills/B-grouped`、`skills/C-selective`、`evaluation/REPORT.md`、`DETAILS.md`、`episodes.csv`、`metrics.json`、图、`contracts/round1`/`round2`、`construction/router.json`）。可离线验证：`scripts/verify_card_organization_publication.py`。
- 来源：分支上的 `research_artifacts/card-organization-20261014/README.md`、`evaluation/REPORT.md`、`evaluation/DETAILS.md`；`research_memory/projects/verus_self_evolving/experiments/20261011-trace2skill-card-organization/{ENTRY,PLAN,HISTORICAL_COMPARISONS,ANOMALY_AUDIT}.md`、`experiments/20261013-selective-reference-reading/{ENTRY,RESULTS,LOST_TASK_READING_AUDIT}.md`；`research_memory/CURRENT.md`（该分支）"Four-arm evaluation COMPLETE"、"v5 FINISHED: FULL40 CELLS"、"Additional-success task history VERIFIED"、"Lost-task reading audit COMPLETE"、"Card organization v4 STOPPED ON PROVIDER INCOMPLETE READ"。

### E36. 提示链提卡与七臂比较（10-15~22）

- 动机：既然旧卡（repaired78）读起来不一定有用，试一条"分阶段、可审查"的提炼链，并比较卡片的**表示形式**（散文、编号结构化、伪代码）。
- 提炼：10 个训练题，每题 1 条原始 + 3 条增广分支，共 40 条逻辑轨迹，完整历史全部保留（链分的是职责，不是切长轨迹）。A 事实（带证据引用的观察、代码改动、验证器结果）→ B 解释（限定范围与不确定性，不把捆绑的改动当孤立因果证据）→ C 动作（条件性的"检查、绑定、比较、探测、验证"，强调当前声明、前提、表达式形态与证明范围，而不是复制现成公式）。提炼模型 DeepSeek V4 Pro，阶段间人工审查；最终 10 张新卡中 8 张经语义修订（24 处字段编辑）、2 张内容不变——所以新内容是"提示链提取 + Codex 审查修订"，不是对"链本身"的孤立检验。旧臂是从 repaired78 里选出的 10 张卡（正文未重提取）。伪代码路线 20 条由 Codex 离线写成并对照源条款核对，不是付费优化器请求。
- 七臂：无 skill、旧散文、旧结构化（编号）、旧伪代码、新散文、新结构化、新伪代码；每臂 10 张卡（无 skill 为 0 张），可选读卡。同一内容族内三份 `SKILL.md` 字节一致；新旧两族的卡片描述与覆盖不同，所以比较同时含检索差异与内容差异。
- 评测：7 臂 × 8 个选定 validation 开发题 × 2 次重复 = **112 个有效 episode**；DeepSeek V4 Pro、600 秒、2 worker；评测 USD 20 / 累计 USD 70 的守卫；普通超时与失败保留；6 个基础设施/预算阻塞的尝试单列、不计作有效比较单元。
- 结果：

| 臂 | 双验证且 actor 在 600 秒内退出 | 600 秒内观察到双验证 |
|---|---:|---:|
| 无 skill | 12/16 | 12/16 |
| 旧散文 | 12/16 | 12/16 |
| 旧结构化 | 12/16 | 12/16 |
| 旧伪代码 | 12/16 | 12/16 |
| 新散文 | 14/16 | 14/16 |
| 新结构化 | 13/16 | 14/16 |
| 新伪代码 | 13/16 | 13/16 |

  有一条新结构化运行在截止前双验证但没有及时退出。部分新结构化运行显示出明显使用卡片指导、更少 token 或多一次通过；伪代码"没有一致优势"。读卡本身不证明采纳或因果；没有读卡正文的运行差异视为性能波动。
- 结论：新内容略好于无 skill 与旧卡（12/16 → 13–14/16），表示形式没有一致优势。
- 局限：小样本、已重复检查的开发题，不是留出测试；本设计者已看过汇总开发结果，所以伪代码变体"不是独立盲设计"；该仓库**没有 10-15 至 10-21 的单独实验记录**：脚本显示在七臂之前还有"结构骨架 hard 试点"、"局部实例化"、"检索重评估 R0/R1"和"索引消融"等阶段（`scripts/evaluate_structural_skeleton_hard.py`、`evaluate_local_instantiation.py`、`evaluate_retrieval_reassessment.py`、`evaluate_index_ablation.py`），但其结果数字没有在仓库里公开；只有一句历史引用："R1 曾增加读卡而降低通过"。**这些中间实验的数字未确认。**
- 产物：分支 `feat/skillopt-card-organization-20261014`，提交 `6832542`（10-22，"publish prompt-chain extraction and seven-arm skill bundles"）；`research_artifacts/skill-chain-seven-arm-20261022/`（`bundles/`、`material-views/`、`source-cards/`、`pseudocode-routes.txt`、`PSEUDOCODE_CONVERSION.md`、`manifest.json`）；脚本 `scripts/extract_chained_full_traces.py`、`run_ten_card_{facts,interpretations,actions,representations}.py`、`evaluate_ten_card_seven_arm.py`、`resume_ten_card_seven_arm*.py`、`render_reviewed_pseudocode.py`。
- 来源：`research_artifacts/skill-chain-seven-arm-20261022/README.md`（"Experiment scope and result"）；`research_memory/projects/verus_self_evolving/experiments/20261019-local-instantiation-skill-plan/REASSESSMENT_REVIEW_PROTOCOL.md`（引用了引导对照的历史数字 16/20 → 13/20）。

### E37. 索引 v2、主文 G1、前提句 G2（10-24~28）

共同设置：十张"新结构化"卡片（来自 E36 的 `new_skeleton`），DeepSeek V4 Pro/max、2 worker、600 秒；同样 4 个已知开发题 Rely、Unpack、De Morgan、Filter；主指标 = **同一份候选在 600 秒内被观察到 Verus 与 Lynette 都通过**；失败全部保留；重复标签只是调度块，不是共享随机种子。

| 批次 | 矩阵 | 对照 → 修改后通过数 | 主要发现 |
|---|---:|---:|---|
| 索引 v2（I0 原索引 vs I2 matching v2，只改索引） | 2 臂 × 4 题 × 2 = 16 | 5/8 → 6/8 | 有一些局部匹配与成本信号；失败后的"再检索"仍然没有出现 |
| 主文 G1（G0 原主文 vs G1 加三处短插入，两组都用 v2） | 2 臂 × 4 题 × 3 = 24 | 9/12 → 10/12 | 没有确立匹配或效率优势；G1 出现 1 次整库读取偏差 |
| 前提句 G2（G1 vs 单句替换后的 G2） | 2 臂 × 4 题 × 3 = 24 | 10/12 → 8/12 | G2 不保留；更多成本，预期的说明没有出现 |

- **索引 v2（10-24 完成，16/16）。** 主指标 I0 5/8、I2 6/8；正文读取总数两组都是 7，读卡 episode 3/8 与 4/8。账本估算费用 USD 1.810830 → 1.584631（−12.5%）、输入 11,341,742 → 9,781,809（−13.8%）、输出 279,443 → 235,323（−15.8%）、actor 累计秒 2,987.9 → 2,561.9（−14.3%）、已结算请求 257 → 228。总账本估算 USD 3.3954602，485 次请求均结算。按题（第 1/第 2 次）：Rely 通过/通过 → 通过/超时；Unpack 通过/超时 → 通过/通过；De Morgan 超时/超时 → 通过/超时；Filter 两组都 2/2。**特别案例**：v2 De Morgan 第 2 次，在 581.555 秒旧候选 Verus 通过，585.214 秒同候选 Lynette 失败（`Files are different`），598.209 秒模型删除 import 并展开宏生成另一个候选，600.998/601.004 秒宿主对最终候选独立 Verus/Lynette 均通过。最终文件有效，但按预定的"600 秒内同一候选双通过"指标仍算失败，主指标保持 6/8；若作为次指标报告"最终文件有效"是 7/8，不能替换主指标。读卡行为：v2 Unpack 在读 003 后 98.7 秒明确拒绝（"当前是空体后置条件失败，不是 helper 前置失败"），195.8 秒双通过，是"读后判不适用并不套用"的正面证据；v2 仍有不匹配候选读取、相关失败后不再读取、读完不补选。结论：匹配改善是局部的，v2 作为候选保留，不建议仅据净增 1/8 宣布胜出。
- **主文 G1（10-24 完成，24/24；09:02:55 UTC）。** G1 只有三处短插入（卡的选择要在义务/前提/范围变化时重新考虑、回看先前选择、把指导变成局部检查的步骤），G0/G1 共同修正读卡示例 ID（`card-001` → 有效的 `new-001`）。通过：Rely 2/3 → 2/3，Unpack 2/3 → 3/3，De Morgan 2/3 → 2/3，Filter 3/3 → 3/3，合计 9/12（75%）→ 10/12（83.3%）。资源：输入 12,849,636 → 13,077,457（+1.77%）、输出 351,623 → 342,828（−2.50%）、actor 秒 3,767.2 → 3,761.2（−0.16%）、请求 325 → 347、估算 USD 2.179434 → 2.159103（−0.93%）；合计 USD 4.338537104；672 次请求均结算。读卡：按需读取的 episode G0 5、G1 6；任何正文暴露 5 对 7；直接整库暴露 G1 一次命令 10 张（Filter 第 1 次，11.1 秒 `cat card_read.py && head -50 cards.json` 实际返回了全部十卡——违反共同的"禁止批量读库"说明，模型却在最终总结里说"没有咨询卡片"，与实际暴露不符）。后续补读：两组各一次（G1 De Morgan 第 3 次 142.8 秒读 009，但 009 要求的 execution-equality helper 前提不在当前；G0 De Morgan 第 3 次 597.5 秒读 005/006，太晚且无后续编辑）。结论：新正文净多 1 次通过，但没证明改善了"义务变化 → 找到适用卡 → 局部验证"的完整过程；**保留 v2 索引不受此批影响，新正文可保留为候选，不宜凭 9/12 → 10/12 直接提升为已验证的默认版本**。
- **前提句 G2（10-24 完成，24/24；12:51:44 UTC）。** G2 = G1 加一句"卡 ID—当前义务—步骤前提"的说明替换。通过：Rely 2/3 → 2/3，Unpack 3/3 → 2/3，De Morgan 2/3 → 1/3，Filter 3/3 → 3/3，合计 10/12（83.3%）→ 8/12（66.7%）。资源：输入 10,283,786 → 16,137,045（+56.9%）、输出 309,626 → 379,767（+22.7%）、actor 秒 3,426.9 → 4,165.0（+21.5%）、请求 273 → 387（+41.8%）、估算 USD 0.967195 → 1.247388（+29.0%）；整批 USD 2.214583272，660 次请求均结算。读卡 episode 3/12 → 2/12；"新增句子的直接目标"（卡 ID 与当前义务/步骤前提的联系说明）在公开说明里没有得到确认。**同样字节的 G1 在上一批与本批都是 10/12，但按需读卡 episode 从 6 降到 3、helper 正文返回从 11 降到 6**，说明相同 prompt 也能产生明显不同的读卡行为。结论：不采用 G2，保留当前 G1 + v2 作为这条实验分支的比较基线，G2 作为未获支持的候选归档（不是统计上确证有害）。
- **时间与成本（10-28，离线）。** 每题先对各臂所有重复求均值（含失败），再算"修改 / 对照"比，四题等权算术平均：

| 改动 | 端到端 | 最终 Verus 检查 | 累计验证命令代理 | 通过数 |
|---|---:|---:|---:|---:|
| 索引 v2 | 0.919 | 1.069 | 0.874 | 5/8 → 6/8 |
| 主文 G1（两组都用 v2） | 1.158 | 1.137 | 1.182 | 9/12 → 10/12 |

  索引 v2 端到端平均少 8.1%、累计命令代理少 12.6%、最终 Verus 却多 6.9%；G1 端到端多 15.8%、最终 Verus 多 13.7%、累计代理多 18.2%。按题（修改/对照）：v2 索引 Rely 1.241、Unpack 0.545、De Morgan 0.741、Filter 1.151；G1 Rely 1.136、Unpack 0.616、De Morgan 1.042、Filter 1.839。绝对时间尺度：索引批 I0 平均端到端 374.186 秒、I2 320.974 秒；主文批 G0 314.554 秒、G1 314.138 秒。验证命令窗口 97 → 72（索引批）。总 token 与费用（索引批合计，不是上面的时间比）：总 token −13.8%、输出 −15.8%、估算费用约 USD 1.811 → 1.585。
- 局限（整批）：4 个反复检查的开发题，每组每题 2–3 次，不能估计稳定的总体提升，也不能推断留出泛化或"有害漏读率"；三处 G1 插入一起改变，不能隔离单句效果；G1 + v2 不能直接与原七臂条件比较。
- 产物：分支 `feat/skillopt-card-organization-20261014`，提交 `4fc0a16`（10-28，"publish v2 index and G1 guidance experiment results"）；`research_artifacts/index-guidance-followups-20261028/`（`index_v2/`、`main_G1/`、`premise_G2/`、`timing/`，含 6 个精确的 bundle 与 diff、64 个标量 episode 行；`timing/recompute_ratios.py` 可离线重算六个比值）；`research_memory/projects/verus_self_evolving/notes/20261028-index-guidance-publication/ENTRY.md`；`research_memory/projects/verus_self_evolving/experiments/20261019-local-instantiation-skill-plan/`（`REASSESSMENT_RULE.md`、`INDEX_COMPACT_V1/V2.md`）。
- 来源：`research_artifacts/index-guidance-followups-20261028/README.md`、`index_v2/REPORT.md`、`main_G1/REPORT.md`、`premise_G2/REPORT.md`、`timing/REPORT.md`（均在该分支）。

---

## 8. 11 月 1 日到 5 日

没有找到任何提交、实验记录或研究日志条目。10 月 28 日之后的下一个提交是 11 月 7 日的证明时间度量研究（见下一章）。

---

## 9. 本章数字里需要特别说明的不一致与口径差异

| 项 | 不同说法与来源 | 说明 |
|---|---|---|
| 训练源题数 | 40（E20 的原始采集、E24 的 120 种子）；39（E22/E23 的成功原始轨迹）；38（E25 的 hindsight 分叉与卡片） | 40 = 全部；39 = 其中成功的；38 = 用户指示排除"原始超时的 1 题"与"剪枝超时的补充题"后的学习子集。来源分别见上文 E20、E22、E25 |
| 检查点数 | 120（E24：40 源 × 3，其中 21 平台 + 15 回退 + 84 备用）；114（E25：38 源 × 3，18 平台 + 12 回退 + 84 备用） | 两份选择不同样本空间；备用点都是 84 |
| "平台"总数 | 32 / 37 / 38 | 分别是仅覆盖的目标只、仅覆盖的目标 + 辅助、状态感知（E22/E23），不是矛盾 |
| 160 | 既是"每题 4 条轨迹"的上限（9-29 矩阵 J、组会 40 → 160），也是 E25 的下游 160 次评测，也是 E15 的 200 次中某些子集 | E25 的 160 = 20 题 × 4 条件 × 2 次；E25 的训练轨迹是 152 条（38 + 114），不是 160 |
| 最终卡片数 | 4（E12、E15）；63 / 78（E25）；78 → 72 条规则 / 37 个 reference（E35）；10（E36） | 不同实验、不同提炼设定 |
| validation20 上的"最高分" | 15/20、16/20、14/20、15/20、13/20、14/20 | 不同轮次的 TASK、卡库、价格时段、随机探索都不同，只有同轮同时对照才可直接比较，不能拼成因果升级曲线（E32 的口径说明） |
| 同一 Executive 初始条件 | E25 里 initial 31/40；E30c 里 initial Executive 14/20；E35 里 A 臂 13/20 | 分别是不同的轮次与重复数 |
| "未结算" | E20 开放预留 USD 1.83904512；E25 历史未结算上界 USD 6.627021720；E25 后期一个新的未知上界 USD 2.67611124 | 保守上界，不当零、不当已结算、不是人为的支出限制 |
| 估算费用的重算 | "时段费率估算" vs "统一费率" | E35 里并列给出；现有账本函数没有处理周末/节假日，可能高估 |

## 10. 本章没能确认的地方

- DeepScientist 在 10-11 之后的 `coverage-002`（8 个开发验证任务 × N/S/L = 24 次）以及后续原生研究的最终结果：仓库里只有 4/24 的实时快照，其后结果未确认。
- 10-15 至 10-21 之间的中间实验（结构骨架"hard"试点、局部实例化、检索重评估 R0/R1、索引消融 v1）：只有脚本和协议文件，没有结果数字；除了一句"R1 增加读卡而降低通过"的历史引用（来自 `REASSESSMENT_REVIEW_PROTOCOL.md`，实际对应 10-09 的 E28 数字 1/20 → 5/20 读卡、16/20 → 13/20 通过），其余未确认。
- 七臂实验（E36）具体用了哪 8 个 validation 开发题：README 只写"8 个选定题"，没有列出任务名；索引/G1/G2 批次列出的是 Rely、Unpack、De Morgan、Filter 4 个。**未确认。**
- 9-30 组会口述的"Qwen3.8 从 6/20 到 17/20"对应的运行：没有找到。**未确认。**
- 9-22 之前的 E12 记录里 A 条件的"普通 train-40 stage-1 skill"的具体学习设置，除了 SHA-256 `6d7deeba…` 与"来自 40 题"外没有更多细节。
- E15 的增广候选 SHA-256 在记录里有两个写法（`7c3dec0f…`），以 ENTRY.md 原文为准；本章正文因此引用时请以原文为准。
- 9 月 11 日到 13 日的"三组 checkpoint 续跑"最初的运行目录（`alternative-path-tasks-v1`、`full-reference-two-task-v1`、`no-reference-isolated-v2`、`no-reference-control-v1`）只在外部运行根下，仓库里只有压缩发布；原始账本不可在仓库里复核。
- 本章引用的 `$RUNS` 下的外部运行目录都不在仓库里（只有压缩的评审摘要与归档）。
