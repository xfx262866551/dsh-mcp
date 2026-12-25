# M15.1 可行性与基线调研报告

Requirement IDs: R27（T35 / R28 调研范围）。仅调研与只读观测，不修改 `dsh_mcp/` 代码、不写 `docs/state/`、`docs/logs/`、`docs/archive/`，未触碰 2.0 正式运行时，未执行 `ws.py`，未 git commit / push。

证据标记约定：**实测**＝本次在本机执行的命令/读取结果；**代码读取**＝从源码、文档或配置键值直接读出；**推断**＝由前两者推导，未做端到端验证。所有路径脱敏为 `%USERPROFILE%` / `<DSH_HOME>` / `<DSH_INSTALL>` / `<TEMP>`。

## 一、摘要结论

| 项 | 结论 | 依据 |
| --- | --- | --- |
| 基线现状 | 委派链路只有 headless 一条；模型必须靠 `dsh_delegate`(默认等 5s) 与 `dsh_follow`(默认 10s，≤20s) 轮询终态，长任务期间模型调用数随耗时线性增长 | 代码读取 `dsh_mcp/delegation.py`、`dsh_mcp/server.py`；实测配置 `mcp-runtime-config.json` |
| 验证 A（DSH → 桥接层） | 可用：headless `--json` 事件流 + `--session-id` 会话复用；可用：`dsh --profile acp`（ACP stdio，含 `session/requestPermission` + `session/update` 流）；**不可用**：headless 的交互审批往返；**未安装**：桌面端 loopback 插件 `dsh-mcp-bridge` | 实测 `--help`、本机包扫描、`profiles/desktop` 依赖与 `<DSH_HOME>/mcp-bridge.json` 缺失 |
| 验证 B（桥接层 → 原对话唤醒） | **不支持**：没有任何受支持的接口能让外部进程在回合结束后主动唤醒指定 Antigravity 会话。可用的只有「回合内保持阻塞/长轮询」与「回合结束当下的 Stop/PostInvocation hook 续跑」 | 实测本机内置 `hooks.md` 契约与 `conversations` skill（ConversationService 仅 Create/List/Get/Update/Delete） |
| 是否直接复用 `dsh-mcp-bridge` | **不建议作为运行时依赖整体引入**；建议**选择性复用**其语义与算法（MIT）：no-duplicate-replay 判定、loopback 鉴权、discovery 0600 + token 复用、interaction gate 的交互状态机 | 见第三节 |
| 首选路线 | 执行端：headless（现在）+ ACP 适配器（M15.5）；回传：**有界等待 + 持久化待取 + 面板/下次交互取回**，不做「异步唤醒原对话」的承诺 | 见第五、六节 |

## 二、M15.1 基线表（4 类任务）

当前本机生效配置（实测，仅键值与开关）：`<DSH_HOME>/mcp-runtime-config.json` → `read_token_budget=250000`、`write_token_budget=900000`、`superagent=true`、`session_mode=compat`、`context_compact_mode=auto`、`follow_host_cwd=true`、`queue` 10 个 provider/model 条目。默认常量（代码读取）：`DEFAULT_READ_TOKEN_BUDGET=100000`、`DEFAULT_WRITE_TOKEN_BUDGET=300000`、`MIN_TOKEN_BUDGET=1000`、`MAX_TOKEN_BUDGET=10000000`；`scheduler._LIMIT=3`。

| 任务类 | 等待 / 轮询行为 | 模型调用与跟进 | 会话行为 | 预算与计量 | 来源 |
| --- | --- | --- | --- | --- | --- |
| 短任务（单目标只读，约 10 秒内结束） | `dsh_delegate(wait_seconds=5)` 内轮询 `status`，未终态则返回 `pending` 与 `next=dsh_follow` | 1 次 `dsh_delegate` + 0～1 次 `dsh_follow` | 每任务 1 个 headless 会话；仅显式 `--session-id` / `continue_from` 才复用 | `token_budget=0` → 取 `read_token_budget=250000`；`usage_status` 区分 reported/missing，缺失不计 0 | 代码读取 + 实测单测（`tests.test_m10` 5 例 12.14s 通过，隔离环境无真机模型）；历史实机记录 `elapsed_sec≈9.7–11.3`（`docs/reports/m65-live-reverify.md`，非本次新测） |
| 长任务（>20 秒） | 必须反复调用 `dsh_follow`（单次 0–20s，内部退避 0.2s→×1.6→上限 1.5s） | 模型调用数 = 1 + ⌈耗时/单次等待⌉，**无法做到「长任务期间定时调用为零」**（目标 B 直接冲突） | 不新增会话（同一 headless 会话续跑） | 软预算累计；进行中超限停止，已得最终结果时告警；`budget_exceeded` 回传 | 代码读取 `delegation.py:132-170`、`job_summary`；实测单测基线 |
| 3 并行只读 | `parallel_goals` 最多 2 个附加目标，调度上限 3；`dsh_follow` 单次返回整批 `jobs` | 1 次 `dsh_delegate`（等 5s）+ N 次 `dsh_follow`；终态汇总一次 | 首次派发创建 3 个 headless 会话（按既定并行分支计数，不算额外会话） | `budget = read_token_budget × count = 750000`，再按 `budget//count` 均分（各 250000）；`usage_complete` 仅在全部 reported 时为真 | 代码读取 `delegation.py:182-190, 219-221`、`scheduler._LIMIT=3` |
| 单文件写入（`write=true` + `verify_files`） | 同长任务，只能轮询；无审批暂停/答复 | 同长任务 | 1 个会话；`continue_from` 可续跑同一会话 | `token_budget=0` → `write_token_budget=900000`；**权限取 `danger-full-access`（`superagent=true` 时）否则 `workspace-write`**；`approval_policy` 固定为启动参数（默认 `never`） | 代码读取 `delegation.py:212-221`、`server.py:482-484, 590-591` |

复现方式（实测）：`python -m unittest tests.test_m10` → `Ran 5 tests in 12.137s / OK`（本次）；`tests/` 下 18 个 `test_*.py`，`def test_*` 计数合计 194。

基线结论：现有架构没有任何「推送 → 唤醒模型」通道；所有终态与进度都通过同步工具返回值传递，因此目标 B（长任务期间模型定时调用为零）无法在当前链路上达成。

## 三、`google-q-dot/dsh-mcp-bridge` 审计

### 3.1 固定提交、许可证与依赖

| 项 | 值 | 来源 |
| --- | --- | --- |
| 仓库 | https://github.com/google-q-dot/dsh-mcp-bridge | 实测 clone |
| 提交 SHA | `427a3e6a09a44d45fa2dc050119d4a79240129d7` | 实测 `git rev-parse HEAD` |
| 提交时间 / 作者 / 主题 | 2026-11-30 09:05:25 +0800 / google-q-dot / `release: v1.3.0 — session hygiene defaults and operator customInstructions` | 实测 `git log -1` |
| npm 包 | `dsh-mcp-bridge-server` 1.3.0（`bin: dsh-mcp-stdio`） | 实测 `package.json` |
| 许可证 | **MIT**，`Copyright (c) 2026 MCP bridge contributors`；全文为标准 MIT 文本，允许商用、修改、再分发，需保留版权与许可声明 | 实测 `LICENSE` 全文 |
| 运行时依赖 | **零**（`package.json` 无 `dependencies`；`files` 只发 `index.js/src/bin/locale/docs`）；测试用 Node 内置 `node:test` | 实测 `package.json` |
| 引擎约束 | `node >= 20`；**`dsh >= 0.2.2-rc.1 < 0.3.0`** | 实测 `package.json engines` |
| 本机 DSH 版本 | `@deepseek-ai/dsh` **0.3.0-rc.5**（`<DSH_INSTALL>/resources/app/dsh/node_modules/@deepseek-ai/dsh`）→ **超出声明区间** | 实测 `package.json` + `--help` |
| 维护状态 | 单一作者 `google-q-dot`，最近提交即 v1.3.0（2026-11-30）；仓库无 `.github`（无 CI 配置）；自带 23 个 `test/*.test.js`（`node --test`）与 `check` 语法自检 | 实测文件清单 |

### 3.2 工具清单与映射（v1.3.0 实际注册 27 个 + 5 个可选）

规格文档写「声明的 26 个工具」；固定到 v1.3.0 后实测 `src/mcp-tools.js` 注册 **24 个基础工具 + 3 个子代理工具（`exposeSubagents` 默认开）= 27 个**，README 亦写 27。另 `src/zcode-tools.js` 在加载 `@local/dsh-workflow-zcode` 时追加 5 个（本机未装该插件）。差异已按实测记录，下表覆盖全部 27 + 5。

当前 `dsh-mcp` 侧工具（代码读取）：模块内共 **19** 个 `dsh_*`（`dsh_ready/delegate/follow` + 面板 5 个 + `sessions/list_models/run/start_task/get_task/jobs/doctor/capabilities/list_plugins/list_skills/refresh`）；纯 headless 基础模式为 11 个。

| # | 桥接工具（v1.3.0） | 当前 `dsh-mcp` 对应 | 标注 | 说明 |
| --- | --- | --- | --- | --- |
| 1 | dsh_list_workspaces | 无 | 仅原生桌面端支持 | dsh-mcp 用绝对 `cwd` + `scope_id` 定位，不做 workspace 注册 |
| 2 | dsh_create_workspace | 无 | 仅原生桌面端支持 | 同上；桌面 Host 的 workspace 注册表专属 |
| 3 | dsh_list_sessions | dsh_sessions | 已有 | 概念等价（列出可恢复会话） |
| 4 | dsh_get_session | dsh_get_task + dsh_jobs | 已有（部分） | 桥接返回宿主的被动状态/挂起交互；dsh-mcp 返回 job 状态与结果 |
| 5 | dsh_create_session | dsh_start_task | 可复用 | 桥接的 `reuseKey`/`ephemeral` 会话卫生策略值得借鉴（M15.3 会话归属） |
| 6 | dsh_cleanup_sessions | 无 | 仅原生桌面端支持 | 归档/物理删除原生会话，超出桥接层职责；不引入 |
| 7 | dsh_fork_session | 无 | 仅原生桌面端支持 | 原生会话分叉，headless 无对应语义 |
| 8 | dsh_rename_session | 无 | 不需要 | 标题管理，与 M15 目标无关 |
| 9 | dsh_archive_session | 无 | 仅原生桌面端支持 | 原生归档/置顶 |
| 10 | dsh_list_capabilities | dsh_capabilities + dsh_list_models + dsh_ready | 已有（部分） | 模型/代理预设/权限预设/会话斜杠命令目录 |
| 11 | dsh_configure_session | dsh_runtime_config（全局）+ 任务参数 | 可复用（适配） | 逐会话改模型/权限/plan 模式；dsh-mcp 目前是全局配置 + 每次派发参数 |
| 12 | dsh_send_message | dsh_run / dsh_delegate | 已有（语义不同） | 桥接是「对同一原生会话发一条用户消息并默认阻塞等回合」；dsh-mcp 是「提交一次性 headless 任务」 |
| 13 | dsh_wait_session | dsh_follow / dsh_get_task | 已有（轮询等价） | 桥接提供 `idle/input-required/timeout` 三态；dsh-mcp 只有 job 终态/挂起 |
| 14 | dsh_read_events | 无 | 可复用 | 按 seq 分页读事件流；dsh-mcp 只保留 6000 字符最终文本——**M15.3 事件接口的直接参考** |
| 15 | dsh_cancel_session | dsh_control(kill) / dsh_get_task 取消 | 已有（部分） | 桥接额外返回 `turnSettled`（取消后仍在收尾） |
| 16 | dsh_manage_queue | 无 | 不需要 | 桌面会话的排队提示编辑；dsh-mcp 有自己的任务队列 |
| 17 | dsh_list_commands | 无 | 仅原生桌面端支持 | 会话可用斜杠命令目录 |
| 18 | dsh_run_command | 无 | 不需要 | 执行斜杠命令（如 `/compact`、`/plan`） |
| 19 | dsh_list_pending_interactions | 无 | 可复用（核心） | **M15.4 关键**：列出挂起审批/提问（含已超时转 `continued` 的提问） |
| 20 | dsh_respond_interaction | 无 | 可复用（核心） | **M15.4 关键**：按 interaction id 答复审批（allowed-once/rejected/cancelled）或提问 |
| 21 | dsh_set_interaction_mode | 无 | 可复用（适配） | 按根会话绑定 auto/mcp/ui/auto-approve；dsh-mcp 无对应授权模型 |
| 22 | dsh_list_jobs | dsh_jobs | 已有（概念等价） | DSH 后台 job 与 dsh-mcp 的任务队列不是同一实体 |
| 23 | dsh_read_job_output | 无 | 仅原生桌面端支持 | 按字节偏移读后台 job 输出 |
| 24 | dsh_kill_job | dsh_control(kill) | 已有（部分） | 请求取消后台 job |
| 25 | dsh_list_subagents | 无 | 不需要 | 子代理树目录 |
| 26 | dsh_prompt_subagent | 无 | 不需要 | 向可续跑子代理发消息 |
| 27 | dsh_interrupt_subagent | 无 | 不需要 | 打断子代理 |
| 28-32 | dsh_zcode_list_runs / get_run / control_run / prune_runs / session_policy | 无 | 不需要 | 仅当 `@local/dsh-workflow-zcode` 存在；本机未安装 |

### 3.3 `bin/dsh-mcp-stdio.mjs` 断线重连与防重复回放（代码读取）

- **发现与重连**：每次重连都重新读 `<DSH_HOME>/mcp-bridge.json`（`--url/--token` > `DSH_MCP_URL/TOKEN` > discovery 文件），指数退避 + 抖动（base 500ms，上限 15s）；重连成功发出 `notifications/tools/list_changed` 与 `resources/list_changed`。
- **代理自持上游会话**：`initialize` 由代理本地应答，代理自己持有唯一上游 `mcp-session-id`，应用重启后原 `mcp-session-id` 失效时由代理重新握手（注释见文件头 24-31 行）。
- **no-duplicate-replay**：`REPLAY_SAFE_METHODS`＝`ping / tools/list / resources/* / prompts/list / logging/setLevel`；**`tools/call` 永不无条件重发**。`replayVerdict()`：幂等方法可重放；HTTP 404 或连接层未送达错误（`ECONNREFUSED/ENOTFOUND/EHOSTUNREACH/ENETUNREACH/EAI_AGAIN`）才可重放；其余（超时、连接中断、5xx）判为 `unknown`。
- **已送达但丢应答**：返回 JSON-RPC **`-32002`**，文案明确「可能已执行，因此未重试，请先核对会话」；同一消息最多重放 2 次（`MAX_REPLAYS=2`，`WeakMap` 计数），并在 `offlineGraceMs` 窗口内挂起等待重连。
- **转发预算**：默认 60s；对 `dsh_send_message(wait:true)` 与 `dsh_wait_session` 按该次调用的 `timeoutMs + 30s` 推导，上限 15 分钟。凭据/主机不匹配用 `-32001`，离线用 `-32000`。
- **缺口（对本项目的影响）**：该去重是「单进程内 + 单条连接」的，代理重启后 pending 队列不落盘；没有事件 ID / `afterSeq` 的持久化确认语义。M15.3 要求的「事件落盘、按确认进度补取、旧事件不得覆盖终态」仍需自研。

### 3.4 会话归属、回环鉴权与凭据保存（代码读取）

| 关注点 | 实现 | 评价 |
| --- | --- | --- |
| 会话归属 | 所有会话类工具都要求显式 `sessionId`；通过宿主服务 `sessionController.resolveAgent / sessionPersistence.stat / sessions.state` 解析与校验；`rootIdOf()` 回溯子代理的根会话；生命周期层对 `reuseKey` 复用、`ephemeral` 跟踪做精确存在性检查 | 归属校验依赖宿主服务，**没有引入跨项目授权**：持有 token 的本地客户端可驱动宿主可见的任意会话 |
| 回环端点 | 只绑 `127.0.0.1`；`Host` 头必须在 `127.0.0.1:<port>/localhost:<port>/[::1]:<port>` 白名单；带 `Origin` 时必须为本地源；bearer token 32 字节随机，`timingSafeEqual` 比较；仅 `GET /healthz` 免鉴权 | 设计正确，值得照搬（DNS rebinding 与浏览器跨源都挡住） |
| 凭据保存 | discovery 文件 `<DSH_HOME>/mcp-bridge.json` 原子写入、mode `0600`；token 优先取显式配置，其次复用文件中已有 token，否则新生成；卸载时仅当 `instanceId` 仍是自己才删除；状态文件 `mcp-bridge-state.json` 同为 `0600`（`modes/reuseKeys/tracked`） | 可用；但 token 为**明文文件**，同用户进程可读写；本项目需保持自身「凭据不入日志/报告」规则 |
| 交互模式与挂起 | `interaction-gate`：每根会话绑定模式（`auto/mcp/ui/auto-approve`）；挂起审批/提问以 `randomUUID()` 作为 interaction id 存内存 Map，`respond()` 按 id 结算，`AbortSignal` 触发即结算为 `cancelled`；审批结果仅 `allowed-once/rejected/cancelled`；`auto-approve` 只覆盖审批，从不代答提问；宿主 `approval policy=never` 会先于监听器拒绝 | 状态机清晰，可直接作为 M15.4 的语义参考；**缺失**：审批与「项目/任务/操作内容摘要/有效期」的绑定、重启后挂起交互的恢复（`pending` 全在内存，重启即丢） |
| 常驻形态 | 桌面 Host 进程内插件，随 Host 生命周期存在；卸载即端点消失 | 需要用户长期开着桌面端，且要改用户 profile |

### 3.5 复用 / 适配 / 自研建议

| 部分 | 建议 | 理由 |
| --- | --- | --- |
| stdio 代理的失败分类与重放判定（`isReplaySafe`/`replayVerdict`/`-32002`/`-32001`） | **直接复用（MIT 移植到 Python）** | 与本项目「已发送但无回执保持待核对、禁止换后端重放写入」的规则完全一致；体量小、无依赖 |
| 回环鉴权组合（Host/Origin 白名单 + `timingSafeEqual` + 0600 discovery + token 复用 + 条件 teardown） | **直接复用（MIT）** | 若 M15.5 需要本地 HTTP 端点，这是最低安全基线；保留版权声明 |
| `interaction-gate` 的挂起/结算/取消语义与四态交互模式 | **适配** | 状态机可照搬，但必须叠加本项目的授权绑定（请求 ID + 项目 + 任务 + 操作摘要 + 有效期）与持久化 |
| `dsh_read_events` 的按 seq 分页事件模型 | **适配** | 作为 M15.3 事件结构与 `afterSeq` 补取的参照；但 DSH headless 的 JSONL 事件与宿主事件模型不同，需自建映射 |
| 27 个桌面端会话管理工具（workspace/session/fork/archive/command/zcode 等） | **不自研、不引入** | 与 M15 目标（事件、审批、执行端选择）无交集，且与现有 19 个工具职责重叠，增加暴露面 |
| 常驻桌面插件本体 | **不作运行时依赖** | 见 3.6 |
| 事件持久化/去重/终态保护、预算自主化、执行端选择（Auto/Native/Headless） | **自研** | 桥接层没有这些语义；且必须与本项目的 `scope_id`/`run_id`/`job_id`、policy 与预算模型对齐 |

### 3.6 若引入桌面插件，必需的前置条件

1. **版本兼容**：`engines.dsh` 只声明 `>=0.2.2-rc.1 <0.3.0`，本机为 `0.3.0-rc.5`；必须先实测或放宽区间，否则只能声明不支持。
2. **授权模型**：插件按 Host 可见性暴露任意会话，没有项目级隔离；必须以本项目 `policy` + `scope_id` 作为前置门，禁止直通。
3. **安装与默认值**：不得默认装入用户 profile（`profiles/desktop/cordis.patch.yml` / `package.json` bundles 属用户私有配置），只能由用户显式安装。
4. **常驻与凭据**：<DSH_HOME>/mcp-bridge.json 明文 token、0600；必须确认无其他用户进程可读，并把该路径纳入脱敏清单。
5. **审批绑定**：插件的挂起交互不与项目/任务绑定，且重启即丢；接入前必须先落到本项目的审批记录里。
6. **回退**：插件不可用（未装、被禁、版本不匹配、Host 未运行）时必须能无损回退到 headless，不得留下半开端点。

## 四、本机 DSH 原生结构（只读）

### 4.1 发现与版本（实测）

- `dsh_mcp.discovery.discover()` 本次返回 `ready=false`，`errors=[multiple_cli, confirm_node]`，`home_source=environment`，`home=<DSH_HOME>`；原因是 `%USERPROFILE%\.dsh-mcp\selection.json` 不存在，多候选无法自动确认（`errors` 属预期诊断，非故障）。
- 环境变量：仅 `DSH_HOME` 已设置（值脱敏）；未设置任何 `DSH_MCP_CLI_JS/NODE/WINDOWS_EXE/POLICY`。
- 实际 CLI：`<DSH_INSTALL>\resources\app\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js`（`@deepseek-ai/dsh` **0.3.0-rc.5**）；Node：PATH 上的 `node.exe` v24.21.0（`%USERPROFILE%\.ai-manager\runtimes\node\24.21.0`）。
- `%USERPROFILE%\.dsh` 顶层 38 项（`profiles/`、`sessions/`、`mcp-bridge/`、`mcp-bridge-dev/`、`storages/`、`logs/`、`skills/`、`.credentials.yaml` 等）。**桌面端未安装 `dsh-mcp-bridge`**：`profiles/desktop/package.json` 的 `dependencies` 21 项与 `dsh.profile.bundles` 26 项均无该包，`<DSH_HOME>/mcp-bridge.json` 不存在。
- `profiles/` 下 4 个 profile：`acp`、`desktop`、`headless`、`web`（`acp` 为已存在目录，实测 `dsh --profile acp --help` → 「Serve automation clients over Agent Client Protocol stdio」）。

### 4.2 CLI 能力（实测 `--help`）

| 子命令/能力 | 实测输出要点 | 与 M15 的关系 |
| --- | --- | --- |
| `dsh headless`（`--profile headless`） | 「Answer one task and exit」；`--json` 输出 JSONL 运行事件；`--session-id` 采用已持久化会话（未知 id 报错）；`--permission-mode`；`--approval-policy`（仅 `ask`/`never`）；`--add-dir` | 现有委派链路；**无交互答复通道** |
| `dsh --profile acp` | ACP stdio 服务，直到客户端断开；包 `@deepseek-ai/dsh-acp`（lib/index.js，55KB） | M15.5 双向执行端候选 |
| headless JSONL 事件类型（`dsh-headless/lib/json-stream-*.js`） | `turn/start`、`step/start`、`assistant/attempt`、`assistant/message`、`tool/call`、`tool/result`、`step/end`、`turn/end`、`session/event`；序列化字段 `session/status/text/thinking/tool_call/tool_result/final` | 可作为 M15.3 事件源（进程存活期间流式） |
| ACP 能力（`dsh-acp` 源码） | `agentCapabilities.sessionCapabilities = { close, list, resume }`（**无 load/fork**）；`promptCapabilities.image`；agent→client 仅 `session.requestPermission` 与 `session.update`；`ctx.on('approval/request')` 存在；未发现 user-question 往返 | 审批往返可用；**接管已打开的桌面会话不可用** |

### 4.3 配置键名（只读键名，值为类型）

- `profiles/desktop/cordis.patch.yml`：18 条行，字段 `id/name/config/disabled`。涉及模型与权限的行：`llm-pi-ai`（`providers`）、`agent-default-model`（`provider/model/reasoningEffort`）、`llm-deepseek`、`llm-deepseek-account`、`permission`（`presets/defaultPreset`）、`agent-preset-registry`、`plugin-market`（`indexes`）、`windows-mcp-bridge`（`serverName/transport/command/args/toolCallTimeoutMs/failOnStartupError/reconnect/env`）、`image-gen`、`agency-agents`、`ui-*`；`thinking-effort`、`dsh-better-reasoning-effort`、`blender-studio` 为 `disabled: true`。
- `profiles/headless/cordis.patch.yml`：2 条 `id`（`llm-pi-ai` 含 `providers`、`credentials`）。`profiles/headless/package.json` bundles＝`@deepseek-ai/dsh-base`、`@deepseek-ai/dsh-headless`，`dependencies=[]`。
- `profiles/acp/package.json` bundles＝`@deepseek-ai/dsh-base`、`@deepseek-ai/dsh-acp-app`；其 `cordis.patch.yml` 与 desktop 共用 provider 键结构（`providers.<name>.apiKeyEnv/baseURL/models/model.contextWindow/input/reasoningEfforts/maxTokens`）——**只读取了键名，未取任何 API key 值**。
- `<DSH_HOME>/mcp-runtime-config.json` 键：`permission_mode`、`superagent`、`follow_host_cwd`、`agent_preset`、`session_mode`、`context_compact_mode`、`read_token_budget`、`write_token_budget`、`queue[…]{provider,model,weight,enabled,reasoningEffort}`。
- `<DSH_HOME>/sessions/`：17 个项目目录、40 个会话条目；**原生会话不是 SQLite**，而是 `session.v4.jsonl.zstd`（压缩 JSONL，目录名含项目路径转义）。
- SQLite 表结构（仅表名/列名/行数，未读任何行内容）：`<DSH_HOME>/mcp-bridge/jobs.sqlite` → 表 `jobs`（19 行，列 `id,state,ts,data`）；`<DSH_HOME>/mcp-bridge/tasks.sqlite` → 表 `tasks`（18 行，列 `cwd,task_id,session_id,managed,updated,turns,archived`）；`<DSH_HOME>/mcp-bridge/sessions/` 3 个条目。

## 五、两项分离验证

### 5.1 验证 A：DSH → 桥接层

| 接口 | 持续事件流 | 维护原生会话 | 暂停等待审批/提问并接收答复 | 证据 | 状态 |
| --- | --- | --- | --- | --- | --- |
| headless CLI（`--json`，现用） | 是（JSONL，仅进程存活期间；`turn/*`、`step/*`、`tool/call|result`、`assistant/*`） | 是（`--session-id` 复用；dsh-mcp 已用） | **否**（`--approval-policy` 只有 `ask`/`never`，无答复输入通道；dsh-mcp 固定传 `never`） | 实测 `--help`；代码读取 `server.py:482-484`；`dsh-headless` 源码 | 已验证（事件流/会话）；**不支持**（交互） |
| ACP（`dsh --profile acp`） | 是（`session/update` 通知） | 部分（`sessionCapabilities: close/list/**resume**`，**无 load**，不能接管已打开的桌面会话） | **审批：是**（`session.requestPermission`，outcome `allowed-once/rejected/cancelled`）；**提问：未见**（源码无 user-question 往返） | 实测 `dsh --profile acp --help`；代码读取 `dsh-acp/lib/index.js` | 已验证（能力存在）；端到端未跑 |
| 桌面端 loopback 插件 `dsh-mcp-bridge` | 是（SSE + `tools/list_changed`，设计如此） | 是（宿主原生会话） | 是（挂起审批/提问 + `dsh_respond_interaction`） | 源码/README；**本机未安装该插件**（无 `mcp-bridge.json`，不在 profile 依赖） | **未验证**（能力仅来自上游源码，不是本机实测） |

**验证 A 结论**：当前本机可用的 DSH 侧接口只有 headless 与 ACP 两条。headless 提供事件流和会话复用，但没有交互答复通道；ACP 提供审批往返与 `resume`，但**不能接管已打开的桌面会话**（无 `session/load`），也没有提问往返。「桌面会话 + 常驻事件推送 + 双向审批」的组合，在本机只存在于未安装的第三方插件中，状态为未验证。

### 5.2 验证 B：桥接层 → Antigravity 原对话唤醒

| 宿主形态 | 结论 | 原因与证据（实测只读） |
| --- | --- | --- |
| **App**（Antigravity 2.0 桌面端） | **不支持** | 内置 `hooks.md` 明确：hook 只有 `type: command`、**同步执行且阻塞 agent loop（「no async execution」）**，无 HTTP/prompt hook；`SessionStart/PreToolUse/PostToolUse/PreInvocation/PostInvocation/Stop` 全部只在**当前回合进行中**触发；`Stop` 的 `decision:"continue"` 与 `PostInvocation` 的 `terminationBehavior:"force_continue"` 只能在回合即将结束时由**该回合自己的 hook** 使用，外部进程无法在回合结束后触发它们。本机 `conversations` skill 文档列出的 `ConversationService`（Connect HTTP+JSON，需要 `ANTIGRAVITY_LS_ADDRESS` 与 CSRF token）只有 `CreateConversation / ListConversations / GetConversation / UpdateConversation / DeleteConversation`，**没有「向已有会话追加一条用户消息」的方法**；能带初始 prompt 的只有 `CreateConversation`＝新开对话（按 M15 规则不算唤醒）。 |
| **IDE**（antigravity-ide） | **不支持** | 接口面与 App 相同：`%USERPROFILE%\.gemini\antigravity-ide` 下只有 `mcp_config.json`（23 字节，无 server），无独立注入通道；hooks 契约同 `hooks.md`（其 `transcriptPath` 用 `antigravity-ide/` 目录）。 |
| **CLI**（antigravity-cli / `language_server agentapi`） | **未验证** | PATH 上无 `antigravity`/`antigravity-cli`/`agy`/`gemini`；`%USERPROFILE%\.gemini\antigravity-cli` 仅有空 `skills/` 目录；`%USERPROFILE%\.gemini\antigravity-acp\conversations` 有 20 个文件（独立于 App 会话库，App 侧 `antigravity/conversations` 510 条、`brain` 170 个目录），说明 ACP 会话是另一套存储；`%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe` 与 `agentapi.bat` 存在，但未做任何调用（属于会改变状态的操作，超出本次只读范围）。 |

**验证 B 结论**：按定义（「桥接层主动唤醒正确的原对话并让它继续」），**App 与 IDE 均不支持**；CLI 保持未验证。可用的替代机制只有两类，且都不等于异步推送唤醒：

1. **回合内阻塞/长轮询**（推断，基于 hook 与 MCP 同步语义）：模型在本回合内调用一个阻塞的桥接工具（现成的 `dsh_delegate`/`dsh_follow`，或专门的 `dsh_wait_events`），事件在等待窗口内到达即作为工具结果返回，模型自然继续。这解释了 `agy-powertools` 的「external-wakeup」实现方式（PreToolUse 记录 owner claim + 阻塞式 `external_wait_workers`），也解释了内置 `swarm` 的唤醒（成员停在 `swarm_wait` 里等 `@mention`）。受宿主单次调用时限约束（桥接代理默认 60s，等待类工具可推导到 15 分钟上限）。
2. **回合结束当下的 hook 续跑**：`Stop` 返回 `continue` 或 `PostInvocation` 返回 `force_continue`，可以把回合再延长一次，但必须在回合结束的那个瞬间由 hook 同步决定，且 hook 有 `timeout`（默认 30s）。

因此 M15.3 的回传设计必须落在设计文档已列的第二档：「在宿主允许的调用时限内等待事件，结束前返回最新状态；仍未完成时持久化待取结果 + 面板提示 + 下次原会话交互取回」，**不得声称异步唤醒**，也不得用新建对话模拟。

## 六、推荐架构路线

| 层 | 路线 | 说明 |
| --- | --- | --- |
| 执行端（M15.5） | **headless 保持默认**；新增 **ACP 适配器**（Python，stdio ACP 客户端）作为可选双向执行端 | ACP 的 `session/requestPermission` 正好覆盖审批往返，`session/update` 覆盖事件流，`resume` 覆盖续跑；代价是 ACP 不能接管已打开桌面会话，且缺提问往返 |
| 事件（M15.3） | **自研**事件表 + 复用桥接的「已送达但无回执」语义 | `event_id`、`run_id`/`task_id`、`seq`、`type`（progress/input-required/approval/blocked/completed/failed/cancelled）、`ts`、`payload_ref`、`delivered/acked`；headless JSONL 的 `turn/*`、`tool/*` 映射到上述类型 |
| 去重与重放 | **直接复用** `isReplaySafe`/`replayVerdict`/`-32002` 语义（MIT 移植） | 幂等方法可重放；`tools/call` 只在前述「可证明未送达」条件下重放；其余标为「结果未知，先核对」 |
| 回传（M15.3） | **有界等待 + 持久化待取** | 工具返回最新状态并说明「结果已持久化，可用 `dsh_follow`/面板取回」；删除「强制模型循环 `dsh_follow`」的插件引导文案 |
| 审批（M15.4） | **适配**桥接的 interaction gate 状态机，叠加本项目授权绑定 | 请求 ID + 项目 + 任务 + 操作摘要 + 有效期 + 答复者 + 实时授权复核；拒绝/超时/断线/撤销/重复答复均不放行；先做模拟执行端 |
| 本地端点（若需要） | **直接复用**回环鉴权组合 | 绑 `127.0.0.1`、Host/Origin 白名单、`timingSafeEqual`、文件 `0600`、token 复用、条件 teardown |
| 桌面插件 | **不纳入默认安装**；仅做能力探测与告知 | 版本区间、授权模型、凭据与常驻成本都不满足现阶段前置条件 |

## 七、给 M15.3–M15.5 的具体建议

**M15.3（事件）**
1. 先落事件表与状态机（持久化 + 顺序检查 + 最小去重 + 终态保护），再改工具返回值；事件表与 `jobs.sqlite` 同库不同表，单独存「通知送达」状态。
2. headless JSONL → 事件映射固定表：`turn/start`→progress、`tool/call`→progress（不携带参数正文）、`tool/result`→progress、`turn/end`→completed/failed；缺失 `turn/end` 一律进「待核对」。
3. 长于等待窗口的任务用「有界等待 + 待取结果」验证；验收指标同时记录**模型调用数**与**新增会话数**（两者都应与其上限一致）。三个并行目标只汇总一次终态。
4. 同步修改 `plugins/antigravity/context.py` 的 GUIDANCE 与 SKILL，去掉「dsh_follow until terminal」的强制循环措辞。

**M15.4（双向交互）**
1. 先用模拟执行端覆盖允许/拒绝/超时/取消/内容变化/跨项目答复/两端同时答复/过期答复（tasks.md 已要求）。
2. 真实双向端优先用 ACP 适配器：把 `session/requestPermission` 映射为审批请求，把 `optionId`（`allow-once` 等）映射为 `allowed-once/rejected/cancelled`；提问类目前 ACP 无对应，需明确声明「不支持提问往返」。
3. 审批记录必须落盘并可重启恢复（桥接插件把 pending 放内存，重启即丢，不能照搬这一点）。

**M15.5（执行端选择）**
1. 能力矩阵按「已连接 / 可执行 / 可审批 / 可回到原会话」四列分别探测，`Auto` 的选择理由要可回显。
2. 桌面端只做「探测 + 明确告知未安装/版本不匹配」，不自动安装；本机实测版本 `0.3.0-rc.5` 已超出插件声明区间。
3. 派发前断开允许回退 headless（须能力等价且未发送）；派发后无回执一律「待核对」，禁止换后端重放写入。

## 八、风险与回退

| 风险 | 现象 | 预防 | 回退 |
| --- | --- | --- | --- |
| 误把「面板刷新 / 新开会话」记作唤醒 | 报告通过但模型并未继续 | 验收双指标：新增会话数=0、模型定时调用=0；`ConversationService` 的 `CreateConversation` 直接判失败 | 回退到「有界等待 + 待取结果」 |
| 写权限放大 | 本机 `superagent=true` 时 `write=true` 委派使用 `danger-full-access` | M15.2/M15.5 变更前保持现状，不新增自动放宽 | 恢复配置备份，停止新派发 |
| 交互答复越权 | 答复作用于错误请求/项目，或取消后迟到批准生效 | 审批绑定请求 ID+项目+任务+操作摘要+有效期，答复时复核 | 立即停止事件投递，保留待答复状态 |
| 第三方插件风险 | 常驻回环端点 + 明文 token + 全量会话暴露 | 不默认安装；如需引入先满足 3.6 六项前置 | 卸载插件，回退 headless |
| 版本漂移 | DSH 升级后 headless 事件或 ACP 能力变化 | 能力探测 + 版本写入回传 | 声明受限并保留手动查询入口 |

回退总则沿用设计文档：分别控制预算、原生执行与回传路径；出现跨会话误投、重复写入或审批异常时先停新派发与事件投递，核对在途任务并保留待答复状态；恢复旧配置与 headless 手动查询时不重放旧作业、不清空用户会话。

## 九、局限与未验证项

- 未做任何真机模型调用；M15.1 要求的「临时项目基线样本」以单测基线与既有实机记录代替，四类任务的轮询/会话/预算数值来自代码读取，**未新增真机计时**。
- 桌面端插件 `dsh-mcp-bridge` 未安装，其全部能力结论来自上游源码与 README，非本机实测。
- ACP 适配未端到端运行；`session/requestPermission` 的实机行为、时限与取消语义待 M15.4/M15.5 验证。
- Antigravity CLI（`antigravity-cli`）未安装，路径保持未验证；`ConversationService` 与 hooks 的结论来自本机内置文档与配置，未做接口调用（调用会改变宿主状态）。
- Antigravity MCP 工具调用的实际最长等待/超时上限未测（决定「回合内长轮询」能用多长窗口）。

## 附录：本次证据来源与脱敏自检

- 证据命令（均在 `<TEMP>`/`.tmp` 下的只读脚本执行）：`git clone --depth 1`（审计副本位于 `.tmp/dsh-mcp-bridge-audit`）；`python -m unittest tests.test_m10`；DSH CLI `--help` 系列；只读目录/键名/SQLite schema 扫描。
- 未读取、未写入任何 API key / token / 密码 / 聊天正文；SQLite 仅取 `sqlite_master`、`PRAGMA table_info` 与 `COUNT(*)`。
- 脱敏自检：全文正则扫描密钥前缀（`sk-`、`ghp_`）、Windows 用户目录前缀、本机真实用户名、`token=`/`bearer` 形态、URL 内嵌凭据、`apiKey`/`password` 赋值、`.credentials` 内容与长十六进制串；命中项逐条复核（唯一命中为固定提交 SHA，属公开标识）。
