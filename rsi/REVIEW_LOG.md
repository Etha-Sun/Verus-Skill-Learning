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
