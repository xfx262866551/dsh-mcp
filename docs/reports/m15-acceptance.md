# M15.7 / M15.8 验收报告（自主执行与任务通知收口）

Requirement IDs: R34（T41）。本报告只记录脱敏结果：路径统一写作 `%USERPROFILE%` / `<DSH_HOME>` / `<DSH_INSTALL>` / `<TEMP>`，不含任何密钥、令牌、真实用户名、私钥或本机绝对用户路径。本次未调用 `ws.py`，未修改 `docs/state/`、`docs/logs/`、`docs/archive/`，未触碰 2.0 正式版，未执行 git commit / push / tag。

## 一、M15.1–M15.8 完成矩阵

| 阶段 | 交付物 | 证据（实测 / 存档） | 状态 |
| --- | --- | --- | --- |
| M15.1 可行性与基线 | [m15-feasibility.md](m15-feasibility.md)：4 类任务基线、`google-q-dot/dsh-mcp-bridge` 固定提交审计（27+5 工具映射、重连与去重语义、MIT 许可）、本机 DSH 只读结构、两项分离验证结论 | 调研报告实测章节；T35 验收存档（`tests.test_workspace` 3 项通过） | 完成 |
| M15.2 自主预算 | `dsh_mcp/runtime_config.py` 自主语义（新装 `0/0`，升级缺字段保留 `100000/300000`，损坏/未知键保守回落）、`dsh_mcp/delegation.py` 与面板同步 | `tests/test_m15_budget.py`（8 项：5 类旧配置样本 + 模拟计量跨旧阈值）；T36 存档 65 项通过 | 完成 |
| M15.3 事件与长等待 | `dsh_mcp/events.py` 持久化 `seq` 事件流（去重、游标分页、终态锁定、`locked`/`busy` 有限重试）、`sessions.py` `SCHEMA_VERSION = 3` 与 `WAL`/`busy_timeout=15000`、`delegation.py` `MAX_WAIT = 120` 回合内长等待与并行终态一次性汇总、插件引导同步 | `tests/test_m15_events.py`（11 项）；T37 存档 45 项通过 | 完成 |
| M15.4 审批与提问 | `dsh_mcp/interactions.py` 持久化 interaction gate 状态机（pending/approved/denied/answered/expired/cancelled）、作用域/目录/任务绑定、跨作用域 `not_found` 防探测、非有限浮点拒绝、一次性批准消费、与事件流联动 | `tests/test_m15_interactions.py`（11 项）；T38 存档 43 项通过 | 完成 |
| M15.5 执行端选择 | `dsh_mcp/backends.py` 能力矩阵（headless/acp/native）、`auto` 只选已验证执行端、显式 `allow_unverified` 启用未验证执行端（标记 `experimental`）、`-32002` 歧义不重放、派发前选择理由、`no-duplicate-replay` 重放判定与回环 `Origin`/`Host` 端口一致性校验 | `tests/test_m15_backends.py`（27 项）；T39 存档 67 项通过 | 完成 |
| M15.6 恢复与隔离 | 5 类崩溃点恢复、重复/乱序/缺失/迟到事件注入、同项目双对话并发隔离；修复跨作用域 `event_id` 冲突泄露 | `tests/test_m15_recovery.py`（12 项）；T40 存档 61 项通过 | 完成 |
| M15.7 界面精简与升级引导 | `CHANGELOG.md` 增补 M15 条目；插件 `SKILL.md` 与 `context.py` 同步自主预算语义与单次长等待建议；控制台沿用 `0 = 不设桥接固定上限` 提示与损坏配置警告横幅；无重复规划器逻辑 | 本报告第三、五节；源码读取 `dsh_mcp/panel_ui.py`、`dsh_mcp/dashboard_ui.py`、`plugins/antigravity/context.py`、`plugins/antigravity/skills/dsh-delegate/SKILL.md` | 完成 |
| M15.8 验收与交付 | `ops/release.py` 白名单纳入 `events/interactions/backends`、5 个 `tests/test_m15_*.py` 与 M15 报告；4 类演练；`ops.m10_trial`；隐私与死链扫描；本报告 | 本报告第三至六节；`python -m unittest tests.test_m3 tests.test_m14` 通过（主会话统一执行全量 `discover`） | 完成 |

## 二、最终能力清单（如实分级）

### 已启用

- **`headless` 执行端**：默认且唯一已验证的执行端，支持 `--json` 事件流、`--session-id` 会话复用与文件验收。
- **自主预算 `0/0` 与旧配置兼容**：新装（无 `mcp-runtime-config.json`）`read_token_budget=0`、`write_token_budget=0`（自主，仅取消桥接层固定上限，仍上报用量）；升级缺少预算字段的旧配置保留 `100000/300000`；配置损坏或未知键时 `status="invalid"` 并保守回落 `100000/300000`，返回脱敏 `error`/`warning`。
- **SQLite `v3` 持久化 `seq` 事件流 + `120s` 长等待单次汇总**：`tasks.sqlite` 升级至 `SCHEMA_VERSION = 3` 并启用 `WAL`、`busy_timeout=15000` 与 `locked`/`busy` 有限重试（连接超时 15s，热路径不再无谓执行 `BEGIN IMMEDIATE`/DDL），事件按 `seq` 递增持久化、幂等去重、终态锁定、作用域严格隔离；`dsh_delegate`/`dsh_follow` 单次最长等待 `120s`，并行目标只汇总一次终态，旧短轮询参数保持兼容。
- **持久化 `interaction gate` 状态机（API / 模拟端已验）**：审批与提问的允许、拒绝、超时、取消、跨项目拒绝、过期/重复答复防护，批准仅可消费一次（`consume_approval`），状态变化写入事件流；跨作用域/目录/任务不匹配统一返回 `not_found` 且不回传目标 `status`/`consumed`（防存在性探测），`cancel_interactions` 要求显式作用域，非有限浮点输入一律拒绝，SQLite 锁竞争有限重试并返回结构化错误。**真实桌面端/ACP 端到端未验，仅 API 与模拟端验证。**
- **执行端能力矩阵与 `no-duplicate-replay`**：`auto` 只在可用、满足能力且已验证的执行端中选择；未验证路径返回 `needs_opt_in`，显式指定未验证执行端默认返回 `backend_unverified`，仅显式 `allow_unverified=True` 且可用、能力满足时启用并标记 `experimental=True`，绝不静默降级；`-32002` 归入歧义码不视为未送达，只读方法可重放，写/发送/审批类在结果未知时保持 `pending_reconcile`；回环 `Origin` 与 `Host` 按 scheme 默认端口校验 `(hostname, port)` 完全一致。
- **跨作用域隔离修复**：不同 `scope_id` 复用同一 `event_id` 时不泄露对方 `seq`，冲突写入显式拒绝 `scope_conflict`。
- **`--upgrade` 与版本告警**：`python -m ops.m0_package <插件目录> --upgrade` 仅替换插件自有文件并保留用户自建文件，写入一致的 `bundle_version.json`；版本不一致时 `dsh-mcp doctor` 报告 `plugin_version_mismatch`。

### 仅试验（默认关闭）

- **`dsh --profile acp` 通道**：源码与本机 `--help` 证实存在 `session/requestPermission` 与 `session/update`，但**无 `session/load`**（不能接管已打开的桌面会话）且**无自由文本提问往返**；端到端未运行，保持默认关闭，需显式启用。
- **原生桌面端 `dsh-mcp-bridge` 插件**：本机未安装，且其 `engines.dsh` 声明区间为 `>=0.2.2-rc.1 <0.3.0`，低于本机 `0.3.0-rc.5`；不默认安装、不引入运行时依赖，仅做能力探测与告知。

### 暂不支持

- **Antigravity App / IDE 回合外异步推送唤醒原对话**：App 与 IDE 的 hook 均为同步执行且只在当前回合内触发，`ConversationService` 仅有 Create/List/Get/Update/Delete，没有向已有会话追加用户消息的方法；新建对话不计作唤醒。详见 [M15.1 可行性报告](m15-feasibility.md) 第五节。替代机制为「回合内有界等待 + 持久化待取 + 下次交互取回」。

## 三、4 类升级 / 回滚 / 降级隔离演练

全部在 `%TEMP%` 下的独立临时目录执行，脚本 `finally` 删除临时目录（复核 `cleanup_exists=False`），未读写真实 `%USERPROFILE%` 配置。

| 演练 | 步骤 | 预期 | 实测（脱敏） |
| --- | --- | --- | --- |
| 新装 | 空 `<DSH_HOME>` 调用 `runtime_config.load_report` 与 `snapshot` | `status="default"`、`0/0`、`budget_mode="autonomous"` | `status=default`、`read=0`、`write=0`、`mode=autonomous`、`source=default`、`error=""`、`warning=""` |
| 原地升级 | 旧 M11 缺预算字段配置 + `python -m ops.m0_package <目录> --upgrade`（预置用户自建文件与过期插件文件） | 保留原限额、保留用户文件、清理过期插件文件、`bundle_version.json` 一致 | `status=configured`、`read=100000`、`write=300000`、`mode=limited`、`source=configured`；升级前后 `bundle_version.json` 均为 `{"dsh_mcp_version":"2.1.0rc8","plugin_version":"0.9.0"}`；用户文件保留、过期文件已移除 |
| 损坏配置降级 | 损坏 JSON（夹带伪造密钥形态）与含未知键 JSON | `status="invalid"`、保守回落 `100000/300000`、可读 `error`/`warning` 且无敏感值泄露 | 两例均 `status=invalid`、`read=100000`、`write=300000`、`source=fallback`；错误分别为 `Runtime config is not valid JSON` 与 `Unknown runtime config setting: unknown_budget_key`；警告为固定降级提示；`secret_leak=false` |
| 回滚兼容校验 | 旧版 `policy.py` 读取含未知新键的策略文件；`bundle_version.json` 版本错配与版本匹配 | 未知键 fail-closed 拒绝；错配告警 `plugin_version_mismatch` | 合法基线策略可加载；加入未知键 `autonomous_budget` 后 `Policy.load` 抛出 `Denied`（`Invalid or unreadable local MCP policy. Fix configuration and restart.`）；版本错配返回 `plugin_version_mismatch`，版本匹配返回 `none` |

## 四、委派回归（`python -m ops.m10_trial`）

- 仅通过子进程临时环境变量显式选择可信 `DSH_MCP_ROOT` 与 `DSH_MCP_NODE`，未写入用户选择文件；使用真实本机 DSH CLI、临时插件目录、临时 `DSH_HOME` 与 `127.0.0.1` 回环模型，不消耗付费额度。
- 结果：退出码 `0`，输出 `M10_OK parallel=2 calls=3 replay=0 turns=2 verification=passed scope=isolated`（并行 2 目标、重复请求不重放、追问续跑同一会话 2 轮、文件验收通过、跨作用域隔离拒绝）。

## 五、白名单、隐私与死链扫描

- 白名单：`ops/release.py` 的 `MODULES` 增加 `backends`、`events`、`interactions`；`FILES` 增加 `docs/reports/m15-feasibility.md`、`docs/reports/m15-acceptance.md` 及 `tests/test_m15_budget.py`、`tests/test_m15_events.py`、`tests/test_m15_interactions.py`、`tests/test_m15_backends.py`、`tests/test_m15_recovery.py`。
- 隐私扫描：对全部白名单文件执行正则扫描（`sk-` / `ghp_` / `github_pat_`、真实用户名、私钥块、本机绝对用户路径），并复核 `ops/release.py` 自带 `PRIVATE` 规则。结果：**0 泄露**；仅命中测试代码中刻意拼接的伪造前缀字面量（如 `"sk-" + "z"*28`），无真实密钥、无真实用户名、无私钥、无本机绝对用户路径。
- 死链扫描：对全部白名单 Markdown 文件的相对链接逐条解析并核对目标存在于发布白名单。结果：**0 死链**。
- 内部目录：白名单不含 `.agents/`、`.git/`、`third_party/`、`docs/archive/`、`docs/state/`、`docs/logs/`。结果：**0 内部目录**。
- `python -m unittest tests.test_m3 tests.test_m14`：退出码 `0`，全部通过（`test_m3` 校验发布树与私有材料拒绝，`test_m14` 校验依赖元数据、单一版本来源、插件打包与 `--upgrade`、CI 工作流及白名单完整性）。全量 `unittest discover -s tests` 由主会话统一执行一次。

## 六、回退说明

- **预算回退**：备份并恢复 `<DSH_HOME>/mcp-runtime-config.json`；删除该文件即回到新装自主模式；若要恢复旧限额，显式写回 `read_token_budget=100000`、`write_token_budget=300000`。损坏配置自动保守回落，不会静默放宽。
- **插件回退**：保留升级前的插件目录副本，或使用上一版本源码重新执行 `ops.m0_package --upgrade`（仅替换插件自有文件，用户文件保留）；升级后先结束在途任务，若出现 `plugin_version_mismatch` 警告则重建或回退插件副本。
- **执行端回退**：`headless` 保持默认；`acp` 与 `native` 未验证且默认关闭，不使用时不产生任何调用。派发前可回退仅限「未发送且能力等价」，已发送无回执一律待人工核对，禁止换后端重放写入。
- **事件与审批回退**：回退二进制前备份 `tasks.sqlite`；旧版读取 v3 数据库不会降级删除 `events`/`interactions` 表，额外表保持未使用。出现跨会话误投、重复写入或审批异常时，先停止新派发与事件投递，保留待答复状态，核对在途任务后再恢复。

## 七、第三方致谢（MIT）

- 事件分页模型、interaction gate 状态机、执行端 `no-duplicate-replay` 判定与回环鉴权校验参考并改编自 [google-q-dot/dsh-mcp-bridge](https://github.com/google-q-dot/dsh-mcp-bridge)（固定提交 `427a3e6a09a44d45fa2dc050119d4a79240129d7`，MIT 许可证，Copyright (c) 2026 MCP bridge contributors）。
- 完整逐字 MIT 许可全文（含 `THE SOFTWARE IS PROVIDED "AS IS"... IN NO EVENT SHALL...` 全部条款与版权行）已保留在 `dsh_mcp/events.py`、`dsh_mcp/interactions.py`、`dsh_mcp/backends.py` 文件头；本项目新增的去重、终态锁定、作用域隔离、持久化与授权绑定语义为自研实现。

## 八、后续发布建议

- 本工作窗口未创建任何 tag 或提交；建议主会话先执行 `ws verify T41 --done`（全量 `python -m unittest discover -s tests`）并封口状态，再评估发布。
- 若全量回归全绿，可考虑下一个预发布 tag（如 `2.1.0rc9`）走既有 Release CI 生成源码包、wheel、插件包与 `SHA256SUMS.txt`；在此之前保持 `headless` 默认与 `acp`/`native` 仅试验状态，不将未验证路径写入默认配置。
- 真机登录态 Antigravity 与 DSH 桌面端的端到端审批/推送仍未验证，建议单独登记实机验证任务，不得以本次离线与模拟结果替代。

## 九、局限与未验证项

- 未做真机模型调用；M15 验证均为离线单测、模拟端与真实 CLI + 回环模型。
- `dsh --profile acp` 通道未端到端运行；原生桌面端 `dsh-mcp-bridge` 插件本机未安装，能力结论来自上游源码与 `package.json` 版本区间。
- Antigravity App / IDE 的回合外异步推送唤醒不支持；仅支持回合内有界等待与持久化待取。
- 主会话执行全量 `discover` 前，本报告不宣称全量测试结果；`tests.test_m3` 与 `tests.test_m14` 已在本窗口实测通过。
