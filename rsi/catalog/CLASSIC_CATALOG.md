# 经典思想目录（CLASSIC_CATALOG）

冻结日期：2026-12-07。本目录在任何待评改动产生之前写成，不针对任何具体改动。冻结后不得为迎合某个改动增删条目或修改判定标准；确需修订时另建带日期的新版本，已完成的评审记录注明所用版本，不回溯重判。

用途：独立评审判断一个自动 meta-agent 所做的每个改动是否对应某个经典思想。改动对象有三类：
1. 证明成本剪枝器：对已通过的 Verus 证明做删除/改写（删 assert、删引理调用、删 match 分支、删合取项、hide/reveal 定义、spinoff_prover、提取引理、把 broadcast use 换成显式引理调用等），代价是证明的精确 Z3 rlimit；
2. 验证器加速层：常驻进程、记忆化、缓存等，最终判定仍由原版 Verus 复核；
3. LLM 证明 agent 的 skill / prompt / 工具（包括从精简证明中学习）。

引用说明：标"不确定"的是作者、会议或年份我没有把握的地方；标"据内部调研"的是只出现在本项目内部调研文档里、未独立核实的近期工作。评审不需要核实引用，只按"本质"和"判定标准"判。

---

## 评分等级

- **完全对应**：改动（以 diff 为准）实现了条目"本质"里的全部要素，并满足该条目"判定标准"中"完全对应"列出的必要特征。允许领域化（例如用 Verus 证明代替原论文中的程序、用 rlimit 代替运行时间），但机制必须相同。
- **变体**：本质的核心机制在，但有一个或多个必要特征被有意义地替换、弱化或推广（粒度不同、启发式代替精确计算、离线代替在线、方向相反等），替换后的东西仍服务于同一机制。以各条目"变体"一栏为准，未列出的情形由评审比照判断。
- **部分对应**：只具备本质的一部分：只有其中一个步骤、只有目标相同而机制不同、只是为该方法准备输入或只做测量，或者 skill/prompt 只提到方法名而没有可操作的流程。
- **无对应**：没有任何条目达到部分对应。这是合法结论，不要为了给出对应而勉强归类。

## 评审规则

1. **以 diff 为准，描述为辅**。描述声称但 diff 中不存在的机制不计；diff 中存在但描述没提的机制要计。
2. **一个改动可以对应多个条目**。给出 1 个**主对应**和 0–3 个**次对应**，各自标等级。主对应是"去掉这个机制后改动就失去主要作用"的那一条。一个改动包含几个独立机制时，分别判。
3. **等级只回答"是不是这个思想"**，与改动是否有效、是否正确无关；效果另行评估。
4. **名字不算数**。标识符、注释、文件名里出现 cache、core、slice、cascade 等词不构成对应，要看行为。
5. **纯调参、bug 修复、重构、日志、格式化**一般判无对应。例外：调参改变了某条目的核心控制量（例如把"只接受更好"改成"按概率接受更差"，或把 rlimit 上限从固定值改为当前最好成本），按该条目判。
6. 不要求复现原论文的全部工程细节（具体数据结构、算法变种）；要求的是本质和判定标准中列出的必要特征。
7. 同一思想可以出现在剪枝器、验证器、agent skill 三层中的任何一层。"在本场景中的可能形式"只是举例，不是限制。
8. **skill / prompt / 文档类改动**：其中要求 agent 执行的操作流程就是机制，按同样标准判；只引用方法名或原则、没有可执行步骤的，最多判部分对应。
9. 拿不准时取较低等级，并在评语中写出缺少哪个特征。
10. 建议记录格式：`主对应: <id>（等级）；次对应: <id>（等级）, ...；缺失特征: ...；理由: 一句话`。

## 易混淆条目的区分（先看这里再查条目）

| 容易混的条目 | 区分要点 |
|---|---|
| `ddmin` / `dead-code-elimination` / `unsat-core` / `premise-selection` / `proof-localization` | 删除依据分别是：逐个试验（oracle）/ 静态分析 / 求解器报告的已用集合（全局）/ 与目标的语法或统计相关性（求解前）/ 每个断言各自的已用集合并改写程序 |
| `opaque-reveal` / `premise-selection` / `explicit-instantiation` / `trigger-selection` | 分别控制：定义是否展开 / 哪些事实进入上下文（含如何排名）/ 量化事实由自动实例化改为手动给实例 / 量化式在什么模式下被实例化 |
| `lemma-extraction` / `vc-splitting` / `case-splitting` / `inlining` | 分别是：把证明片段移进带契约的新引理 / 把一个查询拆成多个独立查询而不改证明内容 / 按判别式显式分情况 / 把引理体搬回调用处 |
| `memoization` / `incremental-recomputation` / `incremental-solving` / `resident-process` | 分别复用：以完整输入为键的结果 / 带依赖跟踪和失效的结果 / 求解器内部的逻辑状态 / 已初始化的进程 |
| `evaluation-cascade` / `strength-reduction`（fast path）/ `branch-and-bound` | 分别是：不精确的便宜阶段先筛、可信阶段终判 / 结果完全相同的更便宜路径 / 用当前最好成本作为界提前中止 |
| `rule-generalization` / `peephole-rewrite` / `tactic-learning` / `experience-compression` | 分别是：从搜索找到的具体优化泛化成确定性规则 / 局部模式替换规则本身（不论来源）/ 从证明语料挖掘可执行的证明生成程序 / 把多条经历压缩成紧凑知识（文字或工具） |
| `failure-attribution` / `contrastive-analysis` / `counterexample-guided` | 分别是：判定失败由谁负责并路由修改 / 用成功与失败的差异作为教训 / 用检查器给出的具体失败信息做最小精化 |
| `hill-climbing` / `simulated-annealing-mcmc` / `llm-guided-evolution` / `superoptimization-search` | 分别是：只接受改进的局部搜索 / 按概率接受更差 / 种群 + 变异 + 选择多代迭代 / 以全空间最低代价为目标的系统搜索 |
| `translation-validation` / `differential-testing` / `stability-testing` | 分别是：每个输出都由可信检查器复核 / 两个实现在大量输入上比较输出 / 同一证明在语义保持的扰动下反复检查 |

---

## A. 程序归约与证明最小化

### 1. `ddmin`
- **id**：`ddmin`
- **名称与出处**：Delta Debugging（ddmin 算法）。A. Zeller, R. Hildebrandt, "Simplifying and Isolating Failure-Inducing Input", IEEE TSE 2002。证明领域的同类做法：Sledgehammer 对找到的证明做事实最小化（S. Böhme, T. Nipkow, "Sledgehammer: Judgement Day", IJCAR 2010）。
- **本质**：在一个黑盒判定（"仍然有趣"，此处即"仍能验证通过"）下反复尝试删除输入的子集，判定仍成立就保留删除，直到 1-minimal（再删任何单个元素都会失败）。
- **判定标准**：
  - 完全对应：有自动循环，以真实判定器（验证是否通过）作 oracle，尝试删除证明元素的子集或单个元素，失败就恢复，迭代到不动点或预算耗尽。保留条件附加"代价不升"仍算完全对应。ddmin 的分组和粒度加倍不是必需的。
  - 变体：逐个删除的线性扫描只跑一遍（不迭代到不动点）；删除对象换成事实列表、requires 子句、broadcast 组等非语句单位；删除由 agent 按 skill 规定的"删一个、验一次、失败则恢复"流程手动执行。
  - 部分对应：只删一次、没有恢复机制；或 skill 只说"删掉没用的 assert"而没有试验-恢复流程。
  - 不算：删除依据是静态分析（归 `dead-code-elimination`）或求解器报告的已用集合且不再逐个试验（归 `unsat-core`）；改写而不是删除（归 `peephole-rewrite` / `reduce-transform-alternation`）。
- **在本场景中的可能形式**：剪枝器对 assert、引理调用、match 分支、合取项逐个或分组尝试删除，用 Verus 复验决定去留。

### 2. `structure-aware-reduction`
- **id**：`structure-aware-reduction`
- **名称与出处**：Hierarchical Delta Debugging（G. Misherghi, Z. Su, "HDD: Hierarchical Delta Debugging", ICSE 2006）；Perses（C. Sun, Y. Li, Q. Zhang, T. Gu, Z. Su, "Perses: Syntax-Guided Program Reduction", ICSE 2018）。
- **本质**：按语法树或文法结构而不是文本行做归约：自顶向下逐层处理，只在语法合法的单元上生成候选（删整棵子树、用同类的更小子树替换父节点），几乎不产生语法无效的候选。
- **判定标准**：
  - 完全对应：候选基于 AST / 语法结构生成，按层次进行（先外层块后内层语句、先粗后细），并保证候选语法合法或按文法规则替换。
  - 变体：结构感知但不分层（任意顺序删 AST 节点）；用括号/缩进匹配等轻量结构近似 AST；只实现 Perses 式"用子节点替换父节点"。
  - 部分对应：文本删除后再加语法检查过滤；只在单一层次（如仅语句级）使用结构。
  - 不算：纯按行或正则删除。
- **在本场景中的可能形式**：剪枝器从解析树枚举可删单元（整个 proof 块、assert-by 体、match 分支），先试大块再细化。

### 3. `reduce-transform-alternation`
- **id**：`reduce-transform-alternation`
- **名称与出处**：C-Reduce（J. Regehr, Y. Chen, P. Cuoq, E. Eide, C. Ellison, X. Yang, "Test-Case Reduction for C Compiler Bugs", PLDI 2012）；Vulcan（Z. Xu 等, "Pushing the Limit of 1-Minimality of Language-Agnostic Program Reduction", OOPSLA 2023）。
- **本质**：删除到 1-minimal 之后，用领域相关的变换（内联、提取、替换、改写，本身不一定变小）打破局部极小，再继续删除；多个 pass 循环到整体不动点。
- **判定标准**：
  - 完全对应：存在非删除型变换 pass，与删除 pass 交替循环；变换的目的是创造新的删除机会；整体循环到不动点或预算耗尽。
  - 变体：删除停止后只做一轮变换再删一轮；变换由 LLM 完成、删除由确定性剪枝器完成的两阶段组合。
  - 部分对应：只新增一个非删除变换，没有和删除形成循环；或者多个删除 pass 循环但没有变换。
  - 不算：单纯增加删除算子的种类。
- **在本场景中的可能形式**：剪枝器在删除饱和后执行改写算子（提取或内联引理、移动 reveal 位置），再重跑删除。

### 4. `priority-reduction`
- **id**：`priority-reduction`
- **名称与出处**：Pardis（G. Gharachorlu, N. Sumner, "Pardis: Priority Aware Test Case Reduction", FASE 2019）。
- **本质**：不按位置顺序，而按预期收益（被删单元的大小或代价）排列归约尝试，先试收益最大的候选，在同样预算内更快拿到大部分缩减。
- **判定标准**：
  - 完全对应：候选按每个候选的估计收益（大小、rlimit 份额、实例化次数等）进入优先队列，从高到低尝试。
  - 变体：只做粗粒度排序（块按总代价排序，块内顺序不变）；收益估计来自剖析（同时次对应 `profile-guided-optimization`）。
  - 部分对应：只跳过估计收益低于阈值的候选，不排序。
  - 不算：随机打乱顺序；按文件位置排序。
- **在本场景中的可能形式**：剪枝器按每个 assert 或引理调用的估计 rlimit 贡献降序尝试删除。

### 5. `probabilistic-reduction`
- **id**：`probabilistic-reduction`
- **名称与出处**：ProbDD（G. Wang, R. Shen, J. Chen, Y. Xiong, L. Zhang, "Probabilistic Delta Debugging", ESEC/FSE 2021）。
- **本质**：为每个元素维护"必须保留"的概率，选期望收益最大的删除子集，并用每次试验的结果更新这些概率，使后续尝试越来越准。
- **判定标准**：
  - 完全对应：有每个元素（或每类元素）的概率/得分，选候选时使用它，且每次试验结果都回写更新（在线学习）。
  - 变体：概率来自历史任务的统计（跨任务先验，例如某类元素被成功删除的比例）；用简单计数代替贝叶斯更新。
  - 部分对应：只有静态先验排序、不随结果更新（更接近 `priority-reduction`）；或只记录结果而不用于选择。
  - 不算：记录已失败的候选以免重复试验（归 `memoization`）。
- **在本场景中的可能形式**：剪枝器按算子或位置的历史删除成功率选下一批尝试，并用每轮结果更新成功率。

---

## B. 超优化与重写规则

### 6. `superoptimization-search`
- **id**：`superoptimization-search`
- **名称与出处**：Superoptimizer（H. Massalin, "Superoptimizer: A Look at the Smallest Program", ASPLOS 1987）。
- **本质**：不靠固定的变换序列，而是在等价程序空间中搜索代价最低者：枚举或系统搜索候选，用快速测试排除不等价者，再严格确认，输出最优（或已知最好）的程序。
- **判定标准**：
  - 完全对应：以代价（此处为 rlimit）为目标，在由候选改写构成的有界空间中系统搜索（穷举某个邻域或所有组合），候选必须通过正确性检查，最终取代价最低者。
  - 变体：有界穷举（如所有大小不超过 k 的组合）或 beam search；用 LLM 生成候选代替枚举，但仍以"在候选空间中取最低代价"为目标。
  - 部分对应：只做一步贪心改进（归 `hill-climbing`）；只测量代价不搜索。
  - 不算：固定流水线的规则应用。
- **在本场景中的可能形式**：在给定算子集合下系统枚举同一证明的改写组合，以精确 rlimit 选出最便宜且仍通过的版本。

### 7. `stoke-two-phase`
- **id**：`stoke-two-phase`
- **名称与出处**：STOKE（E. Schkufza, R. Sharma, A. Aiken, "Stochastic Superoptimization", ASPLOS 2013）。
- **本质**：代价 = 正确性项 + 性能项。先只优化正确性（给部分正确以分数，从可能错误的起点搜到正确程序），再在保持正确的前提下优化性能。
- **判定标准**：
  - 完全对应：明确的两阶段（先求对、再求快），且第一阶段用分级的正确性代价（失败数、错误数、未证明的义务数等），不是二值的通过/不通过。
  - 变体：单阶段，但代价是"正确性惩罚 + 性能"的加权和；或两阶段但第一阶段只用二值判定。
  - 部分对应：只给部分正确打分（错误数减少算进步），没有第二阶段的成本优化；或 skill 只写了"先对后快"的原则而无分级代价。
  - 不算：只在已正确的证明上降成本（这是普通优化，归 `hill-climbing` 等）。
- **在本场景中的可能形式**：搜索或 agent 先以验证错误数为代价把证明修到通过，再切换到 rlimit 代价做精简。

### 8. `rule-generalization`
- **id**：`rule-generalization`
- **名称与出处**：S. Bansal, A. Aiken, "Automatic Generation of Peephole Superoptimizers", ASPLOS 2006；Souper（R. Sasnauskas 等, "Souper: A Synthesizing Superoptimizer", arXiv 2017）；Hydra（M. Mukherjee, J. Regehr, "Hydra: Generalizing Peephole Optimizations with Program Synthesis", OOPSLA 2024）；LLM 版本 LPG（arXiv 2603.18477，据内部调研）。经典根源：Explanation-Based Generalization（T. Mitchell, R. Keller, S. Kedar-Cabelli, Machine Learning 1986）。
- **本质**：昂贵的搜索（超优化器、LLM）离线找到具体的优化实例，再把它们泛化成带适用前提的确定性改写规则（或规则库），在线以零搜索成本应用到新输入。
- **判定标准**：
  - 完全对应：从搜索找到的具体变换出发，抽象出模式和适用条件，产出可自动执行的规则/算子，并应用到其他输入上（带正确性检查）。
  - 变体：不泛化，只把具体实例存成查找表（Bansal & Aiken / Souper 的缓存式）；泛化由 LLM 而不是程序合成完成；规则是需要少量参数填充的模板。
  - 部分对应：只把搜索发现写成自然语言建议（归 `experience-compression`）；手工新写一个算子，但没有来自搜索结果的依据（归 `peephole-rewrite`）。
  - 不算：直接复用同一任务的旧结果（归 `memoization` / `proof-reuse`）。
- **在本场景中的可能形式**：把 LLM 搜索中反复出现的证明改写抽象成剪枝器的确定性算子（带适用条件），在新任务上无 LLM 运行。

### 9. `equality-saturation`
- **id**：`equality-saturation`
- **名称与出处**：Equality Saturation（R. Tate, M. Stepp, Z. Tatlock, S. Lerner, POPL 2009）；egg（M. Willsey, C. Nandi, Y. R. Wang, O. Flatt, Z. Tatlock, P. Panchekha, POPL 2021）。
- **本质**：不按顺序破坏性地应用改写（避免相位顺序问题），而是让所有改写结果在共享表示（e-graph）中共存直到饱和，最后用代价函数一次性提取最便宜的等价程序。
- **判定标准**：
  - 完全对应：有共享的等价类表示，非破坏地累积多种改写的结果，最后按代价提取。
  - 变体：不用 e-graph，但显式保留多个改写顺序/组合的结果集合（不贪心提交），最后统一按代价挑选，目的明确是绕开改写顺序依赖。
  - 部分对应：只尝试两三种算子顺序取最好；或维护候选池但仍贪心提交。
  - 不算：贪心逐步提交（归 `hill-climbing`）；单纯多种子重复。
- **在本场景中的可能形式**：剪枝器保留各算子应用后的候选集合并组合，最后按实测 rlimit 选最便宜的组合，而不是按固定顺序提交。

### 10. `peephole-rewrite`
- **id**：`peephole-rewrite`
- **名称与出处**：Peephole Optimization（W. M. McKeeman, "Peephole Optimization", CACM 1965）；J. W. Davidson, C. W. Fraser, "The Design and Application of a Retargetable Peephole Optimizer", TOPLAS 1980。
- **本质**：在小的局部窗口中匹配固定模式，替换为等价且更便宜的代码；规则是局部的、语法驱动的、可反复应用的。
- **判定标准**：
  - 完全对应：新增或修改一条"局部模式 → 替换"的改写规则（不是纯删除），自动匹配并应用，作用范围是局部语法片段。
  - 变体：匹配需要少量上下文信息（类型、作用域内变量）；替换后需要验证器确认才保留。
  - 部分对应：规则只是删除（归 `ddmin` / `dead-code-elimination`）；或改写范围是整个函数级的重构。
  - 不算：LLM 自由改写、没有固定模式。
- **在本场景中的可能形式**：剪枝器新增一个局部改写算子，把某种证明写法换成等价但更便宜的写法（如合并或拆开 assert-by）。

---

## C. SMT 与程序验证

### 11. `unsat-core`
- **id**：`unsat-core`
- **名称与出处**：Unsat core 提取（L. Zhang, S. Malik, "Extracting Small Unsatisfiable Cores from Unsatisfiable Boolean Formulas", SAT 2003；A. Cimatti, A. Griggio, R. Sebastiani, "A Simple and Flexible Way of Computing Small Unsatisfiable Cores in SAT Modulo Theories", SAT 2007）。
- **本质**：利用一次成功（unsat）求解中求解器报告的实际被用到的断言子集，把上下文或证明收窄到这个子集（可再最小化）。
- **判定标准**：
  - 完全对应：让求解器（Z3 unsat core、Verus 的已用事实报告）在成功验证后输出用到的断言/事实/公理集合，据此删除或隐藏其余部分，再重验。
  - 变体：core 只用作候选排序或先验，不直接删除；对 core 再做 ddmin（同时次对应 `ddmin`）；用 proof object 或实例化日志而不是 unsat core 得到使用集合。
  - 部分对应：只统计或展示 core，不用它改证明或上下文；用量化实例化计数近似"是否被用到"（更接近 `premise-selection` / `profile-guided-optimization`）。
  - 不算：基于符号相关性的静态筛选（归 `premise-selection`）；按断言分别局部化并改写程序（归 `proof-localization`）。
- **在本场景中的可能形式**：验证通过后取 Z3 core 或 broadcast 使用报告，把未出现的事实/定义自动隐藏或删除，然后复验。

### 12. `premise-selection`
- **id**：`premise-selection`
- **名称与出处**：MePo（J. Meng, L. C. Paulson, "Lightweight Relevance Filtering for Machine-Generated Resolution Problems", Journal of Applied Logic 2009）；SInE（K. Hoder, A. Voronkov, "Sine Qua Non for Large Theory Reasoning", CADE 2011）；SMT 查询层的上下文裁剪 Shake（Y. Zhou, B. Parno, M. Heule 等, "Context Pruning for More Robust SMT-based Program Verification"；会议与年份不确定，可能是 FMCAD 2024）。
- **本质**：调用证明器之前，按与目标的相关性（共享符号、依赖可达、排名）从大量可用事实/定义中只选一小部分交给证明器，减小搜索空间。
- **判定标准**：
  - 完全对应：有相关性度量（符号重叠、定义依赖可达、学习打分等）对事实/定义排序或筛选，并把未选中的排除出求解上下文（hide、不 broadcast、不 import、裁剪查询）。
  - 变体：相关性度量来自运行时信息（如求解统计）而不是纯语法；筛选结果作为建议交给 agent 而不是自动执行；在 SMT 查询层而不是源码层做。
  - 部分对应：减少上下文但没有相关性排序（例如一刀切关掉所有 broadcast）；只排序不排除。
  - 不算：依据一次成功证明的 core（归 `unsat-core`）；按每个断言局部化（归 `proof-localization`）。
- **在本场景中的可能形式**：剪枝器或验证层按与目标的相关性给 spec 函数、broadcast 组排名，只让排名靠前的可见。

### 13. `learn-from-minimized-proofs`
- **id**：`learn-from-minimized-proofs`
- **名称与出处**：MaSh（D. Kühlwein, J. C. Blanchette, C. Kaliszyk, J. Urban, "MaSh: Machine Learning for Sledgehammer", ITP 2013）；MaLARea（J. Urban, G. Sutcliffe, P. Pudlák, J. Vyskočil, "MaLARea SG1: Machine Learner for Automated Reasoning with Semantic Guidance", IJCAR 2008）。
- **本质**：学习（前提选择、策略、示例）用的信号来自最小化后的证明（只含真正需要的事实/步骤），而不是原始的冗余证明，因为最小化证明是更干净的标签；证明、最小化、学习、再证明形成循环。
- **判定标准**：
  - 完全对应：有明确的步骤先最小化（剪枝）已有证明，再把最小化结果用作学习材料（agent 的示例、skill、检索库、训练数据，或前提选择器的标签），而且用的是最小化版而非原版。
  - 变体：以"原证明与最小化证明的差"（哪些被删掉了）作为学习信号；最小化是部分的（只删一类元素）。
  - 部分对应：用了证明示例但没有经过最小化；或做了最小化但结果只用于报告，不用于学习。
  - 不算：只用最终正确/错误标签学习。
- **在本场景中的可能形式**：把剪枝器输出的精简证明（而不是人写原证明）放进求解 agent 的示例、skill 或检索库。

### 14. `trigger-selection`
- **id**：`trigger-selection`
- **名称与出处**：E-matching 与触发器（D. Detlefs, G. Nelson, J. B. Saxe, "Simplify: A Theorem Prover for Program Checking", JACM 2005；L. de Moura, N. Bjørner, "Efficient E-Matching for SMT Solvers", CADE 2007）；K. R. M. Leino, C. Pit-Claudel, "Trigger Selection Strategies to Stabilize Program Verifiers", CAV 2016。
- **本质**：量化公式何时被实例化由触发模式控制；通过选择、收窄或放宽触发模式控制实例化数量，在完备性（能否证出）与代价/稳定性（匹配循环、实例爆炸）之间取舍。
- **判定标准**：
  - 完全对应：改动修改了量化式的触发模式（添加/替换 `#[trigger]`、`#![trigger ...]`，或改自动触发选择策略），目的或效果是改变实例化行为。
  - 变体：不直接改触发器，而是改量化式的形状来改变自动选出的触发器（如引入中间 spec 函数作触发项）；在验证器里改触发器选择启发式。
  - 部分对应：只检测或报告匹配循环/高实例化量化式而不改触发；skill 只提醒"注意触发器"而无具体操作。
  - 不算：用显式调用取代自动实例化（归 `explicit-instantiation`）；隐藏整个定义（归 `opaque-reveal`）。
- **在本场景中的可能形式**：剪枝器或 agent 收窄 forall 的触发项，或验证层改变默认触发选择以减少实例化。

### 15. `explicit-instantiation`
- **id**：`explicit-instantiation`
- **名称与出处**：用显式实例代替自动量化实例化，即调节自动化程度。M. Moskal, "Programming with Triggers", SMT Workshop 2009；Verus 的 broadcast 机制（A. Lattuada 等, "Verus: A Practical Foundation for Systems Verification", SOSP 2024）；C. Bai, C. Hawblitzel, A. Lattuada, "Tunable Automation in Automated Program Verification", FMCAD 2026，arXiv 2512.03926（据内部调研）。
- **本质**：把全局或自动可用的量化事实（broadcast、自动触发的引理）改为在需要处手动给出具体实例（带具体参数调用引理），去掉无用的实例化；以较低的自动化程度换取更小、更稳定的查询。
- **判定标准**：
  - 完全对应：同时有（a）移除或收窄自动可用的量化事实（删 broadcast use、缩小 broadcast 组、去掉自动触发）和（b）在用到的地方插入显式实例（带具体参数的引理调用或实例化的 assert）。
  - 变体：只做（b），为后续由别的机制做（a）铺路；或反方向调节（把大量重复的显式调用改成局部作用域的 broadcast），仍属于调节自动化程度。
  - 部分对应：只做（a）不补实例（这是上下文裁剪，次对应 `premise-selection`）；skill 只笼统建议"少用 broadcast"。
  - 不算：改触发模式（归 `trigger-selection`）。
- **在本场景中的可能形式**：把 `broadcast use` 换成在具体位置调用对应引理并传入作用域内的变量。

### 16. `proof-localization`
- **id**：`proof-localization`
- **名称与出处**：Axolocl（A. Gopinathan, D. Spiliopoulos, V. Goyal, P. Müller, I. Sergey, "Accelerating Automated Program Verifiers by Automatic Proof Localization", CAV 2025；作者名单据内部调研）。
- **本质**：从一次成功验证中为每个断言（或每个证明义务）提取它真正依赖的公理/事实（proof essence），再做语义保持的源到源改写，使每个断言只在自己的局部上下文中被检查。
- **判定标准**：
  - 完全对应：粒度是单个断言/义务；依赖集合来自成功的验证（core、实例化日志）；输出是改写后的程序/证明，使后续验证对每个断言只暴露它的依赖。
  - 变体：粒度是 assert-by 块或证明块而不是单个断言；依赖集合靠试验得到（逐个隐藏后验证），不是从日志提取；在源码层用局部 reveal 实现。
  - 部分对应：整个函数共用一个依赖集合（归 `unsat-core`）；只做局部化分析而不改写。
  - 不算：静态相关性筛选（归 `premise-selection`）。
- **在本场景中的可能形式**：在函数范围隐藏定义，只在需要它的 assert / 证明块内局部 reveal，依据来自成功验证的使用信息。

### 17. `opaque-reveal`
- **id**：`opaque-reveal`
- **名称与出处**：Opaque 函数与 reveal（C. Hawblitzel 等, "IronFleet: Proving Practical Distributed Systems Correct", SOSP 2015；Dafny 的 `{:opaque}` / `reveal` / `hide`，K. R. M. Leino, "Dafny: An Automatic Program Verifier for Functional Correctness", LPAR 2010）。
- **本质**：让定义默认对求解器不可见（当作未解释符号），只在显式 reveal 的作用域内展开，从而控制定义展开带来的上下文和实例化。
- **判定标准**：
  - 完全对应：改动使某些定义在某个作用域对求解器不透明（hide、opaque、closed、降低 fuel），并在需要时于更小的作用域显式 reveal。
  - 变体：用 fuel / 展开深度限制代替二值的 opaque；在验证器层默认 opaque、按需 reveal；自动搜索该隐藏哪些（同时次对应 `premise-selection` 或 `counterexample-guided`）。
  - 部分对应：只增加 reveal 来修复失败，没有减少可见性的意图；skill 只解释 reveal 的语义。
  - 不算：删除对定义的使用；改触发器。
- **在本场景中的可能形式**：在证明函数开头 `hide(f)`，在少数需要处局部 `reveal(f)`，或调低递归函数的 fuel。

### 18. `vc-splitting`
- **id**：`vc-splitting`
- **名称与出处**：VC splitting（Boogie 的 `/vcsSplitOnEveryAssert` 与 `{:split_here}`；K. R. M. Leino, M. Moskal, W. Schulte, "Verification Condition Splitting"，Microsoft Research 技术报告 2008，不确定）；Verus `#[verifier::spinoff_prover]`。
- **本质**：把一个大的验证条件拆成多个独立的小查询（各自上下文更小或用独立的求解器实例），降低单个查询的搜索难度和相互干扰。
- **判定标准**：
  - 完全对应：原来在同一查询中的证明义务被分成独立求解的查询（spinoff_prover、按断言拆、按分支拆），证明的逻辑内容不变。
  - 变体：把一部分证明移入单独的函数/引理从而形成独立查询（同时对应 `lemma-extraction`）；自动按启发式选择拆分点。
  - 部分对应：只是减少单个查询的内容（归剪枝类条目）；只是把查询并行发送（加速而不是拆分）。
  - 不算：在同一查询内加中间断言作为 cut。
- **在本场景中的可能形式**：给证明函数或引理加 spinoff_prover，或在验证层按断言把一个函数的 VC 拆成多个查询。

### 19. `stability-testing`
- **id**：`stability-testing`
- **名称与出处**：Mariposa（Y. Zhou, J. Bosamiya, Y. Takashima, J. Li, M. Heule, B. Parno, "Mariposa: Measuring SMT Instability in Automated Program Verification", FMCAD 2023）。
- **本质**：证明是否稳健要在语义保持的扰动（随机种子、断言重排、符号重命名）下多次检查；只有在扰动集上都成功（或成功率达标）才算稳定，并据此度量、拒绝不稳定的结果。
- **判定标准**：
  - 完全对应：对候选或结果在多种语义保持的扰动下验证（至少有不同种子，最好还有重排/重命名），用通过率或代价分布作接受或报告的判据。
  - 变体：只用多种子，不做重排/重命名；用多次运行代价的最大值或中位数作为稳健代价。
  - 部分对应：只重跑一次确认；只报告不稳定，不影响接受决定。
  - 不算：为了加速而并行跑多个种子取最快（归 `speculative-parallel-execution`）。
- **在本场景中的可能形式**：剪枝器接受一次删除前要求它在多个 Z3 种子或打乱顺序下都通过且代价不升。

### 20. `incremental-solving`
- **id**：`incremental-solving`
- **名称与出处**：增量求解（N. Eén, N. Sörensson, "Temporal Induction by Incremental SAT Solving", BMC 2003；SMT-LIB 2.0 的 push/pop，C. Barrett, A. Stump, C. Tinelli, "The SMT-LIB Standard: Version 2.0", 2010）。
- **本质**：在一系列相关查询之间保留求解器的状态（已断言的公共上下文、学到的子句），只增减差异部分（push/pop、assumptions），不必每次从零重建。
- **判定标准**：
  - 完全对应：求解器进程及其逻辑状态在多个查询间复用，公共前缀只发送一次，每个查询用 push/pop 或 assumption 加入和撤除差异部分。
  - 变体：按上下文内容（例如上下文命令的哈希或多重集）为键保留多个常驻求解器实例，命中时只发送查询；用 check-sat-assuming 代替 push/pop。
  - 部分对应：复用求解器进程但每次 reset 状态（这是 `resident-process`）。
  - 不算：缓存查询结果（归 `memoization` / `incremental-recomputation`）。
- **在本场景中的可能形式**：验证加速层让 Z3 常驻并保留公共上下文，后续调用只 push 新查询，pop 后继续复用。

### 21. `incremental-recomputation`
- **id**：`incremental-recomputation`
- **名称与出处**：细粒度验证结果缓存与增量计算（K. R. M. Leino, V. Wüstholz, "Fine-Grained Caching of Verification Results", CAV 2015；A. Demers, T. Reps, T. Teitelbaum, "Incremental Evaluation for Attribute Grammars with Application to Syntax-Directed Editors", POPL 1981；A. Mokhov, N. Mitchell, S. Peyton Jones, "Build Systems à la Carte", ICFP 2018；工程实践：rustc 增量编译、salsa）。
- **本质**：记录计算单元及其依赖，以单元和依赖内容的校验和为键；输入改变时只重算受影响的单元，其余复用旧结果。
- **判定标准**：
  - 完全对应：缓存键包含被检查单元本身和它的全部依赖（被调用函数的规格、上下文定义）的规范化摘要；修改后只重新验证/编译键变化了的单元；有明确的失效规则。
  - 变体：只缓存正面结果（只重放通过/unsat），失败一律重算；依赖跟踪是粗粒度的（按模块或文件）。
  - 部分对应：以整份输入为键的整体缓存（归 `memoization`）；只估算命中率而没有接入。
  - 不算：复用求解器状态（归 `incremental-solving`）；进程常驻（归 `resident-process`）。
- **在本场景中的可能形式**：验证层对每个函数用"自身 + 依赖上下文"的规范化哈希缓存验证结果，只重验受修改影响的函数。

---

## D. 定理证明方法

### 22. `lemma-extraction`
- **id**：`lemma-extraction`
- **名称与出处**：模块化证明分解 / 引理提取（C. A. R. Hoare, "Procedures and Parameters: An Axiomatic Approach", 1971，基于过程规格的模块化推理；I. Whiteside, D. Aspinall, L. Dixon, G. Grov, "Towards Formal Proof Script Refactoring", CICM 2011）；编译器中的 outlining / procedural abstraction（C. W. Fraser, E. W. Myers, A. L. Wendt, "Analyzing and Compressing Assembly Code", SIGPLAN Symposium on Compiler Construction 1984）。
- **本质**：把一段证明移进独立的引理，以尽量窄的 requires/ensures 作接口；调用者只使用引理的契约，引理体在只含其前提的上下文中单独验证。
- **判定标准**：
  - 完全对应：新建引理（proof fn）承载原来内联的证明片段，引理有显式的前置/后置条件，原处改为调用该引理，且前置条件比原上下文窄（只带需要的事实）。
  - 变体：前置条件直接照搬原上下文（没有收窄）；把多处重复的证明片段合成一个引理（同时次对应 `cse`）；自动化的提取算子（例如 requires 取路径条件，再对 requires 做删除最小化）。
  - 部分对应：只调用已存在的引理（归 `proof-reuse` 或 `explicit-instantiation`）；只把片段包进 assert-by（仍在同一查询中）。
  - 不算：只加 spinoff 而不移动代码（归 `vc-splitting`）。
- **在本场景中的可能形式**：把某个分支或某类情况的证明提取成带窄 requires 的独立引理，在原处调用。

### 23. `inlining`
- **id**：`inlining`
- **名称与出处**：内联展开（R. W. Scheifler, "An Analysis of Inline Substitution for a Structured Programming Language", CACM 1977；F. E. Allen, J. Cocke, "A Catalogue of Optimizing Transformations", 1972）。
- **本质**：用被调用者的体替换调用点，使调用者上下文中可以针对具体参数进一步化简或删除，代价是调用点变大。
- **判定标准**：
  - 完全对应：把引理调用或辅助函数调用替换为（实例化后的）证明体或定义体，目的是让后续删除/化简成为可能，或去掉调用带来的开销。
  - 变体：只展开一层；对 spec 函数做局部展开（显式写出展开后的等式）。
  - 部分对应：把证明片段复制到多处，但不删原引理，也没有后续化简。
  - 不算：reveal 定义（归 `opaque-reveal`），除非显式写出了展开后的内容。
- **在本场景中的可能形式**：剪枝器把只被调用一次的小引理内联到调用处，再尝试删除其中多余的步骤。

### 24. `case-splitting`
- **id**：`case-splitting`
- **名称与出处**：情况分析。DPLL 的拆分规则（M. Davis, G. Logemann, D. Loveland, "A Machine Program for Theorem-Proving", CACM 1962）；LCF 风格的 cases tactic（M. Gordon, R. Milner, C. Wadsworth, "Edinburgh LCF", LNCS 78, 1979）。
- **本质**：按某个判别式（枚举构造子、布尔条件、步骤类型）显式分情况，每种情况在带有该情况假设的更窄上下文中证明，求解器不必自己做全局情况分析。
- **判定标准**：
  - 完全对应：加入显式的分情况结构（按判别式 match / if），每个分支给出（或调用）针对该情况的证明。
  - 变体：assert 一个析取式，再分别用 assert-by 处理各情况；分情况与引理提取结合（每种情况一个引理，同时对应 `lemma-extraction`）。
  - 部分对应：只加入分支结构，各分支体相同；删除分支（归 `ddmin`）。
  - 不算：程序执行逻辑中的分支（不是证明结构）。
- **在本场景中的可能形式**：把对整个转移关系的证明改写为对步骤种类的 match，每个分支只处理一类步骤。

### 25. `proof-reuse`
- **id**：`proof-reuse`
- **名称与出处**：证明复用与修复（B. Beckert, V. Klebanov, "Proof Reuse for Deductive Program Verification", SEFM 2004；T. Ringer, K. Palmskog, I. Sergey, M. Gligoric, Z. Tatlock, "QED at Large: A Survey of Engineering of Formally Verified Software", Foundations and Trends in Programming Languages 2019）。
- **本质**：面对新的或修改过的证明目标，复用已有证明（旧版本的证明、相似目标的证明、已证引理），只修补差异部分，而不是从零重证。
- **判定标准**：
  - 完全对应：机制会定位与当前目标对应或相似的已有证明，把它（或它的结构）迁移到当前目标，再修补。
  - 变体：复用的是已有引理库（提示或强制先用文件和库中已有的引理）；复用其他版本的证明并做适配修复。
  - 部分对应：只把相似证明展示给 agent 参考（主归 `retrieval-augmented-examples`）；缓存同一目标的结果（归 `memoization`）。
  - 不算：重复运行同一个证明。
- **在本场景中的可能形式**：agent skill 要求先搜索并调用已有引理；剪枝器从相似函数的已精简证明出发初始化搜索。

### 26. `tactic-learning`
- **id**：`tactic-learning`
- **名称与出处**：从证明语料学习策略（T. Gauthier, C. Kaliszyk, J. Urban, "TacticToe: Learning to Reason with HOL4 Tactics", LPAR 2017；L. Blaauwbroek, J. Urban, H. Geuvers, "The Tactician", CICM 2020）；近期 TacMiner、LLM2Ltac（据内部调研）。
- **本质**：从已有的成功证明中挖掘可复用的证明步骤序列/策略，做成可执行的自动化（tactic、宏、工具、脚本），在新目标上自动尝试。
- **判定标准**：
  - 完全对应：有从证明语料（多个成功证明）中提取重复模式的过程，产物是可执行的证明生成/补全程序，在新目标上被自动调用。
  - 变体：产物是参数化的证明模板，由 agent 或工具填充；挖掘由 LLM 完成。
  - 部分对应：手写一个可执行的证明工具，但没有语料挖掘的依据；挖掘结果只写成文字。
  - 不算：降成本的改写规则（归 `rule-generalization`）。
- **在本场景中的可能形式**：从精简证明库中挖掘常见证明骨架，写成 agent 可调用的生成工具。

### 27. `proof-planning`
- **id**：`proof-planning`
- **名称与出处**：Proof Planning（A. Bundy, "The Use of Explicit Plans to Guide Inductive Proofs", CADE 1988）。
- **本质**：对一类目标使用高层证明计划（方法 = 适用条件 + 子目标结构），先定证明骨架再填细节；计划可以跨问题复用。
- **判定标准**：
  - 完全对应：针对某类目标（按目标形状识别）给出显式的证明骨架/步骤计划，带适用条件，并有"选计划、展开成子目标、逐个填充"的流程。
  - 变体：骨架以 skill 文本或模板给出，由 agent 判断是否适用；有骨架但没有显式的适用条件。
  - 部分对应：只有通用建议（"先写骨架"），没有针对目标类别的具体结构。
  - 不算：复制某个具体证明（归 `proof-reuse` / `retrieval-augmented-examples`）。
- **在本场景中的可能形式**：在 skill 中为某类时序或不变式证明给出标准骨架（需要哪些引理、按什么顺序），并说明何时适用。

---

## E. 编译器与系统优化

### 28. `dead-code-elimination`
- **id**：`dead-code-elimination`
- **名称与出处**：死代码消除（A. V. Aho, M. S. Lam, R. Sethi, J. D. Ullman, Compilers: Principles, Techniques, and Tools, 2nd ed., 2006；R. Cytron 等, "Efficiently Computing Static Single Assignment Form and the Control Dependence Graph", TOPLAS 1991）。
- **本质**：依据分析（活跃性、无副作用、不可达、未被引用）确定某段代码对结果没有影响，直接删除，不需要逐个试验。
- **判定标准**：
  - 完全对应：删除决定来自静态或结构分析（未被引用的引理、未使用的 ghost 变量或 let 绑定、不可达分支、重复的导入），不需要对每个删除调用验证器试验。
  - 变体：分析是保守的启发式，删除后整体用验证器确认一次（但不逐个试验）。
  - 部分对应：分析只用来给删除候选排序（归 `priority-reduction`）。
  - 不算：基于试验的删除（归 `ddmin`）；基于求解器 core 的删除（归 `unsat-core`）。
- **在本场景中的可能形式**：剪枝器先静态删去未被调用的辅助引理、未使用的绑定和重复导入，再进入试验式删除。

### 29. `cse`
- **id**：`cse`
- **名称与出处**：公共子表达式消除（J. Cocke, "Global Common Subexpression Elimination", Proceedings of a Symposium on Compiler Optimization, SIGPLAN Notices 1970）。
- **本质**：同一个表达式或计算在多处重复出现时，只计算一次并复用结果。
- **判定标准**：
  - 完全对应：识别出重复的表达式、证明事实或编码片段，改为只计算一次（let 绑定、一次 assert 后复用、共享的中间结果），并删除重复处。
  - 变体：在同一次验证调用内，把多个查询共有的上下文只编码一次；把多处重复证明合成一个引理（与 `lemma-extraction` 并列）。
  - 部分对应：只检测重复，不消除。
  - 不算：跨调用缓存结果（归 `memoization`）；跨调用复用求解器状态（归 `incremental-solving`）。
- **在本场景中的可能形式**：把多次出现的同一 spec 表达式绑定为 let，或 assert 一次后在多处使用。

### 30. `strength-reduction`
- **id**：`strength-reduction`
- **名称与出处**：强度削减（F. E. Allen, J. Cocke, K. Kennedy, "Reduction of Operator Strength", in Program Flow Analysis: Theory and Applications, 1981；K. D. Cooper, L. T. Simpson, C. A. Vick, "Operator Strength Reduction", TOPLAS 2001）；系统中的快速路径（B. Lampson, "Hints for Computer System Design", SOSP 1983，"处理好常见情况"）。
- **本质**：用在当前条件下等价但更便宜的操作替换昂贵操作。系统版本（fast path）：为常见情况提供结果完全相同的廉价路径，不满足条件时回退到通用路径。
- **判定标准**：
  - 完全对应：把昂贵的证明步骤或计算替换为在给定条件下等价、更便宜的形式（通用推理换成专用引理或专用求解模式；通用数据结构/哈希换成更快的等价实现；在通用检查前加一个精确的廉价判定并回退），结果不变。
  - 变体：廉价路径只覆盖部分输入，其余回退；skill 指导 agent 在特定情形用更便宜的证明手段代替昂贵手段。
  - 部分对应：只把昂贵步骤隔离到独立查询（归 `vc-splitting`）；用可能改变结果的近似代替精确操作（归 `evaluation-cascade` 的快筛阶段）。
  - 不算：删除（归删除类条目）；缓存（归 `memoization`）。
- **在本场景中的可能形式**：把依赖非线性或量化推理的步骤换成调用专用引理，或在验证层为常见输入加精确的短路判定。

### 31. `memoization`
- **id**：`memoization`
- **名称与出处**：Memoization（D. Michie, "'Memo' Functions and Machine Learning", Nature 1968）；构建缓存（ccache、Bazel 远程缓存，工程实践）。
- **本质**：对纯（确定性）计算，以完整输入（或规范化后的输入）为键缓存输出，再次遇到相同输入时直接返回缓存结果。
- **判定标准**：
  - 完全对应：缓存一个确定性子计算的结果，键覆盖所有影响结果的输入（精确文本、哈希、或保证不变的对象身份），命中时跳过计算，并有理由说明键是完整的。
  - 变体：键是规范化后的输入（去空白、统一命名）；缓存跨进程或持久化；也缓存负结果（失败候选）以免重试。
  - 部分对应：键不覆盖全部输入（可能返回错误结果，需要另行复核）；只记录不复用。
  - 不算：带依赖跟踪和失效的增量方案（归 `incremental-recomputation`）；保留进程（归 `resident-process`）。
- **在本场景中的可能形式**：剪枝器缓存"候选证明文本 → 验证结果和 rlimit"；验证层缓存纯子检查的结果或不可变输入上的索引。

### 32. `program-slicing`
- **id**：`program-slicing`
- **名称与出处**：Program Slicing（M. Weiser, "Program Slicing", ICSE 1981；IEEE TSE 1984）。
- **本质**：针对一个切片准则（某个语句、变量、目标函数），通过依赖分析求出可能影响它的程序部分，只保留或只处理这部分。
- **判定标准**：
  - 完全对应：有依赖分析（调用图、定义-使用、类型/符号依赖），从目标出发求依赖闭包，只把闭包内的程序送去编译、检查、展示或编辑。
  - 变体：依赖闭包是粗粒度的（按模块或文件）；切片用于给 agent 展示相关代码，而不是用于验证。
  - 部分对应：按文本搜索或名字匹配挑选相关代码，没有依赖闭包。
  - 不算：对交给求解器的事实集合做相关性筛选（归 `premise-selection`）；切片作用的是程序和编译单元。
- **在本场景中的可能形式**：验证单个函数时只编译它的依赖锥；给 agent 提供只含目标函数依赖的代码切片。

### 33. `speculative-parallel-execution`
- **id**：`speculative-parallel-execution`
- **名称与出处**：推测执行（B. Lampson, "Lazy and Speculative Execution in Computer Systems", OPODIS 2006，会议不确定；R. M. Tomasulo, "An Efficient Algorithm for Exploiting Multiple Arithmetic Units", IBM Journal of R&D 1967）；算法组合 / 竞速（B. A. Huberman, R. M. Lukose, T. Hogg, "An Economics Approach to Hard Computational Problems", Science 1997；C. P. Gomes, B. Selman, "Algorithm Portfolios", Artificial Intelligence 2001）。
- **本质**：在尚不确定是否需要时提前（并行）执行可能用到的工作，需要时直接用，不需要时丢弃；组合（portfolio）版本：并行运行多个不同配置，取最先或最好的结果。
- **判定标准**：
  - 完全对应：在前序结果未定时启动后续工作或备选工作（与当前工作重叠），最终根据结果采用或丢弃，正确性不受影响。
  - 变体：并行竞速多个种子、配置或策略，取最先成功者（portfolio）；把独立阶段流水线化。
  - 部分对应：单纯并行执行彼此独立的任务（如并行评估多个候选），没有推测成分；预先启动进程（归 `resident-process`）。
  - 不算：缓存。
- **在本场景中的可能形式**：在 SMT 求解期间并行跑后续编译阶段，验证失败则丢弃；或同时跑多个种子取第一个成功的。

### 34. `profile-guided-optimization`
- **id**：`profile-guided-optimization`
- **名称与出处**：Profile-Guided Optimization（K. Pettis, R. C. Hansen, "Profile Guided Code Positioning", PLDI 1990；P. P. Chang, S. A. Mahlke, W. W. Hwu, "Using Profile Information to Assist Classic Code Optimizations", Software: Practice and Experience 1991）；Amdahl 定律（G. Amdahl, AFIPS 1967）。
- **本质**：在有代表性的负载上测量代价分布（哪里耗时、耗资源），用剖析数据决定优化什么、在哪里优化、优化多激进。
- **判定标准**：
  - 完全对应：机制先收集真实代价剖析（每函数/每断言 rlimit、量化实例化计数、调用耗时分解等），再用剖析结果自动选择优化目标或参数。
  - 变体：剖析是离线一次性分析，结论硬编码为优先级或开关；剖析结果交给 agent 指导修改。
  - 部分对应：只增加剖析或计时日志，没有用于决策。
  - 不算：按静态大小排序（归 `priority-reduction`）。
- **在本场景中的可能形式**：剪枝器先用 Z3 统计找出最贵的断言或量化式，再把算子集中用在那里；验证层按耗时分解决定优化哪一阶段。

### 35. `resident-process`
- **id**：`resident-process`
- **名称与出处**：常驻工作进程 / 服务化（Bazel persistent workers、Language Server Protocol、AFL fork server、Apache prefork、Android zygote；工程惯例，没有单一的经典论文）。
- **本质**：把昂贵的启动和初始化（创建进程、加载标准库、建索引）摊销到多次请求上：进程常驻或从已初始化的父进程 fork / 预热，每个请求只做增量工作。
- **判定标准**：
  - 完全对应：原来每次调用都要启动和初始化的组件改为常驻服务，或从已初始化的父进程 fork，请求通过协议传入，结果与原方式一致。
  - 变体：预先启动备用进程（prefork、预热池）；常驻但每次重置状态。
  - 部分对应：只缓存启动所需的文件或数据（归 `memoization`）；只改进常驻进程的通信协议（如用结束标记代替超时），未改变常驻本身。
  - 不算：保留求解器的逻辑状态（归 `incremental-solving`；常驻是它的前提，不是它的本质）。
- **在本场景中的可能形式**：让 Verus 前端或 Z3 以服务进程常驻，通过请求-响应协议接收验证请求。

---

## F. 搜索与学习

### 36. `hill-climbing`
- **id**：`hill-climbing`
- **名称与出处**：爬山 / 贪心局部搜索（S. Russell, P. Norvig, Artificial Intelligence: A Modern Approach；H. H. Hoos, T. Stützle, Stochastic Local Search: Foundations and Applications, 2004）。
- **本质**：从当前解出发评估邻域中的候选，只接受使目标改进（可设最小改进阈值）的移动，重复直到没有改进。
- **判定标准**：
  - 完全对应：有当前最好解，迭代生成邻域候选，用真实目标（如精确 rlimit）评估，只接受改进的候选并以它为新起点。
  - 变体：一轮内并行评估多个单步移动，再把互不冲突的改进组合起来（批量贪心）；first-improvement 与 best-improvement 互换；带随机重启。
  - 部分对应：只做一步、不迭代；接受标准不是目标值（例如只看是否通过）。
  - 不算：按概率接受更差解（归 `simulated-annealing-mcmc`）。
- **在本场景中的可能形式**：剪枝器每轮并行试所有单个算子应用，组合改进项，代价下降超过阈值才提交，直到没有改进。

### 37. `simulated-annealing-mcmc`
- **id**：`simulated-annealing-mcmc`
- **名称与出处**：模拟退火（S. Kirkpatrick, C. D. Gelatt, M. P. Vecchi, "Optimization by Simulated Annealing", Science 1983）；Metropolis 采样（N. Metropolis 等, Journal of Chemical Physics 1953）；STOKE 中的 MCMC 搜索。
- **本质**：以与代价差和温度相关的概率接受更差的候选，以跳出局部最优；温度随时间下降。
- **判定标准**：
  - 完全对应：接受规则是概率性的，允许接受代价更高（或暂时不通过）的候选，接受概率随代价差变化，且（SA）有降温计划。
  - 变体：固定温度的 Metropolis（无降温）；确定性的"允许暂时变差"规则（threshold accepting、late acceptance，或允许一步代价上升以换取后续下降）。
  - 部分对应：只是随机重启或随机顺序；用多样性档案保留次优解（归 `quality-diversity`）。
  - 不算：严格只接受改进。
- **在本场景中的可能形式**：剪枝器偶尔接受一个使 rlimit 略升的改写，以打开后续的删除机会。

### 38. `quality-diversity`
- **id**：`quality-diversity`
- **名称与出处**：MAP-Elites（J.-B. Mouret, J. Clune, "Illuminating Search Spaces by Mapping Elites", arXiv 2015）；岛屿模型遗传算法（D. Whitley, S. Rana, R. Heckendorn, "The Island Model Genetic Algorithm: On Separability, Population Size and Convergence", Journal of Computing and Information Technology 1999，期刊与年份不确定）；多目标 Pareto 选择（K. Deb 等, "A Fast and Elitist Multiobjective Genetic Algorithm: NSGA-II", IEEE TEC 2002）。
- **本质**：不只保留单一最优解，而是按行为特征或多个目标维持多样的精英集合（分格档案、隔离子种群加偶尔迁移、Pareto 前沿），防止过早收敛，并为后续组合提供素材。
- **判定标准**：
  - 完全对应：有按描述子分格的档案（每格保留最好者）、或隔离岛加迁移、或 Pareto 前沿选择，并用它选择下一代的父本。
  - 变体：按任务类别或目标各保留一份最好版本，再从中选父本；多目标加权求和但仍保留各单目标的最好者。
  - 部分对应：只保留 top-k（没有多样性维度）；记录多个候选但不用于选择。
  - 不算：多个独立运行后取最好（归 `speculative-parallel-execution` 的 portfolio）。
- **在本场景中的可能形式**：元搜索为不同任务类别或不同目标（成本、通过率、token）各保留最好版本，并从前沿中选改进的起点。

### 39. `llm-guided-evolution`
- **id**：`llm-guided-evolution`
- **名称与出处**：遗传编程（J. R. Koza, Genetic Programming, MIT Press 1992）；LLM 驱动的程序演化 FunSearch（B. Romera-Paredes 等, "Mathematical Discoveries from Program Search with Large Language Models", Nature 2024）、AlphaEvolve（A. Novikov 等, Google DeepMind 2025，arXiv 2506.13131）。
- **本质**：维护候选程序的种群，用变异/交叉算子（LLM 作为语义感知的变异算子）产生子代，由自动评估器打分并选择，迭代多代。
- **判定标准**：
  - 完全对应：有种群或档案、生成子代的算子（含 LLM 改写）、自动评估器、基于评分的选择，并循环多代。
  - 变体：种群为 1 的 (1+λ) 演化（每代 LLM 生成多个子代，保留最好者）；评估器是验证器加代价。
  - 部分对应：LLM 一次生成多个候选取最好（没有迭代）；迭代但没有选择压力。
  - 不算：确定性规则的局部搜索（归 `hill-climbing` 等）。
- **在本场景中的可能形式**：以 LLM 改写证明或剪枝器代码作为变异，按验证结果和精确 rlimit 选择，多代迭代。

### 40. `evaluation-cascade`
- **id**：`evaluation-cascade`
- **名称与出处**：级联评测（P. Viola, M. Jones, "Rapid Object Detection Using a Boosted Cascade of Simple Features", CVPR 2001；STOKE 先用测试用例快筛再做形式验证；AlphaEvolve 的 evaluation cascade）。
- **本质**：评估阶段按代价递增排列，便宜但不完全可靠的阶段先淘汰大部分候选，只有通过的少数进入昂贵而可靠的阶段；最终判定只由可靠阶段给出。
- **判定标准**：
  - 完全对应：至少两个阶段；前一阶段更便宜但可能不精确（近似验证器、较小的 rlimit 上限、单函数检查、学习的预测器）；后一阶段是可信判定；候选必须通过前阶段才进入后阶段。
  - 变体：前阶段是学习或统计的代价预测器（surrogate）；按置信度动态跳过某些阶段；两级门禁（先同类小集合，再全局集合）。
  - 部分对应：只有单一阶段但变便宜（归 `strength-reduction` 或别的加速条目）；快筛结果被直接当作最终结果（缺少可信复核）。
  - 不算：结果完全相同的快速路径（归 `strength-reduction`）。
- **在本场景中的可能形式**：候选先用加速或裁剪后的验证、或较低的 rlimit 上限快筛，通过者再由原版 Verus 全量复验。

### 41. `branch-and-bound`
- **id**：`branch-and-bound`
- **名称与出处**：分支定界（A. H. Land, A. G. Doig, "An Automatic Method of Solving Discrete Programming Problems", Econometrica 1960）。
- **本质**：搜索中维护当前最好解的代价作为界，任何候选一旦能确定（或其下界表明）不可能优于这个界，就立即剪掉或中止。
- **判定标准**：
  - 完全对应：用当前最好代价作上界，评估候选时一旦超过就立即中止或不再展开（如把 rlimit 上限设为当前最好成本），并且不会因此丢掉更优的解。
  - 变体：界带松弛系数（如最好代价乘以 1.1）；对子空间用乐观下界估计决定是否展开。
  - 部分对应：固定的超时或 rlimit 上限，与当前最好解无关。
  - 不算：按预期收益排序（归 `priority-reduction`）。
- **在本场景中的可能形式**：剪枝器评估候选时把 rlimit 上限设为当前最好成本，超限即判失败，不等它跑完。

### 42. `curriculum`
- **id**：`curriculum`
- **名称与出处**：课程学习（Y. Bengio, J. Louradour, R. Collobert, J. Weston, "Curriculum Learning", ICML 2009）。
- **本质**：按难度从易到难安排训练、练习或演化任务的顺序（或比例），让学习者先掌握简单模式再处理难例。
- **判定标准**：
  - 完全对应：有难度度量（证明长度、失败率、rlimit 等），据此对用于学习/演化/示例的任务排序或分阶段。
  - 变体：自适应难度（按当前成功率选"刚好够难"的任务）；prompt 中的示例由简到繁排列。
  - 部分对应：只按难度分组报告结果；随机抽样但剔除最难的任务。
  - 不算：按任务编号顺序。
- **在本场景中的可能形式**：元搜索先在简单任务上演化 skill 或算子，通过后再扩展到难任务；给 agent 的示例由简到繁排列。

### 43. `counterexample-guided`
- **id**：`counterexample-guided`
- **名称与出处**：CEGAR（E. Clarke, O. Grumberg, S. Jha, Y. Lu, H. Veith, "Counterexample-Guided Abstraction Refinement", CAV 2000）；CEGIS（A. Solar-Lezama, L. Tancau, R. Bodík, S. Seshia, V. Saraswat, "Combinatorial Sketching for Finite Programs", ASPLOS 2006）。
- **本质**：从粗的抽象（或候选）开始，由检查器返回的具体失败信息（反例、失败断言位置、错误信息）决定下一步只精化必要的部分，循环直到通过。
- **判定标准**：
  - 完全对应：起点是最弱或最粗的版本（全部隐藏、最少的证明、一个候选解）；检查失败后从失败信息中提取具体位置或反例，只针对它做最小精化（reveal 一个定义、加一个断言、加入一个反例），然后循环。
  - 变体：精化规则是启发式的（如 reveal 失败断言中出现的符号）；CEGIS 式：把失败案例加入示例集再重新生成候选。
  - 部分对应：失败后整体重试或回滚，不使用具体失败信息；把错误信息交给 LLM，但没有"最小精化"的约束。
  - 不算：没有反馈的一次性生成。
- **在本场景中的可能形式**：先隐藏所有可疑定义，验证失败时只在报错断言处 reveal 涉及的定义；agent 先写最小骨架，按报错位置逐处补证明。

### 44. `failure-attribution`
- **id**：`failure-attribution`
- **名称与出处**：信用 / 责任分配（M. Minsky, "Steps Toward Artificial Intelligence", Proceedings of the IRE 1961，credit assignment problem）；验证 skill 演化中的失败责任归因（VeriSkill, arXiv 2607.27733，据内部调研）。
- **本质**：根据失败做修改之前，先判定失败由哪个组件或哪类原因负责（任务不可满足、证明器能力、agent 未遵守、知识缺失、工具/基础设施），把修改只路由到负责的组件；不可修的失败不用于学习。
- **判定标准**：
  - 完全对应：有显式的失败分类步骤（规则或 LLM 判定），不同类别对应不同去向（改 skill、改剪枝器、改验证器、丢弃），并据此过滤或路由学习信号。
  - 变体：只分"可修 / 不可修"两类；分类结果只用来过滤，不用来路由。
  - 部分对应：有失败日志汇总或错误类型统计，但不影响修改去向。
  - 不算：修复单个失败而不做归因。
- **在本场景中的可能形式**：元 agent 先把每个失败运行标为知识缺失、流程低效、证明器能力或基础设施问题，只用前两类改 skill，后两类转去改剪枝器或验证器。

### 45. `contrastive-analysis`
- **id**：`contrastive-analysis`
- **名称与出处**：成功 / 失败对比定位（A. Zeller, "Isolating Cause-Effect Chains from Computer Programs", FSE 2002；J. A. Jones, M. J. Harrold, J. Stasko, "Visualization of Test Information to Assist Fault Localization"（Tarantula）, ICSE 2002）；skill 学习中的成功/失败轨迹对比（SkillCAT、Trace2Skill，据内部调研）。
- **本质**：把成功和失败的执行（同一或相似任务）配对或分组对比，以它们的差异作为原因或教训的来源，而不是只分析失败。
- **判定标准**：
  - 完全对应：机制显式收集成功组和失败组（最好是同一任务或同类任务的成对样本），计算或抽取它们的差异（行为、步骤、用到的事实），以差异作为修改依据。
  - 变体：对比同一证明的两个版本（原版与最小化版、通过与未通过的候选）；用统计（各特征在成功和失败中的频率）代替逐对比较。
  - 部分对应：只分析失败（归 `failure-attribution`）或只分析成功（归 `experience-compression`）。
  - 不算：只计算成功率。
- **在本场景中的可能形式**：元 agent 把同一任务的成功与失败轨迹并排比较，提取造成差异的具体操作写入 skill。

### 46. `retrieval-augmented-examples`
- **id**：`retrieval-augmented-examples`
- **名称与出处**：检索增强生成（P. Lewis 等, "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks", NeurIPS 2020）；案例推理（A. Aamodt, E. Plaza, "Case-Based Reasoning: Foundational Issues, Methodological Variations, and System Approaches", AI Communications 1994）；定理证明中的检索（K. Yang 等, "LeanDojo: Theorem Proving with Retrieval-Augmented Language Models", NeurIPS 2023 Datasets and Benchmarks）。
- **本质**：推理时根据当前任务从外部库中检索最相关的条目（示例、引理、案例）放进上下文辅助生成；库与模型分离，可以独立更新。
- **判定标准**：
  - 完全对应：有可检索的库、按当前任务计算相关性（嵌入、关键词、结构相似度）的检索步骤，以及把检索结果注入 agent 上下文的步骤，且注入内容随任务变化。
  - 变体：按错误类别或目标类别路由加载对应的 skill 片段（按需加载）；由 agent 自己调用检索工具。
  - 部分对应：把固定示例写进 prompt（不随任务变化）；有库但没有相关性检索。
  - 不算：给求解器做前提选择（归 `premise-selection`）。
- **在本场景中的可能形式**：agent 遇到某类目标或某类验证错误时，从精简证明库中检索相似证明作为示例注入。

### 47. `experience-compression`
- **id**：`experience-compression`
- **名称与出处**：Soar 的 chunking（J. Laird, P. Rosenbloom, A. Newell, "Chunking in Soar: The Anatomy of a General Learning Mechanism", Machine Learning 1986）；Experience Compression Spectrum（arXiv 2604.15877，据内部调研）；ACE 的增量 playbook（arXiv 2510.04618，ICLR 2026，据内部调研）。
- **本质**：把大量具体经历（轨迹、成功证明、失败记录）压缩成紧凑、可迁移的知识单元（规则、检查清单、skill 条目、可执行工具），压缩层级越高越通用；更新以条目为单位增量进行，而不是整体重写。
- **判定标准**：
  - 完全对应：机制从多条经历中归纳出通用条目（去掉实例细节），写入 skill 或规则库，并以条目为粒度增量维护（新增、合并、删除）。
  - 变体：压缩到可执行层（把文字经验写成工具、检查器或算子，同时次对应 `rule-generalization` 或 `tactic-learning`）；只总结单条经历。
  - 部分对应：原样存储轨迹或日志（记忆，没有压缩）；整体重写 skill 文档，没有条目级的经历来源。
  - 不算：凭先验知识手写的新 skill（没有经历来源）。
- **在本场景中的可能形式**：元 agent 把多次运行中反复出现的 Verus 用法错误归纳成一条短规则加入 skill，或升级为自动检查工具。

### 48. `validation-gated-acceptance`
- **id**：`validation-gated-acceptance`
- **名称与出处**：留出验证 / 交叉验证（M. Stone, "Cross-Validatory Choice and Assessment of Statistical Predictions", Journal of the Royal Statistical Society B 1974）；prompt/skill 演化中的验证集门禁（GEPA, arXiv 2507.19457；EvoSkill, arXiv 2603.02766；均据内部调研）。
- **本质**：每个修改都在与其来源不同的数据（验证集、迁移集）上评估，只有在上面改进（最好考虑统计显著性）才保留，否则回退，以防对产生修改的样本过拟合。
- **判定标准**：
  - 完全对应：修改的来源数据与评估数据分开；接受规则要求在评估数据上改进（最好有多种子或显著性检验），不改进就回退。
  - 变体：先在同类迁移集上验证，再在全局验证集上验证（两级门禁，同时次对应 `evaluation-cascade`）；接受规则是"不变差"。
  - 部分对应：在产生修改的同一批数据上评估后接受（没有留出）；有验证集但不影响接受决定。
  - 不算：只检查语法或能否运行。
- **在本场景中的可能形式**：元 agent 对 skill 或算子的每次修改在留出的开发子集上做 A/B，没有提升就回退。

---

## G. 正确性保障

### 49. `translation-validation`
- **id**：`translation-validation`
- **名称与出处**：翻译确认（A. Pnueli, M. Siegel, E. Singerman, "Translation Validation", TACAS 1998；G. C. Necula, "Translation Validation for an Optimizing Compiler", PLDI 2000）；LCF 的可信内核思想（M. Gordon, R. Milner, C. Wadsworth, "Edinburgh LCF", 1979）。
- **本质**：不去证明不可信的变换器本身正确，而是对它的每一次输出用独立的可信检查器确认；不可信组件可以自由优化，正确性由检查器保证。
- **判定标准**：
  - 完全对应：不可信组件（剪枝器、加速验证器、LLM agent）每个被采纳的输出，都要由独立的可信检查器（原版 Verus、规格冻结检查等）重新检查后才被接受或报告。
  - 变体：只在最终结果上检查（中间结果不检查）；检查器是"更可信"而不是完全可信（如同一验证器的另一种配置）。
  - 部分对应：只抽样检查部分输出；只检查规格是否被改动而不重新验证。
  - 不算：比较两个实现在大量输入上的一致性（归 `differential-testing`）。
- **在本场景中的可能形式**：剪枝器或加速验证层产出的每个最终证明，都由原版 Verus 和规格冻结检查复核后才计入结果。

### 50. `differential-testing`
- **id**：`differential-testing`
- **名称与出处**：差分测试（W. M. McKeeman, "Differential Testing for Software", Digital Technical Journal 1998）。
- **本质**：在大量相同输入上运行两个应当等价的实现（如原版和优化版），比较输出，任何不一致都是缺陷信号；用于在采用优化实现之前建立信心。
- **判定标准**：
  - 完全对应：有成批的输入（调用轨迹、任务集），原实现和新实现都运行，逐项比较判定与诊断输出，并报告不一致。
  - 变体：只比较关键输出（判定）不比较诊断；在线影子模式（新实现在后台并行运行，只记录不采纳）。
  - 部分对应：只在少数手选输入上对比；只比较性能，不比较输出。
  - 不算：对单个输出用可信检查器确认（归 `translation-validation`）。
- **在本场景中的可能形式**：在记录的验证调用轨迹上同时运行原版 Verus 和加速版，统计判定与诊断的不一致数。
