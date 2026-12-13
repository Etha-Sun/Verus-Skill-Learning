# 第 1 章　Skill learning 主线（上）：2026-07-02 至 2026-08-31

> 本章是[项目完整汇报档案](README.md)的一部分。

本章覆盖仓库初始化到 8 月底的全部实验。写法约定：

- 每个实验按"动机 / 做法 / 结果 / 结论 / 局限 / 产物"写；数字都来自仓库里的原始记录，括号或"来源"里标了出处。
- 路径都是仓库相对路径；运行目录写成 `$RUNS/<目录名>`（原始运行目录不在 Git 里）。
- "单次 rollout"指每个"模型 × 条件 × 任务"只跑了一次，没有重复种子，所以差 1～2 题不能当作稳定差异。
- 几处记录之间的数字不一致，集中写在第 6 节；查不到的写"未确认"。

## 0. 这一时期在做什么（一页版）

起点是 7 月初的一个想法：从 VeruSAGE（从真实 Verus 项目抽出的单文件证明任务集，Verus 是 Rust 的 SMT 证明验证器）的 agent 运行轨迹里，挖出可复用的"技能"（skill，一段能让 agent 少走弯路的文字指导），并用某种奖励信号判断技能是否有用。这一时期经历了四个阶段：

| 时间 | 阶段 | 主要问题 | 最终结论 |
|---|---|---|---|
| 07-02 ~ 07-14 | 离线规则回放 + InfoGain 奖励探针 | 技能/理由文本能不能让"参考证明"更可预测（InfoGain，信息增益：加了文本之后，模型给参考答案的对数概率涨了多少） | 工程可用；动作级 InfoGain 不能稳定胜过"无关文本"对照，07-13 按预设门槛停止；完整证明级信号较强但只有 3 条轨迹 |
| 07-17 ~ 07-25 | 从 hands-off 轨迹蒸馏知识（hands-off：模型自主、无人干预地用工具修证明）+ ATLAS 失败分类 + Qwen 校准 | 前沿模型成功轨迹能否蒸馏成短提示，让小模型或同一模型更省 token | 全局蒸馏提示 H2 没有提升（4/9 对 5/9），且更费 token；Qwen 的 Verus 调用被权限拒绝，存在混杂 |
| 07-26 ~ 08-05 | 三目标技能演化 + 检索式技能系统设计 | 用 LLM 反复改写整篇 SKILL.md，按 token / 小模型 / InfoGain 三种目标优化 | 不单调、不稳定；同题过拟合；结论是"整篇反复重写不是累积记忆"，转向小卡片 + 检索 |
| 08-06 ~ 08-27 | 在 VeruSAGE 上复现 SkillOpt + 固定划分 + 四模型评测 + Trace2Skill 基线 | SkillOpt（只演化一份外置技能文档、用验证集门控接受）在 VeruSAGE 上有没有稳定增益 | 选择集上每轮只差 ±1～2 题；留出的 test-20 上四个模型的"空白 vs S2"差为 -1、0、+1、+3，单次 rollout，无稳定提升 |

贯穿这一时期的教训：基础设施问题（输出被截断、Verus 版本不一致、API 限流、权限被拒）多次污染结果，有几个实验的"负结果"其实是基础设施缺陷造成的，文中逐个标出。

## 1. 名词（第一次出现时再解释一遍）

- **hands-off 轨迹**：前沿模型（Claude、GPT-5、o4 等）在 Copilot CLI 等 agent 外壳里自主修 Verus 证明的完整日志，本仓库的数据根目录里有 9,383 条主日志。
- **Lynette**：另一个检查器，比较"原始未证明文件"和"agent 修改后的文件"，确认没有改动可执行代码或规格（防作弊）。本项目里"解出"= Verus 验证通过 + Lynette 通过 + 输入文件没被改。
- **S0 / S1 / S2**：SkillOpt 的初始技能和后续被接受的技能；S1 是第一次通过选择集门控的技能，S2 是最终保留的技能（SHA-256 前缀 `15496115`，来源见 §E23）。
- **blank**：空白对照，没有提供任何技能文件。
- **ETtS（Expected Tokens to Success）**：含失败尝试在内、每个成功平均花的 token；越低越好。
- **F3 / V0 / V1 / V2**：轨迹保真度等级。V2 是完整可审计，V1 是被截断，V0 是无效；F3 是 skill-evolution-pilot 里"所有工具调用、编辑快照、用量都可复原"的检查。
- **选择集（selection）/ 训练集 / 测试集**：SkillOpt 的 40 训练 / 20 选择 / 20 测试划分；选择集用来决定接受或拒绝候选技能，因此选择集上的"提升"是被挑出来的（样本内）证据，不是留出证据。

---

## 2. 时间线与提交

（git 提交日期，`git log --since 2026-07-01 --until 2026-09-01 --all` 共 135 条；同一个工作常常在"feature 分支"和"整理过的 curated/main 分支"各有一份提交，哈希不同，下表以 main 上的为准，括号内是 feature 分支哈希。）

| 日期 | 提交 | 内容 |
|---|---|---|
| 07-02 | `0b57098`, `68107cb` | 初始化包；trace 数据模型与加载器 |
| 07-03 | `e8b7311`, `08f5206`, `5c84b44` | Verus 基元（motif）分类；规则挖掘；离线回放评分 |
| 07-04 | `743c40b`, `7ebc542`, `d554ed9` | 离线评估 CLI；记录离线回放基线；InfoGain 探针准备 |
| 07-05 | `d788d26` | teacher-forced（逐 token 强制解码）对数概率评分 |
| 07-11 | `3bcbce7` | 成对 InfoGain 分析 |
| 07-14 | `23d109c`, `b2071fb` | 三目标诊断和图；InfoGain CLI 与动作本体 |
| 07-19 | `c05b553`, `4ad9339`, `b085d64`, `1446435` | 无泄漏语料盘点；平衡选择；非交互 hands-off 外壳；执行计划 |
| 07-20 | `869af8f`, `5d21a81` | 按用户选择数据源；整理文档和结果；公开仓库 main 推送于 `5d21a81` |
| 07-21 | `eb4b9bc`, `56193d0`, `fdcf3da`, `37581a0`, `ad2c3ad` | 轨迹分析工作区；ATLAS 适配器；计划与审计记录；公开布局；agent 上下文迁移 |
| 07-22 | `b502140`, `30d97be`, `a6ee26d`, `c98f3df` | Qwen 校准与提示对照；ATLAS 配对 + 对照实验；Codex 三例基线；技能蒸馏综述 |
| 07-25 | `deefdab` | 完整 hands-off 日志保真度审计 |
| 07-26 | `a98d18c`, `2c85643`, `1071cac` | 技能演化试点运行时；隔离的试点；带审计的 Qwen agent 运行器 |
| 07-27 ~ 07-30 | `a28b3aa`, `4317b94`, `e3e2505`, `50a6229`, `8d7a14b`, `01dac13` | token 成本证据；InfoGain 评分和图；小模型证据；三目标分析汇总 |
| 08-04 ~ 08-06 | `23e4937`, `f1a91f4`, `f722ac9`, `6039034`（整理版）, `848d198` | 检索式技能系统方案；触发/索引/卡片契约；案例与 token 审计；SkillOpt 可行性设计 |
| 08-11 ~ 08-12 | `3bd00ec`, `1ab2516`, `80cf76f`, `6af1c1d` | SkillOpt–VeruSAGE 集成层；回放与失败分析；复现脚手架 |
| 08-13 | `2ba7b7d`, `4b59f9a`, `8734f06`, `1e3fc85`, `caf421e`, `46605e2` 等 | Codex-Flash Responses 桥；Pro actor 的 epoch 1；成本表 |
| 08-13 | `7dc1764`, `cbb7ca8`（trace2skill 分支） | IronKV 的 Trace2Skill 技能基线交付 |
| 08-14 | `f99f50b`/`26f94d5`, `d33b1ec`/`1bbad83`, `d6fc775` | 冻结 Claude 分层 80 题划分；加入固定划分数据；Codex–DeepSeek 评测外壳 |
| 08-17 ~ 08-18 | `3249732`, `9612008`, `01a8b55`, `83fd51b` | 固定 80 题 epoch-1 加固；续跑 epoch 与慢更新门控；接受/拒绝技能对比；跨任务全局技能验证流水线 |
| 08-19 ~ 08-20 | `43eeca3`, `44a1f18`, `fa2a49d`, `037c0f7`, `f394a67`/`42b6d0d`, `a997184`/`d2958ef` 等 | 失败与文献审计；四模型固定测试集设置；评估器对齐；验证器与固定测试审计；六个 arm 结果 |
| 08-21 | `92a1e8a`（trace2skill 分支）, `0c2341c`, `d4fbcf9`, `a2e45f9` | 官方 Trace2Skill 基线评测；跨提供方评测契约；SkillOpt 失败驱动方向 |
| 08-22 | `543bf0f`, `6b22442`, `7b7d6e4`, `31153ee`, `4db10c2`, `17aade9`, `2c0ddbb`, `467d03e`, `8a8b587` | Vskill-0822 评测对齐分支：候选谱系、actor 隔离、四类结果拆分、429 退避、固定 Verus 版本、token 图 |
| 08-23 ~ 08-25 | `d3b9dcb`, `e62bea7`, `6a9e1d4`, `5c9f87c` ... `9de85ba`, 合并 PR #1 | 固定测试 20 题交接并快进到 main；Trace2Skill 生产者并入共享评估器 |
| 08-26 ~ 08-27 | `ca76368`, `eccceba`, `01d2f0b` | Qwen test-20 三臂热图 |

---

## 3. 逐个实验（07-02 ～ 07-25：InfoGain、ATLAS、hands-off 蒸馏）

### E00 仓库初始化与离线规则回放基线（07-02 ～ 07-04）

- **动机**：6 月下旬的 trace 分析（`analysis_verusage_trace_ideas_20260624/`）发现很多失败不是题难，而是 agent 反复做同一个"错误–动作"循环，想看能否用规则减少无效循环。
- **做法**：数据是本地 VeruSAGE 批量结果，2,996 条 trace（verified 1,691，nonverified 1,305，有效总 token 1,524,386,760）；项目分布 AC 240 / AL 356 / IR 424 / MA 292 / NO 112 / NR 704 / OS 564 / ST 228 / VE 76。挖出 800 条候选规则，分 generic（通用）/ project（按项目）/ motif（按 Verus 证明基元）三档，各取 top-20 做"并集覆盖"。这是离线回放，不调用任何模型。
- **结果**：

| 策略 | 规则数 | 覆盖的失败 trace | 估计可省的失败 token | 误停率（会误杀最终成功的 trace） |
|---|---:|---:|---:|---:|
| generic | 72 | 1,038 | 800,760,044 | 0.1130 |
| project | 196 | 539 | 548,995,746 | 0.0390 |
| motif | 532 | 227 | 309,382,084 | 0.0053 |

- 6 月底的重复错误动作门控（同一"错误–动作"出现第 k 次就停）：阈值 8 时覆盖 969/1305 条非成功 trace，省 31.74% 非成功 token，误杀成功 trace 51/1691（约 3.02%）；阈值 2 时省 90.63% 但误杀 761/1691（来源：`analysis_verusage_trace_ideas_20260624/auto_research_20260628/experiment_report.md`，6 月底，早于本章起点，仅作背景）。
- **结论**：motif 规则最安全但覆盖窄，支持"需要 Verus 专用策略"；方向被改写为"不阻断强模型思考的、由验证器引导的软性提示"（non-blocking steering）。
- **局限**：只是离线回放，不是真实修复成功率；规则和评估用同一批任务挖掘，有过拟合风险（`CURRENT.md` "Important Caveat" 要求以后做按任务/项目切分）。
- **来源**：`results/offline-replay-baseline/report.md`、`policy_ablation.csv`；`docs/eval_summary.md`；提交 `7ebc542`；`research_memory/CURRENT.md` 小节 "Current Scaffold"。

### E01 InfoGain 探针：初版（07-04 ～ 07-05）

- **动机**：07-04 组会提出把"加了理由/技能后，参考证明的对数概率增量"当奖励：IG(artifact; 轨迹状态) = score(参考证明 | 轨迹, artifact) − score(参考证明 | 轨迹)。
- **做法**：3 条 verified 的 Claude hands-on trace，切成 7 个前缀状态；4 类目标（主动作、粗动作、完整证明、补丁片段）；3 类 artifact（通用技能、轨迹理由、无关文本对照）；共 84 个评分 case；评分模型 QwQ-32B（vLLM，prompt logprob）。目标统计：主动作 7 个，非空率 1.0，平均 17.43 字符；完整证明平均 83,546.57 字符。
- **结果**（动作目标，7 个状态，"explicit"提示形式）：

| artifact | 平均 ig_sum（bits） | 中位数 | 为正的状态数 |
|---|---:|---:|---:|
| 轨迹理由 | 1.0817 | 1.2137 | 6/7 |
| 通用技能 | 0.8894 | 1.0519 | 6/7 |
| 无关文本对照 | 0.6295 | 0.7734 | 5/7 |

  "raw"提示（直接接目标标签）下三者全为负（-6.74 / -7.54 / -7.13），说明 raw 续写测的是"像不像日志"，不是动作选择。
- **结论**：测量管线可用；但无关文本也经常为正，所以目前的 artifact 模板不是干净的选择信号。
- **局限**：3 条 trace、7 个状态；只有 1 个 QwQ 烟测 case 对完整提示做过验证。
- **来源**：`refine-logs/EXPERIMENT_RESULTS_20260704_121500.md`；`research_memory/projects/verus_self_evolving/meetings/20260704-103108-*/ENTRY.md`；提交 `d554ed9`、`d788d26`。

### E02 校正后的动作 InfoGain（07-11）

- **动机**：E01 的无关文本也为正，需要固定动作本体并加匹配对照。
- **做法**：同样 3 条 trace / 7 个状态；固定 22 类动作本体；对照包括打乱理由、错误诊断理由、字数匹配中性文本、无关文本、空容器；指标为在归一化候选分布上的 PMI（点互信息）。
- **结果**：

| artifact | 平均 PMI（bits） | 为正的状态数 |
|---|---:|---:|
| 轨迹理由 | 0.5558 | 5/7 |
| 打乱理由 | 0.5109 | 6/7 |
| 无关文本 | 0.6306 | 6/7 |
| 通用技能 | -0.2456 | 1/7 |
| 错误诊断理由 | -0.1716 | 4/7 |
| 字数匹配中性文本 | -0.1939 | 3/7 |
| 空容器 | -0.3570 | 0/7 |

  成对比较（轨迹理由减对照）：对打乱 +0.0449（3/7 胜）；对无关文本 -0.0748（2/7 胜）；对通用技能 +0.8014（5/7）。
- **结论**：数学实现经独立重算无误，但"轨迹理由比对照更有用"的假设不成立，预设的 artifact 质量门槛失败，暂缓补丁/完整证明评分和扩规模。
- **局限**：只有 3 个 trace 簇，bootstrap 区间只是描述；7 个动作标签里有 1 个本地没被接受。
- **来源**：`refine-logs/EXPERIMENT_RESULTS_20260711_145502.md`、`EXPERIMENT_AUDIT_20260711_145502.md`；`research_memory/.../experiments/20260711-145632-*`；提交 `3bcbce7`。

### E03 ATLAS 失败分类复现（07-11）

- **动机**：想要一套"Verus 失败原因"的分类词表，用来给轨迹打标签。ATLAS 是一个自适应失败分类方法（commit `afbf010117ce`），把它搬到 VeruSAGE。
- **做法**：40 个互不相同的训练任务（另有 12 个保留的评估任务，归一化任务名无重叠），Codex `gpt-5.6-sol/high` 生成分类；36 次调用。
- **结果**：最终分类 28 个码（A 系统级 6 / B 角色级 11 / C Verus 领域 11）；36/36 调用成功；步骤 7 结构违规 0。C 类 11 个码覆盖量词实例化、分情况、引理适用性、循环不变式、有界整数语义、后置条件、无支撑断言、不变式保持、SMT 解释、活性/公平性、归纳。
- **结论**：词表归纳可行、"可信但有保留"（trusted_with_caveats）；不等于已验证的失败检测器。
- **局限**：没有人工金标；分类由大模型生成，之后（E09）用同一词表比较模型时有词汇对齐偏差。
- **来源**：`atlas-verusage-reproduction/`（适配器代码）；`research_memory/CURRENT.md` "ATLAS Taxonomy Pilot (2026-07-11)"；`research_memory/.../experiments/20260711-095153-*`；提交 `56193d0`。（`runs/pilot_v1/REPORT.md` 在仓库里没有，运行产物在 `$RUNS/atlas/pilot_v1`，未确认能否访问。）

### E04 对照零假设的动作 InfoGain 与"停止"决定（07-13）

- **动机**：E02 里对照不干净，做更严格的"token 精确匹配"对照。
- **做法**：3 条 verified trace，6 个局部被接受的动作状态；22 类固定本体（选项顺序按状态随机映射）；每个状态 1 个证据 artifact + 5 个 token 数精确一致的对照（同错误类型的别的轨迹、任意别的轨迹、块打乱、错误诊断、无关档案文本）+ 1 个只测包装效应的空容器；共 42 个 case、1,848 行 token 分数；QwQ-32B。
- **结果**：

| artifact | 平均决策 PMI（bits） | 为正的状态数 |
|---|---:|---:|
| 证据 artifact | -0.1922 | 3/6 |
| 同错误别轨迹 | -0.4236 | 2/6 |
| 任意别轨迹 | -0.5454 | 3/6 |
| 块打乱 | +0.4855 | 3/6 |
| 错误诊断 | +0.1824 | 3/6 |
| 无关档案 | +0.3794 | 3/6 |
| 空容器 | +0.1192 | 4/6 |

| 指标 | 实际 | 预设要求 |
|---|---:|---:|
| 平均特异增益 | -0.2079 bits | > 0 |
| 特异增益为正的状态 | 2/6 | ≥ 4/6 |
| 对同错误对照获胜 | 3/6 | ≥ 4/6 |
| 对打乱获胜 | 2/6 | ≥ 4/6 |
| 对无关获胜 | 2/6 | ≥ 4/6 |

  测量有效性问题：A–V 候选字母的原始下一 token 总概率质量只有 5.00e-12 ～ 3.96e-10（中位 8.36e-11），所以"22 选 1 的归一化 PMI"只是强制选择代理，不是 QwQ 的自然动作分布；六个证据 case 的原始 target-token IG 全为负，均值 -2.2796 bits。
- **结论**：所有 GO 条件失败，按预设停止补丁/完整证明评分和扩规模（STOP）。独立 Codex 审计：`PASS_WITH_LIMITATIONS`。
- **局限**：这个 STOP 只针对 QwQ + 固定候选的设置；之后 E05 换了模型和评分方式。
- **来源**：`refine-logs/EXPERIMENT_RESULTS_20260713_141542.md`、`EXPERIMENT_AUDIT_20260713_140634.md`；`research_memory/.../experiments/20260713-141547-*`。

### E05 Qwen3.6 三目标 InfoGain（07-14）

- **动机**：E04 之后，改用 Qwen3.6-27B 精确分块 teacher forcing，直接评分"观察到的目标"，并把动作、补丁片段、完整证明三种目标并排比。
- **做法**：3 条 trace / 6 个状态 / 3 个目标 / 7 个 artifact 条件，共 126 个 case；序列最长 78,392 token（上限 131,072，无截断）；写出 1,499,498 行 token 概率；耗时约 51 分 33 秒；特异 IG = 证据 raw IG 减去五类 token 匹配对照的平均 raw IG。
- **结果**：

| 目标 | 平均特异 IG（总 bits） | 中位数 | bits/目标 token | 为正的状态 |
|---|---:|---:|---:|---:|
| 动作 | 0.9612 | 1.4028 | 0.309137 | 4/6 |
| 补丁片段 | 12.7686 | 5.7258 | 0.017837 | 4/6 |
| 完整证明 | 22.3031 | 16.6490 | 0.001580 | 6/6 |

  对单个对照：动作对无关 -0.5398（2/6 胜）、对打乱 -0.6236（3/6）；补丁对无关 +15.8062（5/6）、对打乱 -3.0562（4/6）；完整证明对无关 +50.6492（6/6）、对打乱 +16.0122（6/6）。
- **结论**：完整证明级信号最强，但每 token 的效应很小；动作级对无关/打乱文本仍不稳。独立 GPT-5.5 xhigh 审计结论为 `WARN`。
- **局限**：只有 3 条 trace、6 个状态；"self-supervised proxy"（拿示范者的似然当代理），没有测 solved rate、token 消耗或留出泛化；动作目标是观察到的字符串，没有做 22 类归一化。
- **来源**：`refine-logs/EXPERIMENT_RESULTS_20260714_162614.md`、`EXPERIMENT_AUDIT_20260714_163500.md`；`research_memory/CURRENT.md` "Qwen3.6 Three-Target IG Pilot (2026-07-14)"；提交 `23d109c`、`b2071fb`。

### E06 hands-off 蒸馏路线：语料盘点、泄漏审计、统一外壳（M0，07-17 ～ 07-20）

- **动机**：07-17 的组内讨论把近期目标收窄：从前沿模型成功的 hands-off 轨迹蒸馏知识，注入留出的修复任务。"胜过 hands-off"的第一定义是：解出率相当但 token 显著更少，或让小模型接近前沿模型的无知识基线。长线实验路线图 R036–R061 于 07-19 冻结；昂贵实验有门控（开发集 GO 条件：H2 比 H0 多丢不超过 1 个安全解、每个解的 uncached token 至少降 15%、H2 优于 H1、非法编辑不增加）。
- **做法与结果**：
  - R036 语料盘点：9,383 条轨迹，3,347 训练 / 3,015 开发 / 3,021 封存测试；封存集内容读取 0 次；历史训练日志中可解析用量的只有 283/3,347。
  - R037 泄漏审计：发现 IronKV 训练轨迹与封存 NR 评测近重复，不动点隔离后移除 6 条训练轨迹，有效训练行 3,341，精确名/精确代码/7-token 子串 Jaccard ≥ 0.90 的重叠均为 0。
  - R038 统一 Copilot 外壳：H0/H1/H2 只有"知识载荷"不同；记录来源/提示/载荷哈希、用量、候选哈希、Verus 与 Lynette 结果；15 个回归测试通过（加入 R040 后 17 个）。
  - R039 活体机械烟测：QwQ 经直连/适配器路线没有产生可执行的工具调用（判为模型与外壳不兼容）；换 Qwen3.6-27B：H0/H1/H2 输入 token 1.2M/1.1M/1.3M，输出 11.1k/10.1k/11.8k，耗时 516/478/560 秒，Verus 三次都失败、Lynette 三次通过，且都耗尽了 32,768 token 上下文。M0 判定 `GO`，但含义只是"测量与失败路径记录可用"，0/3 不能当知识效果。
  - R040 训练轨迹选择：从有效训练池确定性选出 30 条 verified 轨迹，任务和来源都不重复，Anvil/IronKV 各 15，五种前沿模型（Opus 4.5、Sonnet 4、Sonnet 4.5、GPT-5、o4）各 6；30/30 审计通过；canonical JSONL SHA-256 `fa192540148c6ad5a82fe239ca977aaa8c0998c2483717ca8e46f23caa32281b`。attempt 1、2 作为失败审计保留（序列化笔误；把 `verified.path=null` 误当成功）。
- **结论**：数据边界、泄漏控制、用量记录、验证与失败路径记录已机械可用。
- **局限**：这些都是准备工作，没有任何"知识降低推理成本"的结论。
- **来源**：`research_memory/CURRENT.md` "Hands-Off Distillation Priority"、"Hands-Off M0 Integrity Execution"；`research_memory/projects/verus_self_evolving/notes/20260720-164659-*/ENTRY.md`（7 月 20 日总览）；`refine-logs/EXPERIMENT_PLAN.md`；提交 `c05b553`、`4ad9339`、`b085d64`、`1446435`。

### E07 Qwen 能力校准门（R040A–R040D，07-21 ～ 07-22）

- **动机**：一个任务的烟测不足以选 Qwen 的诊断任务，要先搞清楚模型能力、任务难度、上下文/外壳失败的区别。
- **做法**：冻结 30 个独立训练域校准任务（15 Anvil / 15 IronKV，与 R040 的 30 条蒸馏轨迹精确/近似不重叠；小/中/大各 10）；对每题跑一次 Qwen3.6-27B H0（TP=4，32,768 上下文，冻结外壳）；对预先声明的边界候选再重复两次。
- **结果（R040B）**：30 题 strict security-valid 解出 7/30（23.3%）：7 pass、11 stalled、10 timeout/基础设施失败、2 unsafe；用量记录 21/30。R040B 同时证伪了原计划的三档选择器：30 个源程序都恰好有 1 个 Verus 错误，而 `near_miss` 要求候选错误数严格更少又没通过，所以 0 个 `near_miss` 是结构性必然（0 个错误就是通过）。改为 `closest_failure`（编译通过、局部残留证明失败）。
  R040C：没有任何候选是稳定 stalled，没有强行凑数；冻结三例：一个 3/3 稳定通过、一个 3/3 稳定 closest_failure、一个不稳定（stalled/pass/pass）。
  另一个发现：rank-1 的 Copilot 日志显示它在 `/tmp` 下写了 12 个临时 Verus API 探针，违反了"只在工作区内"的提示，已按精确列举清理。
- **结论**：Qwen 有基本修复能力但不稳；三例只用于机制诊断，不能给出解出率。
- **局限**：选样是为机制诊断挑的，不是总体抽样。
- **来源**：`research_memory/CURRENT.md` "Qwen Capability Calibration Gate (2026-07-21)"；`research_memory/.../experiments/20260721-172129-*`；`refine-logs/EXPERIMENT_CODE_REVIEW_20260721_175704.md`；`$RUNS/r040b_qwen_screen_20260721_live_attempt2/`；提交 `b502140`。

### E08 R041 提示蒸馏与 R041A 三例对照（07-22）

- **动机**：检验"从 30 条训练轨迹蒸馏出的全局提示"是否能帮 Qwen。
- **做法**：由 Qwen 把 30 条独立 R040 轨迹的紧凑补丁/日志摘录蒸馏成一份全局提示 H2（再经安全审阅，禁止任何绕过，用真实 Verus+Lynette 验证）；H1 是不含轨迹的通用控制，长度匹配（H1 = 633、H2 = 632 个 Qwen token，差 0.16%）；蒸馏用量 28,206 输入 / 634 输出 token，AI 审阅/编辑 5 分钟、人工编辑 0。独立审查最初给出 NO-GO（原始数据封装、传递溯源、编辑成本标注、缺负面测试四处），全部修复后 GO，仓库测试 76 个通过。然后在冻结的三个任务（稳定通过 / 稳定 closest_failure / 不稳定）上，每个任务每个条件各 3 次 Qwen3.6-27B：H0（无知识）、H1、H2，共 27 条记录（复用 9 条 H0）。
- **结果**：

| 任务 | H0 | H1 | H2 |
|---|---:|---:|---:|
| 稳定通过（`seq_filter_contains_implies_seq_contains`） | 3/3 | 3/3 | 2/3 |
| 稳定 closest_failure（`marshal_v__impl2__lemma_serialize_injective`） | 0/3 | 0/3 | 0/3 |
| 不稳定（`marshal_v__impl5__lemma_same_views_serialize_the_same`） | 2/3 | 2/3 | 2/3 |
| 合计 | 5/9 | 5/9 | 4/9 |

  Lynette 安全：H0、H1 都是 9/9，H2 只有 6/9。整会话 token 总量 H0 3.503M、H1 3.502M、H2 4.449M（H2 多约 27%，按 4.449/3.503 计算）。
- **结论**：当前全局 H2 是负面的定性候选：没有提升通过数，没有降低成本，还引入 3 次安全退步；不扩大，也不启动参数化蒸馏。
- **局限**：三例是为机制诊断挑的；后续审计（E11）发现 Qwen 这个 agent 循环里调用配置的绝对路径 Verus 被权限拒绝，验证器反馈可用性是一阶混杂因素。
- **来源**：`research_memory/CURRENT.md` "R041A And ATLAS Paired Completion (2026-07-22)"；`refine-logs/WEEKLY_MEETING_BRIEF_20260723.md`；`refine-logs/r041_prompts/`；`refine-logs/EXPERIMENT_CODE_REVIEW_20260722_132102.md`；`$RUNS/r041a_contrast_20260722_attempt1/`、`$RUNS/r041_frozen_prompts_20260722_attempt3/`；提交 `b502140`、`30d97be`。

### E09 ATLAS 配对失败诊断：Qwen 对前沿模型（07-22）

- **动机**：小模型能不能读懂失败轨迹并给出可用的诊断？
- **做法**：同一份冻结的 28 码分类、同一份 ATLAS 提示，对 8 条留出的 FAILED/TIMEOUT 轨迹（4 个 FAILED + 4 个 TIMEOUT，历史来源模型 claude、claude-s4、gpt5、o4mini 各 1 个 FAILED 和 1 个 TIMEOUT），分别让 Qwen3.6-27B 和 `gpt-5.6-sol/high` 各诊断一次；盲评：独立评审按证据扎实度、根因具体度、恢复可操作性各 0–2 分打分。
- **结果**：两边 8/8 响应合法，词表代码完全一致 7/8（Qwen 用 A.4 四次、B.7 四次；大模型 A.4 五次、B.7 三次）。盲评（每项满分 16，总分 48）：

| 项 | Qwen3.6-27B | gpt-5.6-sol/high |
|---|---:|---:|
| 证据扎实度 | 16 | 15 |
| 根因具体度 | 11 | 14 |
| 恢复可操作性 | 9 | 16 |
| 总分 | 36 | 45 |
| 逐对胜场 | 1 | 7 |

  FAILED 分层 23 对 20（大模型胜 3/4），TIMEOUT 分层 22 对 16（大模型胜 4/4）。
- **结论**：差距不在"读懂轨迹"或"选粗类别"，而在把轨迹转成具体因果诊断和下一步修复；Qwen 的超时建议常退化成"加预算/换策略"。
- **局限**：没有人工金标；词表由大模型生成；两边传输方式不同；只有一次重复；不能当作诊断准确率或纯规模效应。
- **来源**：`refine-logs/ATLAS_PAIRED_RESULTS.md`；`$RUNS/atlas_paired_eval_20260722_attempt1/`；提交 `30d97be`。

### E10 Codex 三例新鲜基线（07-22）

- **动机**：给 E08 的三个冻结任务一个"强模型从零探索"的参照。
- **做法**：本地 Codex `gpt-5.6-sol`/high，每个任务一次，从未验证的源文件开始，看不到旧轨迹、答案、H1/H2 理由或案例标签；完整保存 JSONL 事件和工具日志。
- **结果**：3/3 通过：稳定通过任务 27.2 秒，稳定 closest_failure 279.6 秒，不稳定任务 37.9 秒；三次独立 Verus 均为 `1 verified, 0 errors`，Lynette 通过，输入哈希不变。对应 Qwen H0 为 3/3、0/3、2/3。
- **结论**：强模型的新鲜探索能完成 Qwen 反复接近却没做出的局部证明。
- **局限**：每任务 1 次；外壳和传输不同，不是总体解出率，也不是纯模型规模效应（见 E11 的混杂）。
- **来源**：`refine-logs/CODEX_THREE_CASE_BASELINE_20260722_222807.md`；`$RUNS/codex_three_case_baseline_20260722_attempt1/`；提交 `a6ee26d`。

### E11 失败路径审计与技能蒸馏文献综述（07-22）

- **动机**：弄清楚 Qwen 在 closest_failure 任务上为什么 0/9，而 Codex 1/1。
- **做法**：逐条审阅该任务（校准 ID `099e5503300d7b344c40`）的 9 条 Qwen H0/H1/H2 agent 日志和 Codex 日志的编辑与错误序列；并把此前文献整理到 `skill-distillation-analysis/`（21 篇正式接受的核心论文 + 6 篇 arXiv/workshop 前沿论文）。
- **结果**：9 条 Qwen 日志全部含"调用配置的绝对路径 Verus 被拒（Permission denied）"的记录，尽管运行器侧的最终 Verus 检查仍可用；Codex 一开始就有可用的 Verus 反馈，利用编译提示定位到引理 `lemma_auto_spec_u64_to_from_le_bytes`，没有绕过地完成了偏移索引的外延性证明；Qwen 的 H2/1 曾把错误降到 1 个，但最终留下了非法的嵌套证明函数和不安全的 `external_body` 辅助函数。文献综述结论：高质量被接受的工作通常至少改变"学习单元、验证信号、更新机制"之一；只做轨迹摘要不是足够的主创新。
- **结论**：Codex 1/1 对 Qwen 0/9 不是干净的模型规模对比；H2 仍是负面候选（4/9 对 5/9、成本更高、3 次 Lynette 退步），不要扩展。下一步要先做"工作区内的 Verus 包装器 + 真实验证器输出的烟测"，再重跑同样三个条件。
- **局限**：只审了一个任务。
- **来源**：`skill-distillation-analysis/FAILURE_PATH_ANALYSIS.md`、`RESEARCH_SYNTHESIS.md`、`PAPER_MATRIX.md`；`research_memory/CURRENT.md` "Skill-Distillation Synthesis And Failure-Path Audit (2026-07-22)"；提交 `c98f3df`。后续那个"带验证器反馈的匹配重跑"在本章时间段内**没有找到结果记录**（未确认）。

### E12 hands-off 日志保真度审计（07-24 ～ 07-25）

- **动机**：后面要按"验证器调用为边界"切分轨迹，需要知道日志里到底保存了多少信息。
- **做法**：先对 R040 的 30 条训练轨迹做分段试点（24 条普通 CLI 日志 + 6 条结构化 o4 JSONL；27/30 有显式 Verus 调用；6 条 JSONL 里 55 个 Verus 边界对应 46 个单编辑、5 个多编辑、4 个零编辑区间）；然后对全部 9,383 条主日志做完整审计。
- **结果**：8,447（90.0%）有工具调用标记，但只有 859（9.2%）所有已开始的 shell 命令都能与未压缩的完成事件配对；成功的 Edit 事件 60,581/75,904（79.81%）保留了精确行级 diff，在显示了 diff 框的事件里 60,581/60,740（99.74%）与声明行数一致（所以"编辑普遍不完整"的说法不对）；损失是格式特有的：15,164 个成功 Edit 只有摘要、5,977 个 UI Create 全无正文、4,000 个 o4 `file_change` 全无补丁文本；9,031（96.3%）有原始/最终代码配对；735（7.8%）有严格结构化验证器轨迹，3,259（34.7%）有显式验证器载荷；0/9,383 暴露思考/推理 token 字段；用量可得 9,268（98.8%）。
- **结论**：后续分析必须分别标注"工具载荷、精确 diff、Create、验证器载荷、原始/最终配对、增量可回放性"，验证器锚定的阶段只有当验证器证据和被评估的代码状态都可恢复时才算精确。
- **来源**：`docs/hands_off_log_fidelity_audit.zh.md`；`scripts/hands_off_log_fidelity/`；`research_memory/CURRENT.md` "Hands-Off Log Fidelity And Phase Segmentation (2026-07-25)"；提交 `deefdab`。

---

## 4. 逐个实验（07-26 ～ 08-05：三目标技能演化与检索系统设计）

### E13 三目标技能演化试点（07-26 ～ 07-30）

- **动机**：不再用 trace 摘要，而是让 LLM"元代理"按三个互相隔离的目标，反复改写 SKILL.md：(a) token 成本；(b) 小模型能否因此多解题；(c) 完整证明的 InfoGain。目的是看"以指标为目标过拟合"的循环会得到什么。
- **共同做法**：4 个冻结任务：稳定通过（`seq_filter_contains_implies_seq_contains`）、稳定 closest_failure、不稳定，加上用户指定的第四个任务 IronKV `delegation_map_v__impl4__range_consistent_impl`（历史预期是失败，但当前 Codex 新鲜 H0 把它的标准源和无引理版本都解出来了，所以标成 `hard_solved`，不是失败）；Codex 模型 `gpt-5.6-sol`/high，600 秒上限；每一轮由一个元代理看上一轮证据，产出 3 个完整替换的新技能，然后 3 技能 × 4 任务 = 12 次运行；每个任务-条件只有 1 条轨迹。
- **基础设施**（`skill-evolution-pilot/`）：模型无关的测试 28 个通过；Codex 保真度烟测 01 失败（F3=false，因为 `todo_list` 事件被保守标为不完整）→ 02 通过 F3 → 03 额外请求详细推理摘要（只保留返回的推理摘要，不声称拿到了隐藏思维链：186 字符摘要对应 392 个推理输出 token）；OpenRouter Qwen3.6-27B 作为小模型；凭据只通过环境变量，响应里零匹配。
- **证据范围声明**：以下所有"相对 H0 的差"都是单轨迹试点对比，并且小于 H0 自身的波动，不构成稳定或留出证据。

**E13a token 线（R1–R6）**

H0（无技能）：四个任务的 uncached token 分别约为 25,555 / 71,816 / 32,784 / 79,245，ETtS 52,350.0，4/4 解出（第二次稳定通过任务 H0 为 29,765，两次均值 27,660，变异系数 10.8%）。每一轮取"最佳可接受技能"：

| 轮 | 最佳可接受技能 | 解出 | ETtS | 相对 H0 |
|---|---|---:|---:|---:|
| H0 | 无 | 4/4 | 52,350.0 | — |
| R1 | `bounded-exploration-gate` | 4/4 | 51,497.0 | -853.0（-1.63%） |
| R2 | `branch-witness-cutset` | 4/4 | 58,832.25 | +6,482.25（约 +12.38%，派生） |
| R3 | `local-contract-closure` | 4/4 | 53,403.75 | +1,053.75（约 +2.01%，派生） |
| R4 | `zero-ceremony-direct` | 4/4 | 59,032.0 | +6,682.0（+12.76%） |
| R5 | `backward-contract-frontier` | 4/4 | 52,013.5 | -336.5（-0.64%） |
| R6 | `micro-direct-kernel` | 4/4 | 51,881.0 | -469.0（-0.90%） |

R1 的三个技能：`bounded-exploration-gate` 51,497（-1.63%）、`delta-certificate` 53,794.25（+2.76%）、`obligation-graph` 52,418.5（+0.13%）；`obligation-graph` 把"不稳定"任务从 32,784 降到 19,991，却把 `hard_solved` 任务从 79,245 升到 88,367。R6 的 token 构成：uncached 输入 182,930 → 180,663，输出 26,470 → 26,861，合计 209,400 → 207,524；分任务 `micro-direct-kernel` 对 H0：稳定通过 +5,585、closest_failure -4,957、不稳定 +229、hard_solved -2,733。R6 的激进候选 `branch-certificate-cutoff` 四个任务的最终代码都验证安全，但 closest 任务在超时边界没有终止用量事件，被严格矩阵排除。R4、R6 的首次元代理调用遇到提供方卡住（保留失败目录，同样输入重试成功）；R6 有两个批处理协调器短暂重叠，输出目录独占防止了任务重复执行，总表从 12 个独立账本重建。R1–R6 一共 18 个技能；没有任何一个在四种任务角色上都优于 H0。

**E13b 小模型线（OpenRouter Qwen3.6-27B，温度 0.2，最多 10 次请求）**

H0 解出 2/4（29 次请求，312,656 provider 报告 token，$0.1243）。R1 三个技能都解出同样的 2/4，同样失败 closest_failure 和 NRKernel 任务：

| 条件 | 解出 | 请求数 | token | 相对 H0 | 费用 |
|---|---:|---:|---:|---:|---:|
| H0 | 2/4 | 29 | 312,656 | — | $0.1243 |
| ladder（`verus-ten-request-ladder`） | 2/4 | 32 | 354,570 | +13.41% | $0.1480 |
| minimal（`verus-lemma-first-minimal`） | 2/4 | 30 | 327,572 | +4.77% | $0.1170 |
| structural（`verus-obligation-state-machine`） | 2/4 | 29 | 355,616 | +13.74% | $0.1780 |

minimal 的美元更低是 token 类型计价所致，不代表更好。R2、R3 各轮"最佳完整条件"的总 provider token：R2 321,998、R3 322,195，仍都是 2/4；R2 有 1 个条件、R3 有 2 个条件在 hard 任务上出现运行器错误（F3 不合格），被剔出聚合。NRKernel 任务（`impl_u__wrapped_token__impl1__lemma_interps_match_aux1`）在 Codex 下用满 600 秒仍未解出，冻结为 `current_codex_failure`。

**E13c InfoGain 线（Qwen 评分器，完整证明目标）**

评分器门控在四个完整参考证明上通过（不截断、重复评分逐位一致）。R1、R2 各有 12/12 个精确的 pre/post 评分；R3 的 12 条轨迹生成完成（12/12 F3，11/12 解出），评分在 10/12 对处停止（hard 任务缺 `last_message.txt`），因此没有 R3 汇总，部分结果不参与正式比较。后置（post-summary）平均：R1 三个技能 238.59 / 402.57 / 435.24 bits，R2 165.27 / 297.56 / 281.13 bits；归一化最佳为 R1 `minimal_sufficient_rationale` 0.2198 bits/目标 token，R2 最佳 `contract_unification_certificate` 0.2031，三技能均值从 0.2149（R1）降到 0.1805（R2）。前置（pre-summary）里只有 R1 `dependency_bridge_map` 的四任务平均为正（+0.0705 bits/token），其余五个为负；这个 +0.0705 是未加权的四任务宏平均，由两个 marshal 任务（+0.1031、+0.2901）推高，direct 任务 +0.0154，长的 hard 任务 -0.1265；把 9,354 个参考证明 token 汇总后是 -0.0587，去掉 +0.2901 的任务后宏平均约为 -0.0027。解释假设是"结构启动效应"（它的表示桥/依赖顺序/分支组装策略更贴合两个 marshal 任务的证明形状），没有因果证据；需要等长度的节消融/空文本评分才能确认。

**E13d 单题过拟合（IronKV `delegation_map_v__impl4__range_consistent_impl`，故意同题）**

沿用 R6 的 Codex 合同，18 条求解轨迹（3 条新鲜 H0、3 条 R6 种子、3 轮 × 3 个演化技能、3 条最终确认）。H0 三次 uncached token 为 82,779 / 83,472 / 95,687（均值 87,312.7，中位 83,472，极差 12,908）。R6 种子技能没有改善 H0：最好的 `micro-direct-kernel` 为 100,365（+14.95%）；`typed-two-stage-oracle` 超时无终止用量，无效。各轮单次筛选最佳：R1 `single-pass-dual-certificate` 70,308（-19.48%）、R2 `witness-completeness-microcheck` 75,498（-13.53%）、R3 `local-proof-surface-cap` 61,232（-29.87%）。选 R3 做三次新鲜确认：68,303 / 90,569 / 88,301，ETtS 82,391，比新鲜 H0 少 4,921.7（-5.64%），小于 H0 自身 12,908 的极差，预设结论为 `inconclusive_within_h0_range`（落在 H0 波动内）。3 次确认都通过 Verus、Lynette、F3、输入不可变、终止用量检查。有 1 次求解超时/缺用量和 2 次元代理超时（没有 schema 输出）作为无效证据保留。
- 同一轮对照里还有一个反例：`three-fact-witness-note` 在同题 R3 筛选里 +37.02%（119,638 对 61,232 token，约 6 次 Verus、4 个辅助函数、302 行新增；对比 `local-proof-surface-cap` 的 2 次 Verus、0 个辅助函数、139 行新增）。

**E13e 结论与案例研究**

- 整合分析（`skill-evolution-pilot/results/three_metric_skill_case_study.zh.md`）：每轮元代理只看嘈杂的整篇技能结果，输出 3 份完整替换的 SKILL.md，没有条款级身份、父子编辑谱系、局部信用分配或运行时检索，所以是"迭代的整篇 prompt 搜索"，不是累积记忆：有用的规则会被遗忘，有害的规则会搭便车，筛选赢家会在新鲜确认中退步（-29.87% → -5.64%）。
- 一次独立的 result-to-claim 评审同意：这个循环产生有用的局部机制假设，但没有建立稳定、累积或可泛化的自我进化。
- 同轮 `gpt-5.5/high` 的日志诊断：解出稳定通过任务用 196.07 秒，Verus、Lynette、F3 都通过，保留 100 个原始事件、151 个规范化事件、24 对工具调用/结果、16 个文件修改、15 个推理摘要、32 个候选快照；隐藏思维链没有暴露。
- 提出的下一条路：用小的、带版本的"证明记忆卡片"（触发状态、动作、负面适用域、证据、配对 token 差、置信度、弃用状态）+ 确定性检索（每次 0–3 张）取代整篇技能；每步一个显式操作（ADD/STRENGTHEN/NARROW_SCOPE/SPLIT/MERGE/DEPRECATE）。在做完"H0 对整篇对检索卡片对检索 oracle"的配对比较之前，不要再启动三份完整重写的新一轮。
- 下一步建议：对 H0、R1 最佳、R5 最佳、R6 最佳做配对重复；如果任务特异效应能重复，再做无泄漏路由。
- 局限：单次轨迹；四个任务既用来演化又用来比较（没有留出）；InfoGain 只是次要代理指标；R3 InfoGain 没有汇总。
- **来源**：`skill-evolution-pilot/{README,EXPERIMENT_PLAN,TRACKER,RUNLOG,DEBUG_GATES}.md`、`results/token_cost_r4_r6_summary.md`、`results/three_metric_skill_case_study.zh.md`；`figures/{token_evolution,small_model,infogain,single_problem_token_cost_overfit}*`（含 caption 与 selection json）；`research_memory/CURRENT.md` 小节 "Three-Objective Skill Evolution Execution Update (2026-07-26)"、"Token-Cost Design Evolution R4-R6 (2026-07-27)"、"Token Evolution Visualization (2026-07-29)"、"Full-Proof InfoGain Status Correction (2026-07-29)"、"Small-Model And InfoGain Visualization (2026-07-30)"、"Single-Problem Token-Cost Overfit Experiment (2026-07-30)"、"Self-Evolving Failure Mechanism Case Study (2026-08-04)"、"Standout Skill-Memory Case Study Shortlist (2026-08-05)"、"Three-Metric Skill Case Study (2026-08-05)"。
- **分支/提交**：`feature/skillopt-verusage-20260812` 与 `Vskill-0822` 上的 `2c85643`、`a98d18c`、`1071cac`、`a28b3aa`、`4317b94`、`e3e2505`、`50a6229`、`8d7a14b`、`01dac13`；整理版在 main/`Vskill-0822-curated` 里作 `8d7a14b`、`01dac13` 等。

### E14 检索式技能系统设计（08-04 ～ 08-05）

- **动机**：E13 说明整篇技能不累积；设计一个"按证明状态检索小卡片"的系统。
- **做法**：纯设计 + 评审，没有实验运行。结论是：静态 Verus 混合检索器只是底座和强基线，不够当新颖性（RAG-Verus、KVerus、LeanDojo/ReProver、Rango 已覆盖大部分）。最小可实现的机制：`replay-validated selective lemma-transition retrieval`（回放验证的选择性引理转移检索）：在同一个仓库/版本/错误族内，一个精确的单编辑 `invoke_lemma` 动作，只有在同状态回放能复现 Verus 改进、类型/作用域/模式和 Lynette 检查通过、并且任务不相交验证集没有显示有害时，才允许被检索；否则路由器弃权。第一轮 10–20 个操作/状态的试点是"杀死门"。卡片契约（08-05）：`B_train` 库只含精确单编辑 `invoke_lemma` 转移卡；三类过滤（VALID/INVALID/UNKNOWN）；失败路由区分 `HARNESS_INVALID`、`VERIFIER_RESOURCE_SYMPTOM`、`SEMANTIC_PROOF_FAILURE`。
- **结果**：独立评审打分 6.38 → 7.69 → 9.06/10，状态 `READY`、无阻塞项。
- **结论与局限**：只代表"实现就绪"，不代表 solve rate 或 token 效率的提升；R042（前沿模型留出基线）仍未完成。
- **来源**：`refine-logs/FINAL_PROPOSAL.md`、`refine-logs/retrieval-trigger-design/{FINAL_PROPOSAL,REVIEW_SUMMARY,round-*}.md`、`REVIEW_SUMMARY_20260804_174224.md`；`research_memory/CURRENT.md` "Verus Retrieval Skill-System Design (2026-08-04)"、"Retrieval index, trigger, and card contract (2026-08-05)"；提交 `23e4937`、`f1a91f4`、`f722ac9`、`6039034`。

### E15 Codex GPT-5.5 抽样 100 题成本审计（08-06）

- **动机**：给后续 SkillOpt 成本预估一个来自真实 H0 运行的先验。
- **做法**：GPT-5.5/high 在 100 个抽样任务上的 H0 重跑（严格的 Verus + Lynette 联合标准）。
- **结果**：解出 77/100；13 次超时，且这 13 次都没有终止用量。有用量的 87 条：原始输入 66,264,870 token（其中缓存 61,448,832），输出 665,288（推理输出 259,838，是输出的子集）；按当前标准 GPT-5.5 API 价格折算，已观察的 87 条下界 $74.76；整 100 题按均值/时长匹配投影约 76.2–89.4M 输入、0.765–0.892M 输出，$85.93–$98.07（长上下文加价前）。成功任务平均 60,840 primary uncached token / $0.792，失败平均 77,955 / $1.322（有终止用量的运行里）；按时长匹配估计成功约 61,377 / $0.805，失败约 90,590 / $1.567。
- **局限**：折算价不是 Codex 订阅账单；超时的用量不可恢复；600 秒上限只作用于 Codex 子进程，之后的独立验证最多各 120 秒，总时间可超 10 分钟。
- **来源**：`research_memory/CURRENT.md` "Codex Sampled-100 Cost Audit (2026-08-06)"；`research_memory/.../notes/20260806-030457-*/ENTRY.md`。

---

## 5. 逐个实验（08-06 ～ 08-31：SkillOpt、固定划分、四模型评测、Trace2Skill）

### E16 SkillOpt on VeruSAGE：可行性设计与 Flash 第一轮（08-06 ～ 08-12）

- **动机**：SkillOpt（arXiv:2605.23904）让目标模型保持冻结，只演化一份外置 Markdown 技能，用验证集门控接受；看它在 VeruSAGE 上能不能带来可复现的提升。
- **设计（08-06）**：从 Anvil/IronKV 无泄漏训练池冻结 100 个新任务，40 训练 / 20 选择 / 40 留出测试，划分 SHA `53059264e5d0458e1fc50a3c1786cbeac6c671aedf56dd71fb32843b24d2c553`（每个划分 Anvil/IronKV 互不重叠）。预先预算：两个 epoch 需要 280–340 次目标任务 rollout；GPT-5.5 目标 + 优化器约 $317–425（按历史缓存比例）或 $1,461–2,003（输入全按缓存未命中）；DeepSeek-V4-Pro 目标约 $20–29 或 $129–180；论文 Table 6 的整循环 token（213.8M / 21.4M / 20.8M / 188.2M / 23.2M / 59.3M，依次对应 SearchQA、SpreadsheetBench、OfficeQA、DocVQA、LiveMath、ALFWorld）不能直接当作每任务成本。
- **做法**：08-06 ～ 08-11 写适配层（独立实现的 Anvil/IronKV 切分器、DeepSeek 技能注入代理、独立 Verus/Lynette 评判）；用 DeepSeek-V4-Flash（思考模式）做目标和优化器；一个 epoch = 选择集基线 20 + 训练 40 + 候选选择门 20。
- **结果 1（初跑，无效）**：S0 选择集 0/20、训练 2/40、候选（6,882 字节）选择集 0/20，门控拒绝；目标 358 次请求，prompt 1,594,615（缓存命中 1,031,680）+ 完成 2,312,040 token，$0.729071，优化器 8 次调用 $0.023594，保守总计 $0.752665。**事后诊断判定无效**：357 次成功调用里 187 次正好在 8,192 个输出 token 处截断，其中 177 次最终 content 为空；至少一次截断影响了 69/80 个任务，55/80 的最后一次调用被截断；代理没有记录 `finish_reason`，忽略调用点请求的输出预算、强制 8,192，并对补丁生成也开了 high thinking；VeruSAGE 默认 20 步修复，试点只用 4 步 + 12 次请求上限；优化器可见的压缩对话只保留最终答案文本，108 个保留的助手槽位里 65 个为空。
- **结果 2（08-10 稳健重跑 v5，有效的负结果）**：修复为失败即关闭（长度受限响应 32K → 256K → 384K 升级，提供方超时同预算重试，任务级干净重入队，用尽后标 `V0_INVALID` 并终止阶段而不是计 0 分）；80/80 账本完整，0 次 `V0_INVALID`，0 次静默截断（34 次显式长度受限响应和 1 次空响应被拒绝并恢复）；S0 选择集 6/20，训练 8/40，候选（10,322 字节）4/20，被拒绝。目标 4,184 次请求，35,527,687 prompt（缓存命中 27,766,272）+ 14,402,537 完成 token，$5.197054；优化器 7 次调用 $0.035122，合计 $5.232176。
- **结果 3（08-11 失败诊断）**：成对转移 14 fail→fail、0 fail→pass、2 pass→fail、4 pass→pass；精确 McNemar p=0.5，20 个任务不能证明总体退步；候选选择集成本 1,461 请求、15.127M prompt、4.297M 完成、$1.707599，对 S0 的 837 请求、6.238M、2.770M、$0.970353（成本 +76%）。一个退步有直接的学习指导机制：优化器写入一条错误的通用 `fold_left` 恒等式，目标几乎照抄，让一个 3 请求就验证的基线变成 128 请求的 Verus 失败。候选还把对已有可信 `external_body` 辅助函数的调用错判为绕过，并与实际 Lynette 合同冲突、内部矛盾；比初始技能（838 字节）长 12.3 倍，只有两次大段追加，没有语义回放或矛盾门。
- **结果 4（08-11 Pro 优化器离线重分析，无新目标 rollout）**：同样的 40 条训练轨迹交给 `deepseek-v4-pro` 的 analysis + critic，v1 用 118,424 prompt + 3,487 完成 token（$0.054548），序列化和可信上下文语义都失败；加不可变基准合同和主机检查后 v2 用 120,165 + 6,642 token（$0.058050），生成 1,646 字节候选，但仍把存储的 `Verus=false, Lynette=true` 错归因于 Lynette，并由一条失败轨迹过度概括出递归展开规则，在目标门控之前被拒。确认 SkillOpt 主引擎没有运行时检索：每次 rollout 得到整份 `current_skill`；SkillOpt-Sleep 的 `recall_k` 只是夜间整合时的训练期 Jaccard 召回，默认 0。
- **结果 5（08-12 GPT-5.6 Sol 原生优化器重放）**：只复用 v5 的训练 rollout，用本地 Codex GPT-5.6 Sol 跑原版 SkillOpt 的反思、合并、排序（5 次分析、2 次合并、1 次 L=3 排序，246,313 prompt + 11,184 完成 token，本地额度，无计量美元费用）；最终 3,490 字节候选通过自动和人工合同审计，仍在同一个冻结 Flash 选择门失败：4/20 对 S0 的 6/20，14 fail→fail、0 fail→pass、2 pass→fail、4 pass→pass；门成本 1,627 请求、12,924,510 prompt（缓存命中 9,559,168）+ 5,446,664 完成 token，$2.022979。累计确认的 DeepSeek 花费约 $11.101432（保守含中断调用暴露 $19.106832，低于 $20 的批准阈值）。
- **结论**：更强的优化器修好了明显的语义和长度缺陷，但整篇全局技能的膨胀仍没有变有效；保留 S0 为验证最优；不要运行 epoch 2 或 40 题测试。
- **局限**：这些不是留出测试证据；没有做 S0 的 A/A 重复，目标随机性仍是混杂；"Flash 模型作为优化器太弱"和"Flash 作为目标能力不足"在这个设计里分不开（记录推测的是后者占主导，但直接证据是前者）。另一处数据安全注记：规划抽样 100 时一次字节计数命令碰到了所有 100 个列出的源文件路径，包括封存的 MA/NR，没有打印、导出、修改或送模型，但这一次规划回合不能声称封存字节读取为零；实际冻结的划分和运行只读了 Anvil/IronKV。
- **来源**：`research_memory/CURRENT.md` 小节 "SkillOpt on VeruSAGE Feasibility Proposal (2026-08-06)"、"DeepSeek-V4-Flash epoch-1 implementation and result"、"Robust DeepSeek epoch-1 rerun status (2026-08-10)"、"Post-run failure diagnosis (2026-08-11)"、"Pro optimizer reanalysis and retrieval audit (2026-08-11)"、"GPT-5.6 Sol native optimizer replay (2026-08-12)"、"Weekly closeout and Git publication audit (2026-08-12)"；`skillopt-verusage/refine-logs/EXPERIMENT_{PLAN,TRACKER}_20260806_*.md`、`EXPERIMENT_TRACKER_20260811_204930.md`；`refine-logs/WEEKLY_MEETING_BRIEF_20260812.md`；`research_memory/.../notes/20260811-*`、`experiments/20260812-000000-skillopt-gpt56sol-native-replay/`。分支/提交：`feature/skillopt-verusage-20260812`（`848d198`、`3bd00ec`、`1ab2516`、`80cf76f`、`6af1c1d`）。运行目录 `$RUNS/skillopt-verusage/deepseek-v4-flash-e1-20260806`、`$RUNS/skillopt-verusage/split-100-seed42-20260806`。

### E17 Codex 外壳对齐与 Pro actor 第一个 epoch（08-13）

- **动机**：用户纠正：SkillOpt 的目标 rollout 必须用与评测合同对齐的 Codex hands-off 外壳（新鲜临时会话、隔离工作区、精确的 SKILL.md、本地 Verus/Lynette、完整事件和用量捕获、独立最终验证），而不是 VeruSAGE 的 Copilot + DeepSeek 代理那一套。DeepSeek 的接口是 Chat Completions，Codex 自定义 provider 需要 Responses 兼容，所以写了协议桥（`2ba7b7d`、`4b59f9a`）。
- **做法**：同一份冻结的 40 训练 / 20 选择 / 40 测试（SHA `53059264…`）；actor `deepseek-v4-pro`，经 Codex CLI + DeepSeek 原生 Responses，max 推理；优化器本地 `gpt-5.6-sol`；每任务 1,200 秒，保留最佳工作区，仅无效保真度可干净重试 2 次；无费用上限；未跑测试集。
- **结果**：

| 阶段 | 解出 | 比例 |
|---|---:|---:|
| 初始技能（838 字节），选择集 S0 | 16/20 | 80.0% |
| 初始技能，训练 rollout | 35/40 | 87.5% |
| 候选技能（2,932 字节），同一选择集 | 17/20 | 85.0%，接受 |

  成对：1 fail→pass、0 pass→fail、16 pass→pass、3 fail→fail；SkillOpt 从 12 条合并编辑里选用 4 条。正式 epoch 账本：3,559 次请求，输入 197.107M（缓存命中 194.614M）、输出 2.986M，0 个提供方错误，$4.387887398；本地优化器 9 次调用 992,796 token，无计量费用。80 个最终结果里 77 个 V2、3 个 V1、0 个 V0；10 个最终任务到了 1,200 秒超时，由独立验证评判而不是丢弃。含 Pro 预检和一次停掉的错误推理启动，这次 Pro 启动总计 $4.735992175。
- **结论**：选择门接受，不是留出证据。
- **局限**：选择集 S0 16/20 与后来固定划分上的 13/20 不是同一批任务；且这个划分（40/20/40，Anvil/IronKV）后来被弃用。另有"先前那个失配的 Pro 批次（Copilot + DeepSeek 代理）"，仅作失配外壳下的诊断与成本对照，**没有找到它的结果记录**；Pro 8 任务校准和"20+20 配对检索门"（`29cf982`、`51a59e1`、`ebf70e5` 实现了共享预算的检索门）同样没有结果记录，未确认。
- **来源**：`skillopt-verusage/refine-logs/CODEX_PRO_0813_EPOCH1_RESULT_20260813.md`、`SKILLOPT_REPRODUCTION_SUMMARY_20260813.{tex,pdf}`、`EXECUTION_PROMPT_CODEX_FLASH_SKILLOPT_20260813.md`；`research_memory/CURRENT.md` "Next model and retrieval configuration decision (2026-08-13)"、"Codex target-harness alignment correction (2026-08-13)"、"DeepSeek V4 Pro native-Codex epoch 1 (2026-08-13)"；`research_memory/.../decisions/20260813-*`。运行目录 `$RUNS/skillopt-verusage/codex-pro-0813-max-sol-e1-20260813`。提交 `caf421e`、`46605e2`、`d8f47fe`（成本表）等。

### E18 固定的 Claude 分层 40/20/20 划分（08-14）

- **动机**：想要一个不依赖参考答案、能被所有方法共用的固定划分。
- **做法**：公共 VeruSAGE-Bench 的 AC / AL / IR 任务，排除之前 SkillOpt-100 划分里的 84 个任务和 28 个 R040 任务；每个划分正好 25% 是历史 Claude `FAILED/TIMEOUT`、75% 是历史 Claude `VERIFIED`；训练集 AC/AL/IR 为 12/14/14，选择集和测试集都是 6/7/7；每个项目/结果分层内，用源代码行数、历史运行时间、历史 token 的联合难度代理确定性地按 2:1:1 分配。
- **结果**：143 个排除后候选全部与对应 Claude 历史输入一致（只去掉线束注入的循环隔离属性），143 个在当前源 Verus 预检中按预期失败；最终 80 个任务 ID 和源哈希唯一，跨划分精确重叠 0；没有导出参考证明；封存的 MA/NR 目录没有读取。测试 20 题的 items SHA-256 `81194e9cc30b737898c9eb545ad9934490eff2118616194bd9c051600c2d0c42`；测试集 Anvil 7 / Action Controller 6 / IronKV 7，其中 5 题为历史 Claude 失败。
- **局限**：历史 Claude 结果只是难度标签，不代表其他 actor 的能力；任务级留出，不是项目级留出（AC/AL/IR 在每个划分里都有，AC 有近似重复上下文，不能支持项目迁移结论）。
- **来源**：`skillopt-verusage/refine-logs/FIXED_CLAUDE_STRATIFIED_SPLIT_20260814.md`；`fixed-claude-stratified-80-seed20260814/`（`README.md`、`split_manifest.json`、`split_tasks.csv`、`{train,val,test}/items.json`）；提交 `f99f50b`/`26f94d5`、`d33b1ec`/`1bbad83`（分支 `feature/skillopt-verusage-20260812`、`Vskill-0822` 与 main 都有）。

### E19 固定 80 题上的 DeepSeek V4 Pro SkillOpt，epoch 1–4（08-17 ～ 08-18）

- **动机**：在新固定划分上跑完整的 SkillOpt 多 epoch，看选择集门控能否一路接受更好的技能。
- **做法**：actor `deepseek-v4-pro`（Codex 原生 Responses，max 推理），优化器本地 GPT-5.6 Sol；40 训练 / 20 选择 / 20 测试（测试不跑）。第一次 1,200/2,400/3,600 秒的运行在 S0 阶段（18/20 个最终结果）暂停（两个未解任务进入第二次尝试），改为干净的替换运行：固定 600 秒 actor 预算；有效的 `V1_TRUNCATED` 耗尽预算只评判一次不重试，`V0_INVALID` 保留两次新鲜重试；价格按 08-16 之后的峰/谷价分档记账。epoch 2–4 以续跑方式在"恢复 epoch + 慢更新门控"的合同下执行：每个后续 epoch 需要 100 次 actor 任务（40 训练、20 主门、20 前一技能比较、20 当前技能比较、20 慢更新门）。
- **结果**（选择集 20 题）：

| 阶段 | 训练 rollout | 主候选在选择集 | 慢更新候选 | 保留的最佳 |
|---|---:|---:|---:|---|
| S0（初始 838 字节） | — | 13/20 | — | S0 |
| E1 | 23/40 | 14/20（接受，S1） | 无（优化器提示 1,899,944 > 1,048,576 字符，没有产出） | S1 |
| E2 | 27/40 | 12/20（拒绝） | 重试后的候选 12/20（拒绝） | S1（14/20） |
| E3 | 26/40 | 15/20（接受，S2） | 13/20（拒绝） | S2（15/20） |
| E4 | 25/40 | 14/20（拒绝；0 个增益、1 个退步） | 13/20（拒绝） | S2（15/20） |

  最终保留的 S2 SHA-256 `1549611562e38c6dcb75d0b18bdf081434c431c5d7d6659a3411f8cbc540d96e`（4,179 字节）。E3 修复性重并（"repair gate"）得到的 5,542 字节候选在选择门 14/20，也被拒（花费 $1.284483）。
  成本：actor 累计已知 $35.359983（含修复门 $36.644465）。分 epoch：E1 2,156 请求、98,624,902 prompt、2,354,039 完成 token、$8.035293（另有一次 CloudFront 502 的用量未知，1 个优化器分析调用因输入 1,103,911 字符超 1,048,576 的上限失败）；E2 2,303 请求、$8.126399；E3 $8.742646（累计 $26.437997 含 E2 慢更新重试门）；E4 2,544 请求、107,164,439 prompt、2,383,989 完成 token、$8.921985，11 次本地 GPT-5.6 Sol 优化器调用全部成功（9,823,189 prompt + 85,817 完成 token）。
  同一 20 题选择集上的"匹配集"比较（只含选择集上的 actor 任务）：S0 / E1 / E2 / E3 / E4 的 actor token 为 20.257M / 20.874M / 22.690M / 13.606M / 18.247M，成本 $1.723 / $1.844 / $1.819 / $1.207 / $1.458，解出 13 / 14 / 12 / 15 / 14。E1 对 S0 的选择集成本 +7.1%（$1.844379 对 $1.722547）、token +3.0%。
  慢更新比较：E2 前后技能同哈希，都是 12/20，12 个稳定成功 + 8 个持续失败；E3 前一技能 14/20、当前 12/20（12 稳定、2 退步、6 持续失败）；E4 两边同哈希、15/15、逐题完全一致，只是同技能的随机重复。
  一次阻塞和修复：E3 的一个分析批因输入过大失败（1,062,841 字符）→ 把每个分析小批里最长的 3 条轨迹改为只读 `conversation.json` 路径引用，输入降到 341,089；慢更新输入 1,899,944 → 921,083 字符，重试用 1,721,649 prompt + 7,532 完成 token，产出完整的、有轨迹依据的指导，但仍被拒（12/20 对 14/20）。一次 systemd 定时器在最小 PATH 下无法执行 Node 版的 Codex CLI，没有任何请求，无花费。
  与 `S2` 的谱系审计（E1 与 E3 两次语义更新）：E1 替换了两条宽泛规则并追加两节（合同优先/量词纪律、外延桥、基础设施感知诊断、有界迭代），选择门 13→14，唯一的 U→S 任务 `a23a4969155913255f76`；E3 插入"任务边界"和"精确量词与高阶形态"两节，无删除，14→15，唯一的 U→S 任务 `aded79905be896942897`；但新鲜的 E3 慢比较中旧 S1 14/20、新 S2 12/20，所以机制层面的对应不是稳定因果证据。
- **早停审计**：在 80 个匹配的选择集执行里，已解任务平均 178.9 秒、$0.0440，未解平均 583.8 秒、$0.1564；没有已解任务超时，23/25 个未解任务超时；actor 成本与墙钟时间相关系数 0.955。E2→E3 的门成本下降 $0.6124 里，三个 U→S 转移只解释 $0.2734（44.6%），稳定成功省 $0.1259，持续失败省 $0.2132。成本/表现的反向关系主要由"早停"机械耦合造成。
- **结论**：选择集上只接受了两次（13→14→15），其余拒绝；一个 epoch 一次抽样，没有重复种子；选择集上 13→15 是样本内被挑选的证据，不是稳定留出增益。
- **局限**：每个检查点只有一次随机实现；epoch 之间的任务数不同（E1=80、E2=100、E3/E4=120），聚合 token 柱不是每任务效率；三个尚未解决的问题：E2/E4 的慢比较在两技能同哈希时仍花费 40 次 actor rollout（已识别需要跳过），优化器输入太大需要先压缩，以及 IR 任务里有 harness 缺陷（见 E21）。
- **来源**：`research_memory/CURRENT.md` "DeepSeek V4 Pro fixed-80 epoch 1 launch (2026-08-17)" 小节（含 E1–E4 的全部更新）；`research_memory/.../experiments/20260817-140332-skillopt-deepseek-v4-pro-fixed-80-epoch-1/{ENTRY,PRELAUNCH_AUDIT}.md`；`skillopt-verusage/configs/verusage_codex_pro_sol_fixed80_*`、`scripts/{run,launch}_codex_pro_sol_fixed80_*.sh`；`$RUNS/skillopt-verusage/codex-pro-fixed80-e1-600s-20260817-1916/`（`figures/epoch_token_performance/`、`figures/fixed_selection_cost_performance/`、`skill_evolution_lineage_zh.md`）；提交 `3249732`、`9612008`、`01a8b55`、`a4dc9a3`（整理版 + feature 分支）。

### E20 固定 20 题选择集上：S2 的 DeepSeek V4 Pro 对 Codex actor（08-18）

- **动机**：同一份 S2、同一个选择集，换 actor 会怎样。
- **做法**：Codex CLI 原生外壳、max 推理、20 并发、600 秒；DeepSeek V4 Pro 对本地配额的 GPT-5.6 Sol。
- **结果**：Pro 15/20，Codex 17/20；成对：15 S→S、2 个 Pro U→Codex S、3 U→U、0 S→U；Pro 1 次正常失败 + 4 次有效超时，Codex 同一次正常失败 + 2 次有效超时；历史 Claude 失败覆盖 2/5 对 3/5。Pro 338 次请求、12.700M 总 token、$1.357109，账本完整；Codex 8.620M 输入 + 0.130M 输出（本地额度）。
- **局限**：用户拒绝了 Pro 的延长时间重跑，所以是时间截尾的选择集诊断，不是无上限或留出比较。
- **来源**：`research_memory/CURRENT.md`（同一小节末段）；`research_memory/.../experiments/20260818-153002-*`。

### E21 接受/拒绝技能对比与非超时失败审计（08-18 ～ 08-19）

- **动机**：解释为什么被接受的技能只增 1 题、被拒绝的候选为什么退步，以及固定 80 题运行里"正常结束的失败"为什么这么多。
- **做法/结果**：
  - 条款级对比（E1/E3 被接受，对 E2/E4 主候选、E2/E3/E4 慢候选、E3 修复候选）：被接受的 S2 含短的通用工作流规则和可复用的 Verus 基元，没有命名的 AC/AL/IR 证明配方；被拒绝的慢技能越来越多地编码窄的时序、控制器转移、基础设施配方。最强的检索信号是被拒的 E2 慢候选：它解出了 `aded79905be896942897`（后来 S2 也获得的同一个量词/高阶例子），但让三个原本成功的任务超时，选择集 12/20。所有观察到的被接受增益和被拒绝退步都跨过 600 秒的超时边界。结论：窄知识无条件注入整篇技能会造成负迁移；下一步设计应是"短全局核心 + 带触发条件、可弃权的卡片"。
  - 非超时失败审计（08-19）：4 个主选择门里 23/25 个硬未解执行超时，另 2 个是同一个 IR 题 `cac8c7541d651d3480ff`；4 个主训练 rollout 里 45/59 个硬未解执行超时，14 个正常结束，其中 13 个来自 8 个带过时 `verus_builtin_macros` crate 别名的 IR 任务。连同那个选择题，共 9 个训练/选择任务无法满足当前单文件 Verus + Lynette 的联合合同：保留别名 Lynette 通过但 Verus 在证明检查之前失败；修复别名 Verus 能跑，但 Lynette 正确拒绝可执行代码的改动。只有一个主训练正常失败是干净的早期语义停止。划分预检把这 9 个任务放进来，是因为把任何非零 Verus 返回都当成"预期未验证的源"；它们验证计数为 null。运行器还把完整终止轨迹标为 `V2_TRACE`，不管证明是否成功，并总是把 Verus 输出写进 `fail_reason`，即使 Lynette 才是失败的评判者。
- **结论与影响**：这 8 条无效训练轨迹污染了优化器证据，并让接受的 epoch-1 技能里出现基础设施类指导；持久无效的那个选择题不改变成对门控的差值。再做任何运行/留出测试之前：要求真实的 Verus 摘要、在宿主层解决或宣布 IR 别名失配无效、把语义/安全/基础设施/超时/提供方失败分类分开。
- **来源**：`research_memory/CURRENT.md` "SkillOpt Accepted-vs-Rejected Skill Case Study (2026-08-18)"、"SkillOpt Non-Timeout Failure Audit (2026-08-19)"；`research_memory/.../notes/20260818-161558-*`、`20260819-190726-*`；提交 `01a8b55`、`43eeca3`。

### E22 固定测试集 20 题：blank 对 S2，六个 arm（08-19 ～ 08-20）

- **动机**：在从未用于选择技能的 test-20 上，看接受的 S2 有没有留出增益。
- **做法**：四模型 × {blank, S2}；blank 是 1 字节的空 Markdown（SHA-256 `01ba4719…ca546b`）。合同：自主非交互 Codex CLI，262,144 上下文，max 推理，600 秒/任务，同样的任务提示和验证包装器；远端提供方 arm 用 20 个任务 worker，有效超时只评一次，只有提供方无效结果才重试最多两次；测试集结果没有用来编辑任何技能。本地 Verus 是 7 月版 `0.2025.07.12.0b6f3cb`。其中两个 IronKV 题（`f24cf9cc9db98c56f792`、`826687f9c56eb8e65d5d`）带有过时 `verus_builtin_macros` 别名，在 7 月 Verus 下不能通过，仍保留在 `/20` 的分母里。GLM 桥新加了仅针对 HTTP 429 的退避（`Retry-After`、指数退避+抖动）。
- **结果（worker-20 的六个 arm，后被标为"有吞吐混杂"）**：

| 模型 | blank | S2 | 差 | 成对 增益/退步 | 费用（blank / S2） |
|---|---:|---:|---:|---|---|
| GPT-5.6 Sol | 18/20 | 17/20 | -1 | 0 / 1 | 本地配额 |
| DeepSeek V4 Pro | 13/20 | 13/20 | 0 | 2 / 2 | $1.598398 / $1.393428 |
| GLM-5.3 | 5/20 | 7/20 | +2 | 4 / 2 | $1.535974 / $1.705639 |

  六个 arm 全部 20/20 提供方有效结果；两个过时别名 IronKV 题在六个 arm 里全部未解。S2 没有对所有 actor 改善：GPT 丢了一个历史 Claude 失败的 AC 题；DeepSeek 两增两退；GLM 4 个增益都是历史正常题，2 个退步里一个是历史 Claude 失败的 AL 题；历史 Claude 失败题解出数：GPT 3/5 → 2/5，DeepSeek 1/5 → 0/5，GLM 1/5 → 0/5，所以 GLM 的 +2 不是困难分层上的改善。已完成的正式 API 费用 $6.233439（DeepSeek $2.991826，GLM $3.241613），加 GLM 可用性/编辑烟测和两次被拒的退避前并发尝试 $1.216348，计量付费支出 $7.449787。
- **GLM 并发发现**：原先 20 并发时 GLM 出现 19 个提供方无效结果；加退避后两个正式 arm 都得到 20/20 有效结果，但两个 arm 累计 739 次内部 429 重试、9,534 秒的线程级累计退避，blank/S2 超时 16 / 12 个，所以 20 个 worker 超出账户有效吞吐，GLM 的 5/20、7/20 是"限流等待"与"模型质量"混淆的结果。两个 worker 的四题冻结训练校准：4/4 一次尝试的 V2 轨迹，51/51 次上游调用完成，0 次 429 重试，$0.354103，解出 3 题；启动器改为 GLM 默认 2 个 worker。**两个 worker 的 GLM blank/S2 各 12/20**（blank 592 请求、20,333,394 prompt、216,940 完成 token、$6.976968；S2 498 请求、15,920,375 prompt、173,588 完成 token、$5.565405；稳定对合计 $12.542373），但仍累计了恢复的 429 退避：235/241 次恢复 429，退避 2,865/2,322 个线程秒（平均每任务 143/116 秒）；去掉这段等待，平均墙钟 217/180 秒，接近外部结果截图的 225/207 秒。累计付费支出 $20.346263（含此前正式 arm、GLM 烟测与被拒尝试、两个 worker 校准）。
- **Verus 版本与两题官方重跑**：本地 7 月 Verus 与基准 README 推荐的 9 月或更晚版本不一致；官方复现说明固定的 Verus commit 是 `ddc66116aa7a844a9e19cc50922fe85c84b8b4a5`。已安装官方版本（并列放置，保留旧二进制；二进制报告 `0.2025.09.11.ddc6611`，SHA-256 `737048da…66e2d`，vstd 构建验证 1,147 个义务，0 错误），两个有争议的发布参考答案都验证通过，所以这两题的编译失败是"本地验证器版本失配"，而不是基准题坏了。对这两题用官方版本重跑 actor：GPT、DeepSeek、GLM 的 blank/S2 六个条件里，每个都是 1/2（`f24cf9cc9db98c56f792` 解出，`826687f9c56eb8e65d5d` 600 秒超时）；合并其余 18 题不变的结果，临时修正的 blank/S2 估计为 GPT 19/18、DeepSeek 14/14、GLM 13/13。这次重跑新增计量花费 $1.947193（DeepSeek $0.310558，GLM $1.636636）；GLM blank/S2 仍有 17/21 次恢复的 429、193/372 线程秒的退避。evaluator 新增 `--item-id` 过滤。
- **外部结果截图对照**：截图作者侧（7 月 Verus，无技能 vs 一份 baseline/native 技能）：DeepSeek 13→15、Qwen FP8 5→4、GPT 18→17、GLM 16→16。其第二列很可能是 838 字节 `initial.md`（SHA `96a55758…`），不是我们 4,179 字节的 S2（SHA `15496115…`），所以两张表不能拼接；截图里的 GLM 16/20 和 Qwen 的行不并入受控表。
- **结论**：S2 在 GPT 上 -1、DeepSeek 0，GLM 的 +2 被限流吞吐混杂，之后重做了。
- **局限**：每个条件单次 rollout；GLM 的 worker-20 结果仅留作溯源；`/18` 是仅用于诊断的次要数字；修正只覆盖 2 题，不是完整的官方 Verus 重跑。
- **来源**：`skillopt-verusage/refine-logs/FIXED_TEST20_RESULTS_20260820.md`、`IMAGE_RESULT_SETTING_AUDIT_20260820.md`、`BASELINE_PARITY_CONTRACT_20260819.md`；`research_memory/CURRENT.md` "Blank/S2 Four-Model Baseline Audit (2026-08-19)" 与 "Official Verus Targeted Rerun and Image Setting Audit (2026-08-20)"；`research_memory/.../experiments/20260819-170848-*`；`CROSS_PROVIDER_EVALUATION_SETUP_AND_API_BRIDGES.md`。提交 `f394a67`/`42b6d0d`（四模型 Codex 基准）、`aed6101`/`cf9418f`（接受恢复的 Codex 重连）、`3803b80`/`f0b5ac0`、`f34bfdf`/`09006b7`（GLM 429 退避）、`f378ba5`/`c8daff3`、`a997184`/`d2958ef`、`90c53d7`、`fa2a49d`、`037c0f7`（评估器对齐与审计）、`d6fc775`。

### E23 四模型 blank / S1 / S2 留出评测（08-21，最终版）

- **动机**：E22 的数字有吞吐、版本、外壳混杂；做一轮"与参考合同对齐"的最终矩阵，并加入 S1，同时展开 Qwen。
- **做法**：test-20（hash 同上）；4 个 actor × 3 个条件（no-skill / S1 / S2）；GPT-5.6 Sol（原生 Responses，max 推理，1,048,576 上下文，本地额度）、DeepSeek V4 Pro（原生 Responses，high，1M）、GLM-5.3（Responses → Chat 桥，max + thinking，1M；所有三个条件用同一个桥 SHA `b7f3d067…600c4a`，只有上游明确返回 `finish_reason=length` 才把单次输出上限从 8,192 扩到 131,072）、Qwen3.8-27B BF16（本地 vLLM Chat 桥，xhigh + 保留 thinking，262,144 上下文，共享 4×L40S、TP=4）；Codex CLI 0.147.0；600 秒；每个 actor×技能×任务只有 1 次保留的 rollout；blank 明确无技能，S1 和 S2 的任务提示 SHA 相同。
- **结果（主表，7 月 Verus）**：

| 模型 | blank | S1 | S2 | blank→S2 | 超时数（blank/S1/S2） | 平均耗时 s（blank/S1/S2） |
|---|---:|---:|---:|---:|---|---|
| GPT-5.6 Sol | 18/20 | 17/20 | 17/20 | -1 | 1/2/1 | 175.22 / 210.85 / 171.58 |
| DeepSeek V4 Pro | 14/20 | 14/20 | 14/20 | 0 | 6/6/6 | 314.58 / 310.06 / 282.50 |
| GLM-5.3 | 15/20 | 15/20 | 16/20 | +1 | 6/4/2 | 314.52 / 255.48 / 180.40 |
| Qwen3.8-27B BF16 | 3/20 | 5/20 | 6/20 | +3 | 16/15/15 | 546.60 / 533.45 / 515.48 |

  项目分布（AC/AL/IR）：GPT blank 6/6、7/7、5/7；GPT、DeepSeek、GLM 的差异集中在 AC，AL 都是 7/7，IR 在 7 月 Verus 下均 5/7；Qwen 的变化来自 AL 与 IR，三个条件都没有解出 5 道历史 Claude 失败题。每个 arm 都有 20/20 提供方有效结果，240 个主结果 + 24 个官方两题结果 = 264 条保留结果，其中 164 个 SOLVED 全部同时通过独立 Verus 与 Lynette，97 条 V1、167 条 V2。
  历史 Claude 失败题（5 题）解出：GPT 3/2/2，DeepSeek 1/1/1，GLM 1/1/1，Qwen 0/0/0，所以正向差值不能由这 5 题解释。
  成对转移（节选）：GPT blank→S1 退步 1（`…lemma_eventually_always_no_other_pending_request_interferes_with_vrs_reconcile`），S1→S2 一增一退（净 0），blank→S2 退步 1（`…resource_match__lemma_from_after_receive_ok_resp_to_send_create_pod_req`）；DeepSeek 三个条件解出的任务集合完全一致；GLM blank→S2 增益 1（`…api_actions__lemma_list_pods_request_returns_ok_list_resp_containing_matching_pods`）；Qwen blank→S2 增益 3（`AL__leads_to_by_borrowing_inv`、`IR__host_impl_v__make_send_only_event_results`、`IR__delegation_map_v__impl3__values_agree`）。Qwen S1→S2 三增两退，GLM blank→S1 与 GPT S1→S2 各一增一退，聚合分数掩盖了任务交换。
  官方 Verus 两题（ddc66116）：GPT 2/2、2/2、2/2；DeepSeek 1/2、0/2、1/2；GLM 1/2、1/2、0/2；Qwen 0/2 三个条件；"针对性混合"（18 题 7 月结果 + 2 题官方新鲜结果；不是完整官方重跑）：GPT 20/19/19、DeepSeek 15/14/15、GLM 16/16/16、Qwen 3/5/6。GLM 的 7 月 S2 涨点在混合里被官方 `IR__marshal_ironsht_specific_v__impl2__lemma_serialize_injective` 的回退抵消。
  已知计量 API 费用下界（主 + 官方两题）：$35.33997（DeepSeek $9.21704，GLM $26.12293；DeepSeek 按统一低峰价重算则 $6.91832，两家合计 $33.04124）；GLM 的 $26.12293 是三个 20 题主条件合计 $21.75512 加 6 个官方任务 $4.36780，共 66 个任务 rollout，约 $0.39580/任务；DeepSeek 分条件已知费用 blank $4.24068 / S1 $1.99152 / S2 $2.04589，统一低峰价重算 $2.12034 / $1.81314 / $2.04589。Qwen 的 API 费用为 0，三个主条件占用共享 4 卡服务窗口 10,995.54 秒（12.22 个服务窗口 GPU 小时，不能独占归因）。GPT 的费用是本地额度，不折算。
  共同成功题的配对效率（节选）：GLM blank→S2 共同成功 15 题，平均耗时 217.50 → 104.61 秒，每题费用 $0.17440 → $0.13116；DeepSeek blank→S2 共同 14 题，191.25 → 143.15 秒；GPT blank→S2 共同 17 题，125.52 → 148.50 秒；Qwen blank→S2 共同 3 题，368.38 → 270.58 秒。
- **机制证据（逐题轨迹审阅，只引用候选 diff、工具动作、验证器诊断、用量，不推断模型私有思维链）**：成功案例与"合同优先、双向成员见证（membership witness）、匹配真实定义的递归/量词形状、保留已验证检查点"一致；失败案例常伴随未执行这些规则、过度展开 `Step` 变体、忽略已有领域引理。例如 GPT 在 `…resource_match__lemma_from_after_receive_ok_resp_to_send_create_pod_req` 的 S2 轨迹展开所有 `Step` 变体、漏掉两个现成的领域引理而超时；GLM 在 get/delete 任务 blank 287.73 秒通过，S1 只写一个无见证的集合相等断言 215.98 秒失败，S2 用 133 行明确处理 delete/update 两个分支 301.53 秒恢复。这是事后案例证据，不是各规则的独立消融。
- **与外部 baseline 网格的差异**：我们的 no-skill 对其 no-skill：DeepSeek 14 对 13、Qwen BF16 3 对 FP8 5、GPT 18 对 18、GLM 15 对 16；其他对齐项包括 test manifest、Codex 0.147 二进制、600 秒、worker=1、推理/上下文、Chat 历史/工具 ID 语义和普通/长度重试输出预算；不对齐项：技能处理（baseline-native 不是我们的 S1/S2）、Qwen 的 FP8/BF16、两边 Verus 版本字符串相近但二进制 SHA 不同、外层隔离命名空间 + Codex `danger-full-access` 对 `workspace-write`、绝对验证器路径不同使提示字节不同。
- **审计**：二轮只读审计 PASS（24 个正式 arm、264 条保留结果、198 条桥接结果 `provider_valid=true`，复算 matrix/per_task/transitions/官方两题/混合，fail-closed 故障注入，独立回归测试 Codex 外壳 46/46、SkillOpt/桥 80/80）。
- **结论**：S1/S2 不是模型无关的单调增益：GPT -1、DeepSeek 0、GLM +1、Qwen +3；GLM S2 同时改善分数、耗时和已知计量费用，Qwen S2 同时提高分数并降低平均耗时、请求数和 prompt token，但其费用是共享本地 GPU 服务窗口，不能和 API 美元直接比较。
- **局限**：每个条件单次 rollout；Qwen 偏离了预注册计划（使用他人持有的共享服务、checkpoint revision 因权限不可读、三个条件并发而不是串行、BF16 而非 FP8）；所有 264 个保留的 `run_manifest.json` 继承了错误的 `stage` 标签 `auxiliary_dev_fidelity_smoke`（arm 级合同的留出目的是对的，历史原始清单不回写，生成器已修复）；少数传输错误没有用量，所以美元数是下界；这个 test-20 现在已被查看轨迹，按后续决定只能作诊断，不能用来选方法。
- **来源**：`skillopt-verusage/refine-logs/SKILLOPT_S1_S2_CROSS_MODEL_FINAL_REPORT_20260821.md`、`SKILLOPT_S1_S2_CROSS_MODEL_REPORT_20260821.md`、`JULY_VERUS_RESULT_AND_REGRESSION_ANALYSIS_20260821.md`、`EXPERIMENT_TRACKER.md`、`EXPERIMENT_PLAN_20260821_002906.md`；`research_memory/CURRENT.md` "SkillOpt S1/S2 Four-Model Held-Out Evaluation (2026-08-21)"；`research_memory/.../experiments/20260821-130358-*`；`$RUNS/skillopt-verusage/report-s1-s2-20260821/{aggregate-live,figures/july_verus_cross_model_summary}`。分支：`feature/skillopt-verusage-20260812`、`Vskill-0822`；提交 `0c2341c`、`8a8b587`、`90c53d7`。

### E24 GPT/GLM 轨迹案例研究（08-21）

- **动机**：用可见的轨迹证据解释同一技能在不同模型上的方向不同。
- **做法/结果**：对留出任务 `0a8f681e5d0104455f3b` 做审计：GPT-5.6 Sol 在 blank/S1/S2 都解出，耗时 339.54 / 479.03 / 464.71 秒；技能让累计输入 token 从 1.420M 增到 2.402M / 2.449M，改变的候选检查点从 8 增到 14 / 13，失败的 Verus 调用从 8 增到 14 / 13；S2 还把第一次编辑从 98 秒推迟到 154 秒（编辑前的命令数 34 对 10）。支持的机制是冗余的合同优先检查加更细的验证器引导分解，不是花在读技能文件上的几秒。GLM-5.3 在这个任务上 blank 是 602.49 秒超时（25 次失败 Verus 调用），S1 和 S2 分别 558.54 / 502.87 秒解出（12 / 13 次失败）；blank 的最终证明留下两个语义跳跃（未编组 Pod 的元数据相等；Pod 相等到 DynamicObject `object_ref` 相等），技能条件下的证明显式建立了 `metadata → object_ref → map key → stored object` 单射链。
- **结论与局限**：每个条件一次 rollout，没有隐藏推理；因为 S1 已经解出，主要支持的成分是共享的合同/桥/有界迭代核心，S2 独有的内容没有被单独识别；这是机制证据，不是稳定因果估计。
- **来源**：`research_memory/CURRENT.md` "GPT/GLM Skill Trajectory Case Study (2026-08-21)"；`research_memory/.../notes/20260821-180041-*`。

### E25 Trace2Skill 基线（08-13 ～ 08-21，在 `feature/trace2skill-verusage-20260813`）

Trace2Skill 是另一种技能构造方法：把每条完整轨迹交给 LLM 分析，产出"补丁"，再分层合并成一个技能目录（根 `SKILL.md` = M，参考文件 = R）。本节是用它做的基线。

**E25a IronKV 上 Trace2Skill 风格技能组织基线（08-13，提交 `7dc1764`、`cbb7ca8`）**

- **动机**：比较"文本 MAP/REDUCE 合并"和"按语义组织"两种技能目录构造方式。
- **做法**：77 条 Claude Sonnet-4.5 的 IronKV 完整 hands-off 轨迹作训练输入（路由到成功记忆 53 条 = 43 条官方 `TRUE` + 10 条官方 118 题基准之外的平凡直通；失败原因/记忆 24 条）；留出集 15 个官方 `TRUE` 的 IronKV 任务，模块分层确定性选择，泄漏组件重叠 0；学生是单次长对话的 `deepseek-v4-pro`，ReAct 风格，一个 turn = 一次有效工具 Action；阶段 A 40 turn，阶段 B 对选定的 6 个任务重新抽样，60 turn；温度请求 0.2（DeepSeek thinking 模式不接收，有效温度 null）；成功需要当前候选哈希同时通过 Verus 和 Lynette、原文件哈希不变；有效编辑→Verus 循环之后连续 13 个无实质进展的工具 turn 触发主机侧停止（对所有条件一致）。两个技能：原生 Trace2Skill MAP/REDUCE（77 个 MAP 补丁，分层 REDUCE，批 5、至多 5 层），和 DeepSeek 归纳的 semantic-v4 `(M,R)`（根文档 + 14 个语义有界参考 + 88 张卡片）。
- **结果**：

| 条件 | 阶段 A（15 题，40 turn） |
|---|---:|
| 无技能 | 8/15 |
| 原生 MAP/REDUCE 技能 | 7/15 |
| semantic-v4 技能 | 8/15 |

  semantic-v4 的初跑是 7/15，纠正一个主机侧误停后重跑任务 15，记录为 8/15；它新解出无技能没解出的任务 3，但丢了仅无技能解出的任务 6；在 7 个共同成功任务里，5 个用更少的有效动作 turn（合并 155 → 123，均值 22.1 → 17.6）。阶段 B（选定的 6 个失败任务，60 turn 新鲜重抽）：无技能 1/6，semantic-v4 3/6，三个成功都独立复核了 Verus、Lynette 和合同保留，没有发现任务替换或合同削弱。原生 MAP/REDUCE 把异质的 IronKV 机制（序列化、映射/范围、量词、归纳、集合、循环不变式、语法/环境、结构证明）过度压缩成一个根文档 + 一个"万能"参考文件（合并输出明确写着把 20 多个参考文档去重成 1 个）。
- **结论**：这是对"技能组织方式"的基线研究，不是技能稳健提升 IronKV 解出的证据；semantic-v4 的选定重抽样信号很有希望但很小，阶段 B 不能与阶段 A 聚合成一个无偏的 15 题分数。
- **局限**：学生只有 DeepSeek V4 Pro；阶段 B 是被选的、小的；主机侧的 13 turn 进度守卫会截断一些有前途的分支。
- **来源**：分支 `feature/trace2skill-verusage-20260813` 上 `trace2skill_verusage_baseline_test/README.md`、`results/`（`split_and_leakage_audit.json` 等）、`skills/{native_compressed,semantic_v4}/`；`research_memory/projects/verus_self_evolving/experiments/20260813-105146-ironkv-trace2skill-style-held-out-skill-organization-baseline/ENTRY.md`。（这条分支的文件在本章其他分支/main 上不存在，只能通过 `git show origin/feature/trace2skill-verusage-20260813:<path>` 读取。）

**E25b 官方 Trace2Skill 原生基线在固定划分上的评测（08-19 ～ 08-21，提交 `d6fc775`、`83fd51b`、`92a1e8a`）**

- **动机**：把"原生官方 Trace2Skill 技能"（10 个文件的目录，入口 SHA-256 `40de0d04…9452bd`）放到与 SkillOpt 相同的固定划分上，和"无技能"比。
- **做法**：DeepSeek V4 Pro 在 40 个留出任务上（固定划分的 val 20 + test 20，训练的 40 题被排除）；其他提供方只在 test-20 上复现；同一套已审计的 Codex CLI 外壳、原生 Responses 桥、文件系统隔离、proof-outcome-v3 评分、high 推理、600 秒/任务。（`83fd51b` 还加入了跨任务全局技能验证流水线，没有结果记录。）
- **结果**（全部按每个划分的 20 题平均，含超时）：

| 模型 | 划分 | 无技能 | 原生官方基线技能 |
|---|---|---:|---:|
| DeepSeek V4 Pro | val | 16/20 | 15/20 |
| DeepSeek V4 Pro | test | 13/20 | 15/20 |
| DeepSeek V4 Pro | val+test 合计 | 29/40 | 30/40 |
| Qwen3.8-27B FP8 | test | 5/20 | 4/20 |
| Qwen3.8-27B BF16 | test | 7/20 | 6/20 |
| GPT-5.6 Sol（max） | test | 18/20 | 17/20 |
| GLM-5.3 | test | 16/20 | 16/20 |

  DeepSeek 每任务平均成本 $0.026516 / $0.030211（无技能 val / test）对 $0.036608 / $0.034202（带技能 val / test）；GPT 每任务平均 $0.763650 对 $0.917086；GLM $0.421165 对 $0.403940。GPT 与 GLM 的 9 题在"统一固定装置策略"下都记为失败（测试夹具缺一个必需的编译器参数）。
- **结论**：原生官方基线技能没有一致提升：DeepSeek +2（test）、其余模型 -1、-1、0。
- **局限**：单次；这些是 Trace2Skill 分支侧的评测，使用 7 月 Verus（对应 E22 的"外部结果截图"，与我们的受控 blank/S1/S2 表不能直接拼接）。
- **来源**：`origin/feature/trace2skill-verusage-20260813:baseline-test-20260819/{README,result}.md`、`CROSS_PROVIDER_EVALUATION_SETUP_AND_API_BRIDGES.md`、`artifacts/results/*/final_summary.json`；`skillopt-verusage/refine-logs/IMAGE_RESULT_SETTING_AUDIT_20260820.md`。

### E26 评测对齐、Trace2Skill 并入共享评估器、Qwen 三臂（08-22 ～ 08-27）

- **动机**：E22/E23/E25 的评测合同不一致（正确性和轨迹保真度混在一起、超时的终点概念、GLM 429 重试没开、actor 沙箱、Verus 版本、缓存 token、账本口径）；要把 SkillOpt 和 Trace2Skill 放到同一个评估器上。
- **做法（`Vskill-0822`，08-22）**：只选择性迁移上游 Trace2Skill 的可复用执行合同，不整树合并。把四个判断拆开记录：`proof_solved`（独立 Verus + Lynette + 安全；超时后验证通过也算解出）、`within_budget`、输入安全、V0/V1/V2 保真度（只管轨迹是否可复用，不再否决证明或自动重试）；GLM 429 退避（12 次、1–30 秒、不触发扩大输出预算）进入两个 profile；新增 actor 的挂载/网络/seccomp 隔离；固定 Verus 发布 `release/0.2025.09.12.bb1f342`（commit `bb1f342683fd26de011825725a55325b65e7d359`），保留 `ddc66116` 作比较器；新增缓存/未缓存输入 + 输出 token 图（`cached + uncached = total input`，推理 token 只作输出子集）。
- **结果（模型无关验证）**：146 个 `skill-evolution-pilot` + `skillopt-verusage` 测试通过；actor 隔离端到端烟测通过；两个已知版本敏感的保留 GPT blank 候选在 `ddc66116` 和 `bb1f342` 下都通过。没有运行任何付费推理，所以这不建立分数、token 或耗时一致性。
- **并入共享评估器（08-23 ～ 08-25，提交 `d3b9dcb`、`e62bea7`、`6a9e1d4`、`5c9f87c`、`abae376`、`5a16722`、`e835303`、`1e261e5`、`c76c477`、`7404e38`、`9de85ba`；合并 PR #1 于 08-25，分支 `feature/trace2skill-baseline-integration-20260823`）**：固定 test-20 评估器接受单个 Markdown 技能或完整的 Trace2Skill 风格目录（符号链接被拒；技能哈希同 Trace2Skill 谱系哈希；运行后任何被清点的技能文件被改动，就不计解出）；主机 60 秒宽限只作用于 actor 关机，不被 actor 忽略 SIGINT 的情况拖住（15 秒后强杀）；SkillOpt 固定在 commit `9639719632daecacd1baaa47fe781f3c0253600a`，打补丁后的完整 Git 树 `7e207482b0bf0238b21e13976f6f9da5f130072c`；`trace2skill-verusage/` 的生产者运行时从 `92a1e8a` 快照 vendored（树 `e8ef9e77…`；只保留原生全局 MAP/REDUCE 路径，排除已弃用的 ReAct 任务求解外壳、语义 REDUCE/路由、semantic-v4、M_core、候选门、旧评估桥）。离线测试：主分支就绪套件 240 个通过 → 并入后 254 个通过（1 个可选 Torch 跳过）；三个独立评审对评测安全、SkillOpt 交付、合并就绪都返回 GO；一个预合并的 GPT 单题烟测 1/1，0 超时，V2 完整保真度（只测了 GPT direct，它仍是非隔离的，不是四提供方一致性）。已知小缺口：运行后检查拒绝改变已清点文件，但还不拒绝新增文件。
- **Qwen test-20 三臂（08-26 ～ 08-27）**：Qwen3.8 在 1200 秒预算下的 blank / S2 / Trace2Skill 三个条件，解出 5/20、7/20、6/20，完整账本 token（输入 + 输出，含重试和归档/超时后尝试）合计 9,412,193、8,588,155、8,991,255；做了一个"结果/成本"合并热图（红绿表示失败/通过，色深表示 token 成本），并提供可复用命令（提交 `ca76368`、`eccceba`、`01d2f0b`）。
- **结论**：对齐只能消除系统性偏差，不能把单次 test-20 变成确定性测量；下一个正式四提供方重跑需另行批准。
- **局限**：Qwen 三臂的 1200 秒运行本身的来龙去脉（谁提议、条件细节、重复数）在仓库里只有热图条目的描述，细节**未确认**；单次；描述性，不是新的因果证据。
- **来源**：`skillopt-verusage/refine-logs/VSKILL_0822_TRACE2SKILL_ALIGNMENT.md`；`skillopt-verusage/TRACE2SKILL_EVALUATION_HANDOFF.md`；`trace2skill-verusage/README.md`；`research_memory/CURRENT.md` "Vskill-0822 Evaluation Alignment Branch (2026-08-22)"、"Fixed Test Handoff And Main Readiness (2026-08-23)"、"Trace2Skill Shared Evaluator Integration (2026-08-23)"、"Qwen Test-20 Three-Arm Heatmaps (2026-08-26)"；`research_memory/.../decisions/20260822-131339-*`、`20260823-222311-*`；`research_memory/.../experiments/20260826-225014-*`；`skillopt-verusage/scripts/plot_test20_heatmaps.py`。运行目录 `$RUNS/skillopt-verusage/qwen38-three-arm-budget1200-20260826`、`$RUNS/skillopt-verusage/vskill-0822-integration-20260822`。

### E27 SkillOpt 文献与多文件审计、V-FACE 方向（08-19 ～ 08-22）

- **SkillOpt 与 Skill Entropy 文献比较（08-19）**：SkillOpt（arXiv:2605.23904v2）让目标模型冻结、用验证集门控地编辑一份外置技能；Skill-Entropy RL（arXiv:2608.05139v1）则改模型权重，奖励输出的逐步技能标签计划与金标任务的平均转移难度排名相符。后者的"熵"其实是参考模型准确率之比，不是 Shannon 熵，奖励也不是逐位置比较；它的论文里更大的基础→最终提升包含 SFT 和 GRPO，纯粹相对只用答案的 GRPO 的增量在 Qwen3-4B 和 Qwen3-1.7B 上是 +9.6 和 +7.9 点。对本项目的价值是"切换/路由假设"，不是可直接搬来的奖励。
- **SkillOpt 多文件支持审计（08-21）**：SkillOpt `main`（`bdfdc30`）的核心研究产物仍是单个 Markdown 字符串 `best_skill.md`；SkillOpt-Sleep 支持带 frontmatter 的 `SKILL.md` 并可在合并的 PR 212 之后一夜整合多个已有技能，那是多技能扇出，不是对同一个 Anthropic 风格技能目录内的 `references/`、`scripts/`、`assets/` 多文件联合演化；两个相关 issue 都已关闭而无对应实现 PR。
- **失败驱动的 idea 发现与 V-FACE（08-21）**：对 9 个历史整篇候选，选择集 oracle 并集是 15/20，恰好等于最佳单个固定候选，所以整篇路由没有空间；80 个"模型×任务"单位的 blank/S1/S2 模式：`SSS=46`、`UUU=24`、`SUS=3`、`SSU=1`、`USS=2`、`UUS=2`、`USU=2`，只有 10/80 的最终状态改变。三个离线试点：整篇路由零余量；结构化轨迹压缩 532.94 倍且所需账本字段完全覆盖；只有 1/8 的近失误引理对比可被机械提取（这一点使"类型化动作编译器"成为硬门槛）。选定的 Phase-0 方向 V-FACE：对 3 个冻结的类型化证明动作模板做前瞻性评估/准入协议，区分 Build-only 强制编辑的技术有效性、随机化卡片暴露 ITT、采用遥测；独立新颖性评审对唯一合理的方法增量只给 PARTIAL，四轮方法评审收敛到 8.00/10 但经验结论仍是 REVISE。下一步只做 R001–R005：清单/污染审计和 30 检查点的 CPU 编译器门；在此之前不实现运行时检索，也不声称解出率/token 收益。
- **局限**：这些都是文献/设计/离线事后分析，没有前瞻性方法证据；test-20 已被查看，之后只能诊断。
- **来源**：`research_memory/projects/verus_self_evolving/literature/20260819-200347-*`、`20260821-203750-*`；`research_memory/projects/verus_self_evolving/ideas/20260821-213956-skillopt-verus-failure-driven-v-face/ENTRY.md`；`idea-stage/IDEA_REPORT_20260821_212001.md`、`IDEA_CANDIDATES_20260821_212001.md`、`docs/research_contract_20260821_212001.md`；`refine-logs/{PIPELINE_SUMMARY,REFINEMENT_REPORT}_20260821_212001.md`、`refine-logs/verifier-factored-skillopt/`；`research_memory/CURRENT.md` "SkillOpt Multi-File Support Audit (2026-08-21)"、"SkillOpt Verus Failure-Driven Idea Discovery (2026-08-21)"、"SkillOpt And Skill Entropy Literature Review (2026-08-19)"；提交 `d4fbcf9`、`a2e45f9`、`543bf0f`。

### E28 仓库与基础设施里程碑（非实验，但影响后续可复现性）

- 07-20：仓库命名为 `verus-skill-learning`；18 个按模块拆分的提交（日期在 07-02 ～ 07-20）发布到公开 GitHub 仓库 main（`5d21a81`）；每个协作者通过 `VERUS_SKILL_DATA_ROOT` / `VERUS_SKILL_DATA_LAYOUT` 指向自己的数据，生成的运行输出放在 `VERUS_SKILL_RUN_ROOT`（必须存在、可写，并与仓库和数据根不相交）；原因：旧仓库跟踪约 309,688 个文件、Git pack 约 1.22 GiB。（`research_memory/CURRENT.md` "Repository And Per-User Data Source Decision (2026-07-20)"）
- 07-21：agent 上下文迁移，根目录 `AGENTS.md` 使仓库内 `research_memory/` 成为权威记录；输出路径硬化，54 个核心单元测试 + 5 个 ATLAS 适配器测试通过。
- 07-21 ～ 07-22：公开安全的顶层工作区快照发布（`37581a0`）：原始数据集、完整运行目录、缓存、模型/API 响应、会议转录、大的衍生轨迹产物和个人绝对路径都不进仓库。
- 08-12：周报告收尾时发现 Git/GitHub 发布没有跟上研究里程碑（GitHub main 还停在 07-26 的 `deefdab`）；不得批量暂存、不得回改提交时间戳。之后的提交按"里程碑日"批量补交（所以 08-20 的提交说明里写着"07-26 to 07-30"之类的区间）。
- 08-22 ～ 08-25：`Vskill-0822` → 整理版 `Vskill-0822-curated` → 快进到 main（`d3b9dcb`，08-23）；Trace2Skill 集成经 PR #1 合并（08-25）。

---

## 6. 数字不一致与"未确认"的清单

**6.1 同一个量在不同来源里的不同数字**

| 量 | 说法 A（来源） | 说法 B（来源） | 说明 |
|---|---|---|---|
| DeepSeek V4 Pro 在 test-20，blank | 13/20（E22 worker-20 表，`FIXED_TEST20_RESULTS_20260820.md`；Trace2Skill 分支侧 `result.md` 也是 13/20） | 14/20（E23 最终对齐矩阵，`SKILLOPT_S1_S2_CROSS_MODEL_FINAL_REPORT_20260821.md`） | 后者是参考合同对齐后的最终结果；前者属于不同的项目 profile；此外还有"项目 profile 的 S1 11/20"（`EXPERIMENT_TRACKER.md` R204），不与参考主表混 |
| GLM-5.3 在 test-20，blank / S2 | 5/20、7/20（worker-20，限流混杂） | 12/20、12/20（worker-2，稳定但仍有恢复的 429 等待）；15/20、16/20（08-21 最终对齐矩阵）；16/20、16/20（Trace2Skill 分支侧结果）；13/13（08-20 临时的官方两题修正）；16/16/16（08-21 的官方两题"针对性混合"） | 全是不同设置/修正阶段，都保留；稳定性顺序以 08-21 最终矩阵为准 |
| GPT-5.6 Sol blank/S2 | 18/17（主表） | 19/18（08-20 临时官方两题修正）；20/19/19（blank/S1/S2 针对性混合，08-21） | 针对性修正只覆盖 2 题 |
| 选择集上 S0 | 16/20（`40/20/40` 划分，08-13，`CODEX_PRO_0813_EPOCH1_RESULT_20260813.md`） | 13/20（固定 40/20/20 划分，08-17 ～ 08-18） | 不同划分/任务/超时，不可比；Flash 目标 S0 在 40/20/40 划分上是 0/20 → 6/20 |
| E1 候选技能字节数/哈希 | 08-13 的候选 2,932 字节（SHA `b94eb236…`） | 固定 80 题 S1 的 SHA `fb458431…` | 不是同一个技能（不同划分） |
| 累计花费 | $7.449787（08-20 初）→ $20.346263（08-20 后）（`FIXED_TEST20_RESULTS`、`CURRENT.md`） | $35.33997 已知计量下界（主 + 官方两题，08-21）；固定 80 题 actor 累计 $35.359983 / $36.644465（含修复门） | 作用范围不同（前者是 08-20 当日的评测活动累计；$35.33997 是 08-21 矩阵本身；$35.36 是 SkillOpt 训练的 actor 账本），不要相加或混用 |
| S1/S2 的含义 | 对 08-13 的 Pro epoch：S1 为接受的候选 | 对固定 80 题：S1 = E1 接受，S2 = E3 接受 | 报告里的 S1/S2 均指固定 80 题（SHA 见 E19/E23）；`research_journey_20261202.html` 里"S1 推断为 E1"的说法被 `SKILLOPT_S1_S2_CROSS_MODEL_FINAL_REPORT_20260821.md` 明确确认 |
| InfoGain 评分器模型 | E05 记录为 Qwen3.6-27B（`CURRENT.md`、`EXPERIMENT_RESULTS_20260714_162614.md`） | E13c 的图说明 `figures/infogain_caption.md` 写作 "frozen Qwen3.5-27B scorer"，`CURRENT.md` 只写 "frozen Qwen scorer" | 版本号写法不一致，未确认是否同一模型的不同写法 |

**6.2 未确认 / 仓库里没有找到**

1. 08-13 的"失配的 Pro 批次"（Copilot + DeepSeek 代理）和"8 任务 Pro 校准 + 20+20 配对检索门"的结果：只有决策与实现提交（`29cf982`、`51a59e1`、`ebf70e5`），本章时间范围内没有找到结果记录。
2. 07-22 之后"带验证器反馈的匹配重跑 closest-failure 的 H0/H1/H2（工作区内 Verus 包装器）"：被列为"立即下一步"，8 月底以前没有找到结果。
3. R3 InfoGain 的完整汇总（评分在 10/12 对处停止，该部分未用于正式比较）；07-30 之后是否补齐，本章范围内没有记录。
4. ATLAS 的 `runs/pilot_v1/REPORT.md` 和分类 JSON 不在仓库里（只在 `$RUNS`），未能核对其原文；表中数字来自 `CURRENT.md`、`ATLAS_PAIRED_RESULTS.md` 和 07-20 总览。
5. Qwen3.8 1200 秒三臂（5/7/6）的运行设计、重复数和执行日期细节，除热图条目外没有找到其他记录。
6. 08-10 之前的 Flash 目标运行里提到的"v1–v4 变体"（环境错误、两小时任务超时、64K 截断、停在基线阶段）的逐个数字没有记录，只有定性说明。
7. R043–R053（留出的前沿模型评测）没有在本章范围内开始，R042 保持未完成。
8. `docs/research_journey_20261202.html` 把"S1 指 E1 接受的技能（推断）"作为推断写出；本章已用 `SKILLOPT_S1_S2_CROSS_MODEL_FINAL_REPORT_20260821.md` 的哈希表确认 S1/S2 是固定 80 题的 E1/E3 接受技能。

**6.3 通用注意事项**

- 本章几乎所有对比都是单次 rollout；选择集上的提升是样本内证据；测试集 test-20 被多个提供方评估，并在 08-21 之后被检查过轨迹，之后只能作诊断。
- 基础设施混杂（输出被截断、Verus 7 月版 vs 官方版、429 限流、Qwen 工具权限、共享 GPU 服务、过时 crate 别名）在 E07/E08/E11/E16/E21/E22/E23 中反复出现，是理解"负结果"的关键。
- 所有费用都是已知计量下界或折算价；GPT 用本地额度，Qwen 用本地 GPU，不能折成美元相加。

---

## 7. 产物位置汇总

| 实验 | 主要仓库路径 | 分支（commit） |
|---|---|---|
| E00 离线回放 | `results/offline-replay-baseline/`、`docs/eval_summary.md`、`analysis_verusage_trace_ideas_20260624/` | main（`7ebc542`） |
| E01–E05 InfoGain | `refine-logs/EXPERIMENT_RESULTS_*.md`、`EXPERIMENT_AUDIT_*.md`、`GROUP_MEETING_THREE_TARGET_IG_20260716_zh.md`、`src/verus_self_evolve/`、`research_memory/projects/verus_self_evolving/experiments/20260704-*`…`20260714-*` | main（`d554ed9`、`d788d26`、`3bcbce7`、`23d109c`、`b2071fb`） |
| E03、E09 ATLAS | `atlas-verusage-reproduction/`、`refine-logs/ATLAS_PAIRED_RESULTS.md` | main（`56193d0`、`30d97be`） |
| E06–E08、E10 hands-off 蒸馏 | `refine-logs/EXPERIMENT_{PLAN,TRACKER}*.md`、`refine-logs/r041_prompts/`、`refine-logs/WEEKLY_MEETING_BRIEF_20260723.md`、`refine-logs/CODEX_THREE_CASE_BASELINE_20260722_222807.md`、`PLAN.md`、`CHECKLIST.md` | main（`c05b553`、`4ad9339`、`b085d64`、`b502140`、`a6ee26d`） |
| E11 综述 | `skill-distillation-analysis/` | main（`c98f3df`） |
| E12 日志保真度 | `docs/hands_off_log_fidelity_audit.zh.md`、`scripts/hands_off_log_fidelity/` | main（`deefdab`） |
| E13 三目标演化 | `skill-evolution-pilot/`、`figures/`（`token_evolution_*`、`small_model_*`、`infogain_*`、`single_problem_token_cost_overfit*`、`three-objective-*`） | `feature/skillopt-verusage-20260812`、`Vskill-0822`；整理版在 main（`2c85643`、`a98d18c`、`1071cac`、`a28b3aa`、`4317b94`、`e3e2505`、`50a6229`、`8d7a14b`、`01dac13`） |
| E14 检索设计 | `refine-logs/FINAL_PROPOSAL.md`、`refine-logs/retrieval-trigger-design/` | main（`23e4937`、`f1a91f4`、`f722ac9`） |
| E15 成本审计 | `research_memory/projects/verus_self_evolving/notes/20260806-030457-*` | — |
| E16–E21 SkillOpt | `skillopt-verusage/`（`refine-logs/`、`configs/`、`scripts/`、`src/skillopt_verusage/`、`tests/`、`skills/`） | `feature/skillopt-verusage-20260812`（`848d198`、`3bd00ec`、`1ab2516`、`80cf76f`、`6af1c1d`、`caf421e`、`3249732`、`9612008`、`01a8b55`、`a4dc9a3`） |
| E18 固定划分 | `fixed-claude-stratified-80-seed20260814/`、`skillopt-verusage/refine-logs/FIXED_CLAUDE_STRATIFIED_SPLIT_20260814.md` | `f99f50b`/`26f94d5`、`d33b1ec`/`1bbad83` |
| E22–E24 固定测试 | `skillopt-verusage/refine-logs/{FIXED_TEST20_RESULTS_20260820,IMAGE_RESULT_SETTING_AUDIT_20260820,SKILLOPT_S1_S2_CROSS_MODEL_FINAL_REPORT_20260821,JULY_VERUS_RESULT_AND_REGRESSION_ANALYSIS_20260821}.md`、`CROSS_PROVIDER_EVALUATION_SETUP_AND_API_BRIDGES.md` | `Vskill-0822`、`feature/skillopt-verusage-20260812`（`90c53d7`、`8a8b587`、`a997184`/`d2958ef` 等） |
| E25 Trace2Skill 基线 | `origin/feature/trace2skill-verusage-20260813:{trace2skill_verusage_baseline_test/,baseline-test-20260819/}` | `feature/trace2skill-verusage-20260813`（`7dc1764`、`cbb7ca8`、`d6fc775`、`83fd51b`、`92a1e8a`） |
| E26 对齐与并入 | `skillopt-verusage/refine-logs/VSKILL_0822_TRACE2SKILL_ALIGNMENT.md`、`skillopt-verusage/TRACE2SKILL_EVALUATION_HANDOFF.md`、`trace2skill-verusage/` | `Vskill-0822`（`467d03e`、`8a8b587`）、`Vskill-0822-curated`（`d3b9dcb`、`17aade9`、`4db10c2`、`2c0ddbb`、`93a1593`）、`feature/trace2skill-baseline-integration-20260823`（`e62bea7`、`6a9e1d4`…`9de85ba`，PR #1）、main（`ca76368`、`eccceba`、`01d2f0b`） |
| E27 文献/idea | `idea-stage/IDEA_REPORT_20260821_212001.md` 等、`refine-logs/verifier-factored-skillopt/`、`research_memory/projects/verus_self_evolving/{literature,ideas}/` | `a2e45f9`、`d4fbcf9` |

研究日志主线：`research_memory/CURRENT.md`（7 月、8 月各小节如上；该文件 5,787 行，按日期倒序混排，07-02 ～ 08-27 的小节分别在 `Hands-Off …`、`R041A …`、`Three-Objective …`、`SkillOpt on VeruSAGE Feasibility Proposal (2026-08-06)` 等标题下）；索引 `research_memory/INDEX.md`、`research_memory/registry/entries.json`。

注：本章没有把 9 月之后的工作（DeepSeek 增强、hint 分叉、卡片检索、40 题主比较、DeepScientist 试点、证明时间等）写进来，它们属于下一章；`research_artifacts/`、`trace-experience-autoresearch/` 的提交日期分别是 10 月和 10-11，不在本章范围。
