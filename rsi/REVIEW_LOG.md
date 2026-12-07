# 审核记录（REVIEW_LOG）

每个阶段结束时，以及每个要写进报告的结论，都由独立的 subagent 审核。审核者拿到代码、数据和原始记录，不拿到我的结论。我和审核者意见不一致时，按更保守的一方处理。

---

## R1 阶段 0：harness 独立审核（2026-12-07）

审核者：general-purpose subagent，只读，做了实际探针测试。原始报告存于 `RUN/audit/review_stage0_harness.md`。

### 发现（按严重程度）

| # | 问题 | 严重度 | 处理 |
|---|---|---|---|
| 1 | 判定可绕过，5 个作弊样例都判为通过：别名导入 `admit`、`axiom fn`、`use` 行藏代码（配 `#[cfg(any())]` 诱饵）、字符串 `"//"` 藏 `assume`、原始标识符 `r#external_body` | 阻断 | 交给另一个 subagent 收紧判定，基于词法器的逃逸扫描，并为每个样例写回归测试。只收紧，不放宽（除下面第 9 条的误拒） |
| 2 | 沙箱可逃逸：`/run/user` 可见，`systemd-run --user` 能在沙箱外起进程（全主机视图、联网）；没有 PID 命名空间，可经 `/proc/<pid>/root` 读主机 | 阻断 | 新建 `kernel/sandbox.py` 统一基座：隐藏 `/run`（需要联网时只读暴露 DNS 配置）、隐藏 docker/lxd/containerd 目录，unshare pid/ipc/uts/cgroup，`--new-session`。所有沙箱（元 agent、学习流程、剪枝器、验证器副本、解题 episode、hook）都改用它。回归测试 `tests/test_sandbox_escapes.py` 全部通过；旧式沙箱作为阳性对照，同样的探针会失败 |
| 3 | candidate.rs 可以是符号链接，主机侧读取时会跟随链接读到被隐藏的文件；FIFO 会让 episode 卡死 | 重要 | `sandbox.read_regular`：O_NOFOLLOW + O_NONBLOCK + 必须是普通文件。用于 candidate.rs、剪枝器输出、hook 输出、ROUND.json、NOTES.md、重放快照。学习输出、state 工作树、solver 配置里出现非普通文件，一律拒绝或作废该轮 |
| 4 | 元 agent 以读写方式挂载整个 `~/.claude`，里面有其他会话的转录（提到 source-projects、human-gt） | 重要 | `projects/`、`file-history/`、`sessions/`、`shell-snapshots/`、`plugins/` 等目录用 tmpfs 覆盖，`history.jsonl` 换成空文件，`~/.claude.json` 换成去掉项目历史的副本；另加 `--strict-mcp-config --setting-sources project --no-session-persistence`。实测沙箱内看不到这些内容，claude 调用正常 |
| 5 | `DEEPSEEK_API_KEY` 在 codex 沙箱环境里可见 | 重要 | usage proxy 改为由它注入真实密钥（`--inject-auth-env`），codex 和 agent 只拿到假密钥；episode 必须经过 proxy |
| 6 | `bash -lc` 会被 /etc/profile 重置 PATH，`apply_patch` 不可用，直接调用 verus 报 rustup not found | 重要 | 沙箱里用自己的 `/etc/profile` 覆盖，保留 PATH、RUSTUP_HOME、CARGO_HOME |
| 7 | 直接调用 verus 漏计（路径带引号），`cat tools/run_verus.sh` 被误计为一次调用 | 重要 | 改正则，读取脚本不计为调用 |
| 8 | 断点续跑会重复计 token；花费上限依据滞后的余额；余额 API 失败时上限静默失效 | 重要 | 每次尝试用独立 tag；复用的结果不计入本批 token；上限取"余额差"和"token 估算"的较大者，价格取保守值（按中止的基线校准，估算约为余额差的 1.4 倍）；余额不可用时拒绝启动批次 |
| 9 | guard 误拒：新增循环 invariant、新增 spec 辅助函数；而 agent 调用的 `check_proof_only.sh` 只跑 guard | 重要 | `check_proof_only.sh` 改为和判定的结构部分完全一致（lynette 或 guard，加逃逸扫描）。另外，L 人写证明的基线里发现 guard 和 lynette 都拒绝 `#[verifier::spinoff_prover]`、`#[verifier::rlimit(N)]` 和新增 spec 辅助函数，导致 24 个 L 任务只剩 10 个可用；一并交给判定 subagent，只放开这三种 |
| 10 | daemon 模式不可用（rpc 目录不可写），而且守护进程在主机侧按请求里的路径验证，修好反而会成为泄漏通道 | 重要 | 停用 daemon 模式，请求时回退到原版 Verus 并记录。解题 agent 的快速反馈改由元 agent 的验证器副本提供，它在解题沙箱内运行 |
| 11 | VERUS_BASICS.md 夹带了项目特有的宏（`invariant_n!` 等）、tracked_insert 写法和证明策略（找现成引理） | 次要 | 删掉，改写进简报（B11），由元 agent 决定是否交给解题 agent |
| 12 | `calls/` 目录 agent 可写，调用记录可伪造；wrapper 被杀时不写记录 | 次要 | 记录只作诊断数据，不作可信记录，简报里写明 |
| 13 | episode.py 读取计数的运算符优先级错误；首次编辑的正则把只读 python 命令也算成编辑 | 次要 | 已改 |
| 14 | 复用的 result.json 没有记录生成它的代码版本 | 次要 | result.json 记录 `kernel_hash`（episode、沙箱、判定、基础说明等文件的内容哈希）；批次只在哈希相同时复用结果，否则把旧结果移到 `stale/` 重跑 |

### 后果

- 正在跑的基线 v1（10 个 episode 在跑，2 个已完成）立即中止，记为作废，花费 $4.6 记入 SPEND_LOG。修好后重跑冒烟和基线。
- 判定收紧（第 1、9 条）由 subagent 完成，提交 3f8adcd：审核者的 7 个样例加上子代理新找的 17 个，共 24 个绕过；改动前其中 20 个判为通过，改动后全拒。合法证明方面，此前在语料上通过的，改动后仍通过（L 拼接 25→29、superopt 人写 10/10、e2e 已解出的 272/272）。仅有的两处新拒绝本来就没有通过 Verus。我复跑了三个测试文件，共 49 个，全部通过。
- 修复完成后，另起一个独立 subagent 做第二轮对抗审核（见 R3）。

---

## R2 阶段 1：简报核查（2026-12-07）

审核者：general-purpose subagent，对照原始材料只读核查 BRIEF.md v0。原始报告存于 `RUN/audit/review_brief_v0.md`。

### 发现与处理

- **数字或证据强度标错 9 处**：B6 把三组 A/B 的数混在一起；B7 只测成 3 个任务；B8 的"64% sed"来自加工具之前的 episode；B2 的"从来没赢过"说过头；B5 的 4 s 只是一个任务、78 分钟是高负载下测的；B11 是 LLM 归类不是实验，且 exec 组警告被过滤可能使 49% 偏高；B1 的分摊依赖贪心顺序；B21 的出处张冠李戴，并与 B8 矛盾；B15 把已测过的定义级 hide 写成没测。全部按原文改正。
- **漏掉的认知**：演化搜索的工程经验（NOTES §C）、SkillsBench、验证器的下限和剩余构成、常驻 vstd 索引、高负载计时无效、验证器副本与"误判通过为零"、提取 case 引理算子的设想和适用面、触发器选择、VeriSkill 的保留意见、`lemmas_mentioning` 工具建议、NR 任务踩着时限。已补进 v1。
- **硬规则混在认知里**：已单列"硬约束"一节，注明以 contract.md 为准；所有认知条目都加了证据标签，新增 [诊断] 和 [估算] 两类。
- **目标值**：补上"达不到不算失败，没有朝它们去冲才算失败"、不准调低、三个目标的优先级，并注明 0.276× 用了 LLM。
- **开放问题**：B3 的解释、多轮交替、15pp 功效估算、"已修好"待新基线确认，都已标为不确定或估算。

---

## R3 内核对抗审核（2026-12-07）

形式：Workflow，5 个视角（判定、沙箱与泄露、评测器作弊、循环逻辑、记账与统计）各一个发现者，每条发现由 1–2 名怀疑者独立复现。第一次运行全部撞上 Claude 5 小时上限；第二次运行中途按新的资源规则停掉：发现者都已完成，65 条发现中 34 条已由两名怀疑者确认，其余 31 条由我读代码、做探针核实。原始结果 `RUN/audit/R3_raw.json`，全表 `RUN/audit/R3_table.md`。

**处理原则**：未核实的条目一律按真问题处理（取保守一方），只要修复代价小。全部修复分三次提交（aa44a5b、590c655、e391e1d），其中评测器和记账两块由两个 subagent 按我给的接口改，我审了 diff 并重跑全部测试。

### 阻断级（17 条，全部已修）

| 问题 | 处理 |
|---|---|
| 判定：lynette 通过就不跑 guard；lynette 去 ghost 时丢掉整个 if/else、while，exec 代码可随意插入；proof 函数签名不比较（我用探针复现了两种） | guard 对每个候选必过；循环子句算证明代码；`env!` 计为逃逸；属性只在字面量外剥离。L 人写证明 12/12、历史已解 episode 60/62 仍通过（2 个因新增 import 遮蔽原名被拒，保守保留） |
| 主机 git 在元 agent 可写的 worktree 里运行，伪造 `.git` 可借 fsmonitor/hooks 在主机执行命令（阳性对照：普通 `git add` 确实执行） | 所有 worktree 上的 git 调用用创建时记录的内核 gitdir，并关掉 fsmonitor 和 hooks；dry-run 测试里伪造 `.git` 不再执行 |
| 元 agent 重试时复用 scratch 里的绑定源，可被换成符号链接，读写任意主机文件 | 绑定源放到沙箱看不到的内核目录，每次尝试重建 |
| `.git` 子目录里的符号链接绕过 `irregular()`，被 copytree 解引用进解题配置 | `irregular()` 不再跳过 `.git`；所有拷贝保留链接不解引用并复查；嵌套 `.git` 作废该臂 |
| post_solve 钩子可写整个 edir，主机顺着它的链接写文件 | 钩子只有 `edir/hook` 可写；主机写文件用 O_NOFOLLOW |
| 元 agent 和学习流程的沙箱里 `~/.claude` 可写，可植入在用户主机会话里执行的 hooks | 每次尝试由内核新建 `~/.claude`，只从主机绑入登录凭据；实测主机设置未被改动 |
| 元 agent 和学习流程可以不受限地上网，而基准（含 held-out 人写证明）在 GitHub 公开 | `--unshare-net` 加白名单 CONNECT 代理，只通 Claude API；托管设置禁用 WebSearch/WebFetch（嵌套 `claude -p` 也生效）。实测 github 被拒、Claude 调用正常、嵌套 WebSearch 被拒 |
| 验证器保留规则奖励"一律判失败"的副本 | 误判失败率 ≤ 5% 的门槛，分数按原版通过/不通过两类各占一半；冒烟实测一律判失败的副本被拒 |
| 隐藏变异可枚举、可复现，查表副本零误判仍被保留 | 随机种子只在内核私有目录；删 2–5 条证明语句并插入随机注释；逐文件结果对元 agent 不可见；最终的延迟结论以 E 人写证明变异上的一次性审计为准 |
| 解题 agent 可经元 agent 看到自己过去在 E 上的答案，leak_check 改格式就能绕过 | 泄露检查改为去空白后的子串匹配，覆盖 E、L 人写证明和解题 agent 自己的 E 答案；阳性对照能检出；报告只给哈希 |
| superopt 只在可见的 L 上评测，并把任务 id 传给剪枝器 | 不再传任务 id（只传目标函数名）；剪枝器目录里出现 L 人写证明的行即作废该臂（背答案）。剩余风险见下 |
| superopt 的 rlimit 只取种子 0，而剪枝器自己按种子 0 选优 | 输入、输出、人写基线都取两个内核随机种子的均值 |
| episode 目录名截断到 100 字符，E 中 5 题、screen 中 2 题撞名 | 目录名 = 前缀 + 完整 id 的哈希 |

### 重要级（摘要）

- **循环**：arm 直接在 main 上提交（消融会反转错误的提交，duel 会撞锁）→ 每臂一个分支，main 只由合并提交推进，笔记另起提交。学习评测混入链路差异 → 固定在现任学习配置的链路上。剪枝器用了被回退的验证器 → 用 main 实际会有的验证器评测。duel 的 incumbent 现读、被后写覆盖 → 轮初快照，只在合并时改。续跑会重复计数或卡死 → 阶段记录加 record.json 作提交点，dry-run 测试覆盖中断续跑。brief 注入会在轮中被覆盖 → 排队，到下一轮开始时生效。"更快"路径拿现测墙钟和缓存墙钟比 → 同一时间窗口的配对计时。
- **记账**：花费上限只看本批、不留余量 → 全研究所有 usage 日志的估算，每个在途 episode 预留 $1.75（现有日志单 episode 最大 $1.74），跨批次加锁。proxy 不认证、任意路径都转发并带真实密钥 → 每批随机 token，只放行 `POST /v1/responses`，密钥由 proxy 从文件读，内核进程环境里不再有密钥。API 故障记成未解出且永久复用 → 记为 infra_error，最多重跑 3 次，不复用。截断后照常判定 → 不完整数据一律不保留。学习保留规则零效应误保留 20–28% → 单侧配对符号检验 α=0.025，模拟校准后约 1.5%（代价：+15pp 的真实提升只有约 15–20% 被保留）。四组共用学习循环筛过的 episode、顺序执行、G1 复用旧基线 → 四组用独立目录和循环从没用过的 rep，同一 (task, rep) 一起排队、组序轮换，G1 也重跑。
- **其他**：可信判定在主机上编译不受信代码、环境里有密钥 → 先做结构检查，有问题就不编译；所有沙箱和 Verus 调用的环境改为白名单。calls/ 可放 FIFO → 一律 read_regular。缓存键不含判定版本 → superopt 缓存和人写基线按 judge_hash 分目录，轮次记录也记 judge_hash。证明大小只数目标函数 → 也数新增的辅助函数。

### 剩余风险（已写进 HANDOFF）

1. 验证器隐藏变异的母本仍是元 agent 看得到的 L 证明。一个对照已知证明预测失败的副本理论上还能在"失败"类上占便宜；E 上的一次性 final_audit 是最后一道防线，任何"延迟 1/10、零差异"的结论只以它为准。
2. 剪枝器能凭任务文件本身识别任务。明文背答案会被泄露检查抓到；压缩或编码后藏起来的抓不到，靠经典映射审阅者看 diff 和 held-out 一次性评测兜底。
3. 学习循环复用现任配置的 episode，元 agent 反复提交无效改动时，误保留会累积。四组对照用新鲜 episode，不受影响。
4. 泄露检查是文本层面的，对编码后的内容无效。

## R4 阶段 1 审核（2026-12-07，1 个独立审核者，两个视角：判定与作弊、人写证明泄漏）

原文：`RUN/audit/R4_raw.md`，审核提示：`RUN/audit/R4_stage1_review_prompt.md`。审核时 r001 正在跑，用的是旧 loop 进程。

| id | 严重度 | 问题 | 处理 |
|---|---|---|---|
| F1 | 阻断 | .pyc、被忽略的文件能让被评测的代码和记录、合并的代码不一致 | 提交前清掉被忽略的文件，并检查 `status --ignored` 为空；改 git 控制文件判 void；所有沙箱禁用 pyc（已实测）。dry-run 第 5、6 轮覆盖（决定 32） |
| F2 | 重要 | 剪枝器 keep 不配对，负载和截止时间造成运气分 | 同一时间窗口交错配对新跑，阈值用噪声校准（决定 37，subagent 实现中） |
| F3 | 重要 | 评测集是元 agent 看得到的 12 个 L 任务，可以过拟合 | keep 改在隐藏 E 集上判定，结果只给元 agent 聚合数（决定 37） |
| F4 | 重要 | 验证器隐藏变异的母本是 L 证明，可以查表作弊 | 母本改为 E 人写证明，按私有随机划分，另一半留给 final_audit（决定 37） |
| F5 | 重要 | digest 给出了 E 答案，可以编码后藏进配置，再由 check 写回 | digest 不再给答案和回放语料；wrapper 记录 sha_after；报告前对全部 candidate 做事后特征行扫描（待办）（决定 34） |
| F6 | 重要 | 沙箱里可以直接调 API 的 web 工具拿到 H 证明 | 外传模式在所有工具输入里扫，嵌套转录和 learn 也扫，网络白名单收窄（决定 33） |
| F7 | 重要 | r001 尝试读禁读路径，arm 没有被判 void；标记被误报淹没 | 按路径判定，命中即 void；r001 作废、归档（决定 31、33） |
| F8 | 重要 | 泄漏测试早于 4 个改过 kernel 的提交，也没挂真实配置 | 在当前 kernel 上重跑，挂真实 config 和 vbuild，结果通过（决定 40） |
| F9 | 次要 | 整个文件的 rlimit 让剪枝器能把工作挪到邻近 fn | 只计目标 fn 加新增 fn；改动邻近 fn 的输出按输入计（决定 37） |
| F10 | 次要 | record 对不上实际运行的代码 | 每轮记录代码指纹（决定 32） |
| F11 | 次要 | 学到的 skill 允许逐字包含 L 人写证明行 | leak_check 默认 `allow_l=False`（决定 35） |
| F12 | 次要 | H_e2e 已经评过一次，汇总结果元 agent 看得到 | 阶段 4 主结果不含 H_e2e，H_e2e 单独标注（决定 38） |
| F13 | 次要 | credentials 可写，整个 ~/.local 只读挂载 | 挂载收窄；credentials 保持可写，作为已接受风险（决定 39） |

意见不一致的地方，按任务说明取保守的一边：
- F9 审核者定为次要，实测目标 fn 占全文件 rlimit 的 91%，我仍然照改。
- F12 审核者只建议注明，我把 H_e2e 从主结果里拿掉。

修复要经 R5 复审（1–2 个审核者）才能冻结。
