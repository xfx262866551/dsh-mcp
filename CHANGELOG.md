# 变更记录 / Changelog

本项目遵循语义化版本预发布编号。所有版本均采用 [MIT 许可证](LICENSE)，版权归属 xfx262866551。

## 2.1.0rc13（候选版 / Release Candidate）— 插件版本 0.11.0 — 2026-12-26

- M26 为 Codex 增加三档权限。默认保留临时只读评审（`read-only`），控制台可选择工作区写入（`workspace-write`）或全权限（`danger-full-access`），实际权限受 `policy.json` 上限约束。
- 获准后，Codex 可在指定工作区执行命令、修改文件，并通过 `codex exec resume` 继续原会话。
- 仅在全权限模式下显式开启控制台的 `codex_allow_network_env`，Codex 才会继承本机 `git` 和 `gh` 环境。默认关闭。

## 2.1.0rc12（候选版 / Release Candidate）— 插件版本 0.10.1

- 修复源码包自测依赖内部文档的问题。公开测试核对实际导出的文档和代码，内部架构文档仍由工作区检查。
- 临时 DSH 和 Codex 不再写入结果摘要。兼容模式可在原桥接进程的内嵌面板复审。严格隔离不再保存新摘要。旧临时摘要不展示，未清除已有记录。
- 环境变量 `DSH_MCP_CODEX_EXE=off` 强制停用 Codex，控制台指定路径也不会覆盖。
- 剪贴板不可用时，复审指令在可聚焦的对话框中显示。按 Esc 后返回原任务详情。

## 2.1.0rc11（公开预览 / Public Preview）— 插件版本 0.10.0 — 2026-12-26

- **权限、目录绑定与配置收敛**：限制跟随目录范围，插件目录启动时改为会话钩子按项目与作用域短时绑定；统一实时权限、会话隔离、压缩模式和工具选择，Superagent 受面板及策略双重约束；插件使用自身版本号。
- **托管会话回收站与永久清理**：支持单条/批量、按日期选择移入回收站、还原及永久清除 MCP 托管会话与关联历史，保留 DSH 原生对话。
- **Codex 执行助手与实时设置**：新增独立只读评审执行助手（`executor=codex`）及助手标识；「实时配置」新增 **Codex 执行助手设置**（启用开关、从 `CODEX_HOME/models_cache.json` 只读生成的模型下拉框+自定义兜底、推理档位、超时上限、`codex.exe` 路径覆盖与安全校验），保留 `--ignore-user-config`、`read-only`、`--ephemeral` 与密钥隔离。
- **一键独立控制台、健康点与摘要留存**：新增 `dsh-mcp dashboard --open`（自动读取插件 `mcp.json` 白名单环境变量并打开浏览器）；模型队列新增通道健康状态点（正常/冷却/失败/无样本）及成功率/平均耗时/最近错误提示；作业列表与详情展示耗时和进行中静默秒数；新增可选开关 `save_result_summary`（默认开启，脱敏截断 ≤2000 字符随作业保存，随回收站永久清除一并删除）。
- **分发与 CI 修复**：`.github/workflows/windows.yml` 对含 `rc`/`alpha`/`beta` 的 tag 自动标记 GitHub Release 为 `prerelease: true`；`ops/release.py` 打包自动回退隔离构建。

## 2.1.0rc10（公开预览 / Public Preview）— 插件版本 0.9.0 — 2026-12-26

- **发布白名单补齐**：`ops/release.py` 白名单纳入 `dsh_mcp/acp.py` 与 `tests/test_m16_wiring.py`（共 **99** 个文件 / 28 个模块），修复 `tests.test_m3.Candidate.test_public_tree` 因缺少 `tests/test_m16_wiring.py` 导致的失败。
- **控制台版本栏与「检查更新」**：控制台顶部展示桥接、插件、DSH CLI 与数据库 schema 版本，新增「检查更新」按钮；结果缓存于独立文件 `DSH_HOME/mcp-bridge-dev/update-check-cache.json`（不写入 `mcp-runtime-config.json`，不改动策略）；版本比较兼容预发布（如 `2.1.0rc10 > 2.1.0rc9`）；按安装方式（wheel / editable / source / 插件包）给出可复制的升级命令；只提示与复制，不自动覆盖运行中的进程或文件；离线/限流降级为 `offline` / `rate_limited`。新增 `dsh-mcp --version`。
- **审批/提问与事件流接线**：插件模式新增 MCP 工具 `dsh_list_pending_interactions`、`dsh_respond_interaction`、`dsh_read_events`；`dsh_follow` 支持 `after_seq` 增量事件（返回 `next_seq` / `has_more`），等待人工答复的作业状态为 `input_required`。
- **可选实验 ACP 适配器**：新增 `dsh_mcp/acp.py`（ACP JSON-RPC 2.0 stdio 适配），默认关闭且未做真机桌面验收，仅在 `backends.select_backend(..., allow_unverified=True)` 显式允许时启用，未验证时返回 `backend_unverified`。
- **文档**：`README.md` / `README.en.md` 新增 22 个 MCP 工具清单（始终注册 / `DSH_MCP_CAPABILITIES=1` / 插件模式 / app-only）、控制台版本栏与检查更新、审批与事件工具、可选 ACP 说明、FAQ 与错误码表、升级前备份与安全回滚步骤；`docs/reports/oss-readiness.md` 与 `docs/state/FEATURES.md` 同步最新状态。

## 2.1.0rc9（公开预览 / Public Preview）— 插件版本 0.9.0

- **真机实测与并发竞态修复**：修复作业终态锁误吞 `interaction_*` 交互审计事件的问题（`dsh_mcp/events.py`）；在 `dsh_mcp/server.py` 增加 `settling` 保护，兼顾先提交 `jobs.sqlite` 的崩溃一致性与消除 Windows `WinError 32` / `turns=None` 竞态。

- **自主预算与旧配置兼容（M15.2）**：新装（无 `mcp-runtime-config.json`）默认 `read_token_budget=0`、`write_token_budget=0`，即自主模式（仅取消桥接层固定默认上限，仍上报用量）；升级缺少预算字段的旧配置保留原有效上限 `100000 / 300000`；配置损坏或含未知键时以 `status="invalid"` 保守回落 `100000 / 300000`，并返回脱敏 `error`/`warning`，绝不静默放宽为不限。
- **持久化事件流与长等待（M15.3）**：`tasks.sqlite` 升级至 `SCHEMA_VERSION = 3` 并启用 `PRAGMA journal_mode=WAL` 与 `busy_timeout=15000`（连接超时 15s，热路径不再无谓执行 `BEGIN IMMEDIATE`/DDL）；新增 `dsh_mcp/events.py` 持久化 `seq` 事件流（幂等去重、游标分页、终态锁定、作用域隔离），`append_event` 对 `locked`/`busy` 做有限重试；`dsh_delegate` / `dsh_follow` 支持最长 `120s` 的回合内单次长等待，并行目标只汇总一次终态，旧短轮询参数保持兼容。修复跨作用域 `event_id` 冲突问题：不泄露对方 `seq`，冲突写入显式拒绝 `scope_conflict`。
- **双向审批与提问状态机（M15.4）**：新增 `dsh_mcp/interactions.py`，持久化审批/提问状态机（pending/approved/denied/answered/expired/cancelled），强制作用域、目录与任务绑定，跨项目或过期答复一律拒绝；跨作用域/目录/任务不匹配统一返回 `ok=False, reason="not_found"` 且不回传目标 `status`/`consumed`（防存在性探测）；`cancel_interactions` 必须显式传入作用域（或 `allow_all_scopes=True`）；拒绝 `nan`/`inf`/`-inf` 等非有限浮点；SQLite `locked`/`busy` 有限重试并返回结构化错误；批准一次性消费（`consume_approval`），重复消费返回 `already_consumed`，状态变化与事件流联动。
- **执行端能力矩阵与安全重放（M15.5）**：新增 `dsh_mcp/backends.py`，提供 headless（默认启用）/ acp / native 能力矩阵与派发前选择（`auto` 只选已验证执行端，未验证路径需显式启用，绝不静默降级）；显式指定未验证执行端时默认返回 `backend_unverified`，仅在显式传 `allow_unverified=True` 且可用、能力满足时允许并标记 `experimental=True`；`-32002` 归入 `AMBIGUOUS_OUTCOME_CODES`（不视为未送达，写入类保持 `pending_reconcile`）；回环 `Origin` 与 `Host` 按 scheme 默认端口规范化后校验 `(hostname, port)` 完全一致。
- **恢复与隔离验证（M15.6）**：新增 `tests/test_m15_recovery.py`，覆盖 5 类崩溃点恢复、重复/乱序/缺失/迟到事件注入与同一项目双对话并发隔离。
- **M15 收口与验收（M15.7 / M15.8）**：`ops/release.py` 白名单纳入 `dsh_mcp/events.py`、`interactions.py`、`backends.py`、5 个 `tests/test_m15_*.py` 与 M15 报告；插件技能与控制台引导同步自主预算语义与单次长等待建议；新增脱敏验收报告 [docs/reports/m15-acceptance.md](docs/reports/m15-acceptance.md) 与可行性报告 [docs/reports/m15-feasibility.md](docs/reports/m15-feasibility.md)。
- **第三方致谢**：事件分页模型、interaction gate 状态机、执行端重放判定与回环鉴权校验参考并改编自 MIT 许可的 `google-q-dot/dsh-mcp-bridge`（固定提交 `427a3e6a09a44d45fa2dc050119d4a79240129d7`，Copyright (c) 2026 MCP bridge contributors），`dsh_mcp/events.py`、`dsh_mcp/interactions.py`、`dsh_mcp/backends.py` 文件头保留完整逐字 MIT 许可全文（含免责条款）。
- **CI Release 作业**：`.github/workflows/windows.yml` 的 `on.push` 增加 `tags: ['v*']`，新增 `release` 作业（`needs: verify`、`if: startsWith(github.ref, 'refs/tags/v')`、`permissions: contents: write`），用 `ops.release` 生成干净源码 zip、wheel 与 `SHA256SUMS.txt`，再用 `ops.m0_package` 生成反重力插件目录并打成 `dsh-mcp-antigravity-plugin.zip`，把其 SHA-256 追加进 `SHA256SUMS.txt`，最后用 `softprops/action-gh-release@v2` 发布。原有 `verify` 作业保持不变。
- **升级文档**：`README.md`、`README.en.md` 补充升级步骤（`pip install -U .` 与 `python -m ops.m0_package <现有插件目录> --upgrade`）；说明旧版回滚读取新版 `mcp-bridge-policy.json` 会 fail-closed 拒绝未知键，`mcp-runtime-config.json` 校验失败时控制台显示显式警告横幅，tag 触发的 GitHub Release 自动附带 wheel、插件 zip 与 SHA256。
- **测试与发布白名单**：新增 `tests/test_m14.py`（依赖元数据、单一版本来源、插件打包与 `--upgrade`、工作流解析与 `release` 作业、`ops/release.py` 白名单完整性），并把 `tests/test_m14.py` 加入 `ops/release.py` 白名单。
- **文档修正**：`docs/reports/m3.md` 标题的当前版本引用由 `2.1.0rc1` 更正为 `2.1.0rc8`，历史验证记录未改动。

## 2.1.0rc8（公开预览 / Public Preview）— 插件版本 0.9.0

DeepSeekRuntime 的 Windows MCP 桥接候选版本（Python >= 3.12，Windows 专用）。DeepSeekRuntime 与 Node.js 需另行安装，本包不捆绑 DSH 二进制或模型凭据。

### 核心能力 / Highlights

- **桥接与运行环境隔离**：通过 stdio 提供 `dsh-mcp serve`，`dsh-mcp doctor` 支持静态检查、隔离探测（`--probe`）、运行时路径选择与持久化；会话与作业默认存放于 DSH_HOME 下的 `mcp-bridge-dev` 子目录。
- **基础工具集（默认 6 个工具）**：`dsh_run`、`dsh_start_task`、`dsh_jobs`、`dsh_get_task`、`dsh_sessions` 等任务派发、进度查询、取消与会话恢复能力，支持稳定 `task_id`、目录冲突排队与模型故障切换（详见 [M2.1](docs/reports/m21.md) 与 [候选检查](docs/reports/m3.md)）。
- **能力清单与原生插件门禁（M2.2）**：`DSH_MCP_CAPABILITIES=1` 启用 5 个只读清单工具；headless 原生插件要求精确版本锁定、本机策略 `native_plugins` 授权与请求级声明，支持启动回执核验（见 [M2.2 实测记录](docs/reports/m22.md)）。
- **成本路由（M4）**：基于本机价格表的 `economy` 经济模式，按已报告用量估算成本，不做质量评估（见 [M4 对照记录](docs/reports/m4.md)）。
- **并行 Git 工作树（M5）**：可选 `worktree=true` 隔离目录与索引，支持本地 `worktree review` / `worktree apply --approve` 审阅应用流程（见 [M5 验收](docs/reports/m5.md)）。
- **有限自动纠错（M6）**：默认关闭，支持 `verify_files` / 已授权测试套件驱动的有限修复轮次与软预算控制（见 [M6 记录](docs/reports/m6.md)）。
- **上下文压缩与记忆隔离（M7）**：支持阈值提示/强制交接/自动摘要轮换与 `memory_isolation=strict` 会话隔离（见 [M7 记录](docs/reports/m7.md)）。
- **本地可视化面板与反重力内嵌面板（M8 / M9）**：本机只读 Dashboard（`python -m dsh_mcp dashboard`）与 Antigravity MCP Apps 进度卡片（见 [M8](docs/reports/m8.md)、[M9](docs/reports/m9.md)）。
- **Antigravity 插件 0.9.0 与自主委派（M10）**：完整插件在 6 个基础工具之外提供 `dsh_ready`、`dsh_delegate`、`dsh_follow` 三个委派入口，支持目标拆分、作用域跟踪与验收交接（见 [M10 说明](docs/reports/m10.md)）。
- **控制台实时配置与模型权重队列（M11）**：Antigravity 原生内嵌 DSH 控制台支持实时修改权限、Superagent、DSH 模式预设、会话与压缩模式及推理强度，免查看码直读 compat 记录；服务商与模型权重队列按权重优先调度并自动顺延；`follow_host_cwd` 自动放行当前打开项目，空闲态策略热重载（配置存于 `DSH_HOME/mcp-runtime-config.json`，不改动 DSH 原生配置）。

### 已知边界 / Known limitations

- **平台与依赖**：仅支持 Windows 与 Python 3.12+；不支持 macOS / Linux。首次使用前须安装 DeepSeekRuntime、Node.js，并通过 `doctor` 检查。
- **权限与信任边界**：默认策略为只读，但调用方仍可请求更高权限模式；仅连接可信本机 MCP 客户端。两个桥接实例之间没有全局共享调度锁，不应同时修改同一项目。
- **原生插件无沙箱**：原生插件在 DSH 进程内执行任意代码，桥接不提供进程沙箱，启动回执仅证明启动而非业务正确性；原生插件任务不支持跨服务商自动重试。
- **软上限而非账单硬上限**：Token 预算、修复成本上限与价格估算均基于已报告用量，无法约束未报告调用或服务商侧额外计费。详见 [M4](docs/reports/m4.md) 与 [M6](docs/reports/m6.md)。
- **工作树非安全沙箱**：Git 工作树共享 Git 对象库与仓库配置，仅隔离工作目录；不自动提交、推送或清理，冲突与失败目录需人工审阅。
- **兼容性验证范围**：第三方模型适配、账号鉴权与未适配的桌面专用插件不在离线验收保证范围内。安全边界与漏洞报告见 [SECURITY.md](SECURITY.md)。
