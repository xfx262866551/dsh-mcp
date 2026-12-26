# DSH MCP

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](https://github.com/xfx262866551/dsh-mcp)
[![CI](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml/badge.svg)](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml)

面向 Windows 的 MCP 桥接服务，将可信本机 MCP 客户端（如 Antigravity）与 DeepSeek Harness（`headless` CLI）安全衔接。支持会话复用、权限策略、模型权重队列、Git Worktree 并行隔离与原地升级，**默认只读、无需提前启动 DSH 桌面端**。

[English](README.en.md) · [Releases](https://github.com/xfx262866551/dsh-mcp/releases) · [变更记录](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [许可证](LICENSE)

> 当前版本：`2.1.0rc13`（Antigravity 插件 `0.11.0`） · 开源协议：MIT

---

## 核心特性

- **按需拉起，无需常驻桌面端**：通过 stdio 连接 MCP 客户端，任务执行时直接调用本地 DSH headless CLI。
- **自主委派与并发调度**：Antigravity 插件提供 `dsh_ready`、`dsh_delegate`、`dsh_follow`，支持多只读目标并发、稳定 `task_id` 会话复用与目录冲突排队。
- **实时控制台与模型权重队列**：Antigravity 内嵌「DSH 控制台」支持热更新权限模式、Superagent、会话/压缩模式、默认读写 token 预算、Codex 执行助手（开关、模型下拉选+自定义兜底、推理档位、超时与路径覆盖）及多服务商/模型权重队列（含健康状态点、耗时/静默秒数与失败自动顺延）；支持 `dsh-mcp dashboard --open` 自动复用插件配置一键在浏览器打开独立控制台，以及可选的 DSH 托管任务摘要留存（随回收站永久清除一并删除）。
- **安全边界默认只读**：独立本机策略文件控制授权目录、权限等级、测试套件与插件白名单，所有状态数据保存在 `DSH_HOME/mcp-bridge-dev` 下，不修改 DSH 原生配置。
- **工程级进阶能力**：可选的 Git Worktree 并行隔离、有限自动纠错、本地成本路由、上下文压缩与严格任务级记忆隔离。
- **开箱自检与安全升级**：内置 `dsh-mcp doctor` 环境诊断、`dsh-mcp --version` 版本核对、插件原地 `--upgrade` 升级与 `bundle_version.json` 版本错配告警；控制台版本栏可一键「检查更新」并给出对应安装方式的升级命令。

## 在反重力里选用 DSH 或 Codex

使用包含双助手功能的完整插件。向反重力说明目标即可，例如“只用 Codex 评审 src/parser.py，给出边界用例”，或“用 DSH 修复问题，完成后让 Codex 只读复核改动文件”。反重力选择助手并验收。交叉审核由反重力分两次委派，可能产生两份用量。

控制台「任务总览」详情抽屉与任务卡片对已完成且带结果摘要的作业提供 **「让 Codex 复审」/「让 DSH 复审」** 快捷按钮：仅复制一段带新 `request_id` 的独立只读复审指令，不自动调用模型，也不携带原会话或作业 ID；剪贴板不可用时显示可复制文本框。

- `dsh_ready` 和 `dsh_delegate` 都传 `executor="codex"` 即可直达 Codex。省略或传 `"dsh"` 沿用 DSH。调用失败不会自动换助手。两端共用作业队列、目录冲突保护、`dsh_follow` 和 `dsh_get_task` 取消入口。任务总览可按助手名搜索。
- Codex 默认使用临时只读模式。反重力通过 `goal` 和可选 `review_files` 发送获准的材料。最多 16 个项目相对路径，UTF-8 文件与目标合计上限 128 KiB。内容会发给 Codex 模型，禁止选择敏感材料。CLI 使用空临时目录，关闭 Shell、插件、应用、钩子、联网搜索和子助手。不能自行浏览仓库、改文件或续接 DSH 会话。`verify_files` 由桥接层检查，不会自动把内容交给模型。
- 在 `policy.json` 允许的范围内，可在控制台选择 `workspace-write` 或 `danger-full-access`，让 Codex 在项目目录执行命令、编辑文件和续跑 Codex 会话。仅在全权限模式下显式开启 `codex_allow_network_env` 才会继承本机 Git 和 GitHub CLI 环境。
- 使用本机已登录的 Codex CLI。可在控制台指定可信的 `codex.exe` 绝对路径，未指定时依次检查 `DSH_MCP_CODEX_EXE`、PATH 和本机安装目录。策略含显式 DSH 服务商白名单时须指定可信路径。关闭面板开关可停用 Codex。将 `DSH_MCP_CODEX_EXE` 设为 `off` 并重启桥接会强制停用，面板路径和开关都不能覆盖它。就绪只检查可执行文件与策略，不探测账号。旧 CLI 缺少所需隔离参数时请升级。
- Codex 使用自身登录和默认模型，不读取 DSH 模型队列。使用只读软预算，按终态返回的非缓存用量告警，无法保证硬上限。结果文本仅在当前桥接进程内可取，重启后保留作业状态及用量。历史会话和回收站只管理 DSH 托管会话。相同请求会复用作业，文件变更后需要新审核时请指定新的 `request_id`。
- 启用摘要时，兼容模式下非临时 DSH 作业可保存最多 2000 个脱敏字符。Codex 和临时 DSH 的新摘要只用于当前桥接进程的内嵌复审，独立控制台和重启后的进程无法读取。严格隔离不保存新摘要，也不显示摘要。旧版临时摘要不再展示，升级不会删除历史数据。

## 环境要求

- Windows（10 / 11）
- Python **3.12+**
- Node.js
- 已安装并配置好可用模型的 **DeepSeek Harness**（无需常驻打开桌面窗口）
- （可选）Git for Windows（仅在使用并行 Git 工作树时需要）

## 快速开始

### 1. 安装桥接服务

可从 [GitHub Releases](https://github.com/xfx262866551/dsh-mcp/releases) 下载对应版本的 `.whl` 安装，或从源码安装：

```powershell
git clone https://github.com/xfx262866551/dsh-mcp.git
cd dsh-mcp
python -m pip install .
```

也可使用一键脚本（PowerShell 5.1）：`ops/install.ps1`（`powershell -ExecutionPolicy Bypass -File .\ops\install.ps1`），支持 `-PluginDir`、`-Wheel`、`-NoPlugin` 与 `-OpenDashboard`；脚本不触碰 2.0 正式版路径（`%USERPROFILE%\.dsh\mcp-bridge`、`%USERPROFILE%\.local\dsh_mcp_server.py`）与 Antigravity 主 `mcp_config.json`。

### 2. 环境自检

```powershell
dsh-mcp doctor
```

可用 `dsh-mcp --version` 快速确认桥接版本与 Antigravity 插件版本。

若本机存在多个 DSH 或 Node 候选路径，可先指定可信路径并持久化保存：

```powershell
$env:DSH_MCP_ROOT = 'F:\Apps\DeepSeek Harness'
$env:DSH_MCP_NODE = 'F:\Tools\node.exe'
python -m dsh_mcp doctor --probe --save
```

### 3. 安装 Antigravity 插件（3 步启用）

```powershell
python -m ops.m0_package <目标插件目录>
```

1. 将生成的 `0.11.0` 插件目录放入 Antigravity 客户端插件目录（完整插件也可直接从 Releases 下载 `dsh-mcp-antigravity-plugin.zip` 解压使用，依赖宿主 `PATH` 中的 Python 3.12+）。
2. 打开左侧 **「DSH 控制台 → 实时配置」**，核对生效权限、工具模式、授权目录、模型权重和预算，再点击 **「保存并立即生效」**。
3. 新开对话直接描述目标即可：纯问答或 1–2 行极小改动直接处理，多文件读写、排查、重构、测试与构建默认先调用 `dsh_ready` 再 `dsh_delegate`。

### 独立 MCP 客户端接入

如不安装 Antigravity 插件，可参考 [examples/stdio.json](examples/stdio.json) 在 MCP 客户端中配置 stdio 启动项：

- Command：`dsh-mcp`
- Args：`["serve"]`

请勿在同一客户端内重复注册两份 DSH 桥接服务。

## MCP 工具清单

共 **22** 个工具，按注册条件分为四类。

### 始终注册（6）

| 工具 | 主要参数 | 说明 |
| --- | --- | --- |
| `dsh_run` | `task`、`cwd`、`permission_mode`、`approval_policy`、`session_id`、`provider`、`model`、`reasoning_effort`、`add_dirs`、`task_id`、`temporary`、`handoff_summary`、`verify_suite`、`verify_files`、`token_budget`、`depends_on`、`resume_job_id`、`routing_mode`、`expected_input_tokens`、`expected_output_tokens`、`worktree`、`max_repairs`、`repair_cost_limit`、`handoff`、`compact`、`timeout_sec`（默认 300） | 同步执行一次 DSH headless 任务 |
| `dsh_start_task` | 与 `dsh_run` 相同，`timeout_sec` 默认 900 | 异步提交任务，用 `dsh_get_task` 轮询 |
| `dsh_get_task` | `job_id`、`cancel`、`compact`、`scope_id`、`task_id` | 查询实时阶段、用量与结果，或取消作业 |
| `dsh_jobs` | `cwd`、`limit`（默认 15）、`active_only`、`scope_id`、`task_id` | 列出最近作业与会话检查点 |
| `dsh_sessions` | `cwd`、`action`（`list`/`archived`/`archive`/`restore`）、`task_id`、`offset`、`scope_id` | 列出与归档本机 MCP 任务记录，不删除 DSH 对话 |
| `dsh_list_models` | 无 | 列出默认模型、回退顺序、冷却中模型、权限模式与服务商/模型清单（不含密钥） |

### `DSH_MCP_CAPABILITIES=1` 时注册（5）

| 工具 | 主要参数 | 说明 |
| --- | --- | --- |
| `dsh_doctor` | 无 | 静态本地环境报告，不启动程序、不暴露路径 |
| `dsh_capabilities` | `cwd` | 检查 profile 元数据与能力清单，不激活任何能力 |
| `dsh_list_plugins` | 无 | 按 profile 列出插件包名，仅显式受信任的 headless 包可运行 |
| `dsh_list_skills` | `cwd` | 列出技能名与作用域，不返回技能正文 |
| `dsh_refresh` | 无 | 只刷新静态发现，已运行的执行端保持固定 |

### 插件模式注册（8）

插件模式由 `DSH_MCP_PLUGIN_MODE=1` 开启；委派类工具额外受 `DSH_MCP_DELEGATION`（默认 `1`）控制。

| 工具 | 主要参数 | 说明 |
| --- | --- | --- |
| `dsh_ready` | `cwd`、`scope_id`、`executor` | 检查所选助手的可用性和权限，不调用模型 |
| `dsh_delegate` | `goal`、`executor`、`review_files`、`cwd`、`scope_id`、`parallel_goals`、`continue_from`、`request_id`、`write`、`verify_files`、`token_budget`、`strategy`、`max_repairs`、`wait_seconds`（默认 5） | 按目标委派任务，支持最多 2 个并发只读目标与相同请求复用 |
| `dsh_follow` | `run_id`、`scope_id`、`wait_seconds`（默认 10，上限 120）、`after_seq`（默认 0） | 等待运行收敛；传 `after_seq` 增量取回事件、`next_seq` 与 `has_more` |
| `dsh_list_pending_interactions` | `cwd`、`scope_id`、`job_id` | 列出当前作用域的待处理审批/提问 |
| `dsh_respond_interaction` | `cwd`、`scope_id`、`job_id`、`interaction_id`、`decision`、`answer` | 答复绑定作用域、目录与作业的审批/提问 |
| `dsh_read_events` | `cwd`、`scope_id`、`run_id`、`job_id`、`after_seq`（默认 0）、`limit`（默认 100） | 按 `seq` 升序只读分页读取持久化事件流 |
| `dsh_panel` | `cwd`、`scope_id`、`task_id` | 打开内嵌「DSH 控制台」/任务面板（仅支持 MCP Apps 的宿主可见） |
| `dsh_progress` | `cwd`、`scope_id`、`task_id`、`job_id` | 显示单个作业的实时进度卡片（仅支持 MCP Apps 的宿主可见） |

### app-only（3）

仅出现在支持 MCP Apps 的宿主控制台内（`visibility=["app"]`），模型工具列表中不可见。

| 工具 | 主要参数 | 说明 |
| --- | --- | --- |
| `dsh_view` | `code`、`page` | 读取一次性作用域视图或本机兼容记录 |
| `dsh_control` | `code`、`job_id`、`action`、`instructions`、`confirmed` | 执行已确认的作业操作及面板会话管理 |
| `dsh_runtime_config` | `action`（`get`/`save`/`check_update`）、`config` | 读取/保存实时配置，或触发「检查更新」 |

宿主不支持 MCP Apps 时，上述 5 个面板类工具（`dsh_panel`、`dsh_progress`、`dsh_view`、`dsh_control`、`dsh_runtime_config`）会从 `tools/list` 中隐藏，调用方应回退到 `dsh_jobs` 与 `dsh_get_task`。

## 升级

```powershell
python -m pip install -U .
python -m ops.m0_package <现有插件目录> --upgrade
```

一键升级（PowerShell 5.1）：`ops/upgrade.ps1`（`powershell -ExecutionPolicy Bypass -File .\ops\upgrade.ps1`），支持 `-PluginDir`、`-Wheel`、`-BackupDir` 与 `-Force`。脚本会先备份 `tasks.sqlite`、`jobs.sqlite` 与 `mcp-bridge-policy.json`（存在则拷），再升级 Python 包并执行 `python -m ops.m0_package <插件目录> --upgrade`，保留自定义 `env`/`args`/`command`，绝不触碰 2.0 正式版。

- `--upgrade` 仅更新插件自有文件（`plugin.json`、`hooks.json`、`context.py`、`serve.py`、`mcp.json`、`bundle_version.json`、`skills/`、`dsh_mcp/`），保留你在插件目录中自建的其他文件；若目标目录不是 DSH 插件目录会直接拒绝。
- 请先结束在途任务再升级，完成后重启客户端；若插件内 `dsh_mcp` 副本版本与已安装包不一致，`dsh-mcp doctor` 会给出 `plugin_version_mismatch` 警告。
- **配置与回滚提示**：
  - `DSH_HOME/mcp-runtime-config.json` 校验失败（未知键、非法取值或损坏 JSON）时会回退为默认配置，控制台「实时配置」页面会显示显式警告横幅与原因。
  - 若将程序回滚至旧版本并读取新版本生成的 `mcp-bridge-policy.json`，未知键会触发 fail-closed 拒绝（`Unknown policy setting`），回滚时请同步恢复匹配的策略文件。
- **升级前备份**：先结束在途任务并关闭客户端，再复制保存以下文件（`<namespace>` 为 `DSH_HOME/mcp-bridge-dev/` 下的本地命名空间目录）：
  - `DSH_HOME/mcp-bridge-policy.json`（或 `DSH_MCP_POLICY` 指向的策略文件）
  - `DSH_HOME/mcp-bridge-dev/<namespace>/tasks.sqlite`
  - `DSH_HOME/mcp-bridge-dev/<namespace>/jobs.sqlite`
- **安全回滚**：停止桥接与客户端 → 安装旧版本（`python -m pip install <旧 wheel>`）→ 用 `python -m ops.m0_package <插件目录> --upgrade` 重建旧插件 → 恢复上面的策略与两个 SQLite 文件（SQLite 结构迁移只向前，新库配旧程序可能无法读取）→ 重启后执行 `dsh-mcp doctor` 复核。
- **校验 Release 产物**：每个 `v*` tag 自动构建并附带 `.whl`、`dsh-mcp-source.zip`、`dsh-mcp-antigravity-plugin.zip` 与 `SHA256SUMS.txt`，下载后建议核对 SHA-256。

## 配置与进阶功能

默认策略仅允许**只读**访问启动目录与默认服务商。按需启用以下能力（修改本机策略文件后重启服务生效）：

<details>
<summary><strong>环境发现与路径变量</strong></summary>

- 优先级：进程环境变量 > `%USERPROFILE%\.dsh-mcp\selection.json` > 自动发现（拒绝网络盘与重解析点）。
- 常用环境变量：`DSH_HOME`（默认 `%USERPROFILE%\.dsh`）、`DSH_MCP_ROOT` / `DSH_MCP_CLI_JS`（二选一）、`DSH_MCP_NODE`、`DSH_MCP_WINDOWS_EXE`（可选桌面工具）、`DSH_MCP_POLICY`。
- 诊断参数：`doctor --json`（退出码 `2` 表示需处理）、`doctor --paths`（仅限本机核对，请勿对外分享）、`doctor --probe`（临时目录探测兼容性）、`doctor --reset`（清空保存的选择）。

</details>

<details>
<summary><strong>实时配置与模型权重队列</strong></summary>

- 通过 Antigravity 内嵌控制台实时编辑，保存在 `DSH_HOME/mcp-runtime-config.json`，不改动 DSH 原生配置，无需重启即可生效。
- 支持配置权限模式、Superagent、会话与压缩模式、推理强度、默认只读/写入 token 预算、模型权重队列（按权重优先选择未冷却模型，失败自动顺延）及 `follow_host_cwd` 自动放行当前项目目录。
- 实际权限取策略与实时配置中较低的一档。Superagent 只在两者均允许全权限时为委派写入请求全权限，不会自行启动多个助手。只读始终禁止写入。严格隔离和强制摘要策略不能通过面板放宽。未设置压缩阈值时，主动启用压缩采用 64000 token。
- 反重力插件的自动放行由会话钩子绑定当前项目和对话，校验标记仅保存摘要，有效期 12 小时，提交新提示时刷新。缺少钩子确认时改用显式白名单。独立入口仅允许启动目录及其子目录。此限制约束桥接接受的任务目录，全权限执行器本身仍可访问工作区外的文件。
- 无界面执行支持 PTC 和原生工具两种注册方式。旧配置若选了不兼容的桌面预设，会报告 `unsupported_preset`，请在控制台重新选择。
- 全新安装默认读写预算为 `0/0`（自主无桥接固定上限），损坏/非法配置会保守回落至 `100000/300000` 并显示警告横幅。
- 当任务已完成并拿到最终结果但略超软预算时，标记为 `completed` 并附加 `budget_exceeded: true` 告警；运行中超预算仍会立即停止。

</details>

<details>
<summary><strong>本地成本路由</strong></summary>

- 参考 [examples/mcp-prices.json](examples/mcp-prices.json) 填入自己的每百万输入/输出 token 单价，保存为 `DSH_HOME/mcp-prices.json`。
- 调用 `dsh_run` / `dsh_start_task` 时传入 `{"routing_mode":"economy","expected_input_tokens":2000,"expected_output_tokens":100}`，在同服务商可用模型中优先选低估算成本模型。缺价或用量不全时总额返回 `null`，金额仅供估算。

</details>

<details>
<summary><strong>并行 Git 工作树隔离</strong></summary>

- 需已安装 Git for Windows 且仓库已有提交。参考 [examples/worktree-policy.json](examples/worktree-policy.json) 配置独立的 `worktree_root`（与项目目录和 `DSH_HOME` 互不嵌套）并重启服务。
- 请求时传入 `worktree: true`、`permission_mode: "workspace-write"`、主仓库根目录 `cwd` 与稳定 `task_id`。不同任务在各自 detached 工作树并行执行。
- 完成后在本机审阅与应用（只写入工作区，不自动暂存/提交/推送）：
  ```powershell
  dsh-mcp worktree review JOB_ID
  dsh-mcp worktree apply JOB_ID --approve DIGEST
  ```

</details>

<details>
<summary><strong>有限自动纠错</strong></summary>

- 默认关闭。参考 [examples/repair-policy.json](examples/repair-policy.json) 在本机策略中设置 `max_repairs`（0–3）与 `repair_token_limit`。
- 请求时配合 `verify_files`（或已在策略中授权的 `verify_suite`）、`max_repairs`、`token_budget` 与可选 `repair_cost_limit`（如 `"USD 0.50"`）。仅将结构化失败摘要传回同一会话重跑原验收，连续重复失败、超预算或用量不确定时立即停止。

</details>

<details>
<summary><strong>上下文压缩与严格记忆隔离</strong></summary>

- 默认关闭。参考 [examples/context-policy.json](examples/context-policy.json) 配置 `context_compact_mode`（`off` / `hint` / `require` / `auto`）、`context_compact_tokens` 与 `memory_isolation`（`compat` / `strict`）。
- 启用 `strict` 后每个任务使用独立会话根，隐藏响应与列表中的原始 `session_id`，查询时须匹配 `task_id`；项目内 `AGENTS.md` 与技能文件仍按项目共享。

</details>

<details>
<summary><strong>原生 headless 插件与能力清单</strong></summary>

- 启动桥接前设置 `DSH_MCP_CAPABILITIES=1` 可额外启用 5 个只读能力清单工具：`dsh_doctor`、`dsh_capabilities`、`dsh_list_plugins`、`dsh_list_skills`、`dsh_refresh`。
- 若要在 `danger-full-access` 任务中启用已在 `profiles/headless` 安装的原生插件，需在本机策略 `native_plugins` 中精确锁定版本（如 `["example-plugin@1.0.0"]`）并在请求中显式声明 `required_plugins` / `optional_plugins`。注意桌面端配置不会自动复制到 headless。

</details>

<details>
<summary><strong>控制台版本栏与「检查更新」</strong></summary>

- 控制台顶部版本栏显示桥接版本、插件版本、DSH CLI 版本与数据库 schema 版本；`dsh-mcp --version` 在命令行输出同样的桥接与插件版本。
- 「检查更新」读取 GitHub Releases 并与当前版本比较，支持预发布版本排序（例如 `2.1.0rc10 > 2.1.0rc9`，正式版高于同号预发布版）。
- 结果缓存在独立文件 `DSH_HOME/mcp-bridge-dev/update-check-cache.json`，不写入 `mcp-runtime-config.json`，也不改动策略文件。
- 离线或触发 GitHub 限流时不会中断，而是返回 `offline` / `rate_limited` 状态并展示上次缓存结果，其他本地功能不受影响。
- 按当前安装方式（wheel / editable / source / 插件包）给出对应升级命令并支持一键复制；桥接**不会**自动下载、替换或覆盖正在运行的进程与文件。

</details>

<details>
<summary><strong>审批/提问工具、增量事件与只读事件流</strong></summary>

- `dsh_follow(after_seq)` 返回增量事件、`next_seq` 与 `has_more`，长任务建议单次传 `wait_seconds=60`–`120`；作业等待人工答复时状态为 `input_required`。
- 用 `dsh_list_pending_interactions` 查看当前作用域的待处理审批/提问，用 `dsh_respond_interaction` 提交答复；答复必须匹配作用域、目录与 `job_id`，过期或不匹配一律拒绝。
- `dsh_read_events` 只读读取持久化事件流（`seq` 升序、游标分页、按作用域隔离），用于复核执行过程与审计。
- 这些工具仅在插件模式下注册（`DSH_MCP_PLUGIN_MODE=1`），不改变默认只读策略。

</details>

<details>
<summary><strong>可选实验 ACP 适配器（默认关闭）</strong></summary>

- `dsh_mcp/acp.py` 提供最小的 ACP（Agent Client Protocol）JSON-RPC 2.0 stdio 适配器，**默认关闭**，且尚未在真机桌面环境完成验收。
- 执行端选择由 `backends.select_backend` 决定：`auto` 只选择已验证执行端；显式请求 `acp` 但未验证时返回 `backend_unverified`，只有显式传 `allow_unverified=True` 且能力满足时才允许，并在结果中标记 `experimental=True`。
- 当前能力矩阵中 ACP 支持流式事件、会话恢复与审批往返，不支持加载已有会话；启用前请先在测试项目验证。

</details>

<details>
<summary><strong>本地只读管理面板</strong></summary>

```powershell
python -m dsh_mcp dashboard
```

自动打开浏览器查看本机作业、会话与用量面板。严格隔离模式需传 `--task-id`，反重力作用域再传 `--scope-id`。按 `Ctrl+C` 退出。

</details>

## 删除历史会话

升级前停止旧服务，备份对应环境的 `tasks.sqlite`、`jobs.sqlite` 和 `sessions` 目录。重启所有 MCP 和面板进程后再使用，避免旧进程重新激活回收站记录。

1. 在独立控制台或内嵌面板打开「会话管理」，按项目、状态或「更新早于」筛选。日期按本地当天零点计算。勾选单条或全选本页匹配的托管会话。
2. 选择「移到回收站」并确认。会话停止复用，历史作业仍可查询。状态筛选切换至「回收站」后可还原到已归档，再选「恢复使用」。
3. 永久清除需在回收站选择记录并输入「永久删除」。操作会移除托管会话日志、任务绑定、上下文及能明确关联的作业、事件和审批，保留防止旧标识重放的摘要。显示字节数只计算已删除的日志文件，不代表磁盘实际释放量。恢复已清除的数据需要自备备份。

外部会话和原生 DSH 历史不参与清除。共享运行摘要、升级前已失去作业映射的事件不按名称猜测删除。活动任务、待处理审批、工作树关联和无法安全核验的文件会阻止操作。批量逐条执行，部分成功时请先刷新。文件占用或中断后，在回收站重新选择「待完成清除」项重试。降级前完成待清除项并还原回收站。此功能不提供磁盘安全擦除。

## 常见问题与排障

遇到异常时，建议先跑这三条命令定位：

```powershell
dsh-mcp --version
dsh-mcp doctor
dsh-mcp doctor --probe
```

- `dsh-mcp --version` 核对桥接与插件版本是否匹配；
- `dsh-mcp doctor` 检查依赖、路径、策略与 `plugin_version_mismatch`；`--json` 便于机器读取，退出码 `2` 表示需要处理；
- `dsh-mcp doctor --probe` 在临时目录探测 Node 与 DSH CLI 兼容性，不修改本机配置。

### 常见错误码

| 错误码 | 含义 | 处理方式 |
| --- | --- | --- |
| `policy_denied` | 目录、服务商、权限模式或插件未被本机策略允许，或策略在运行中变更 | 检查 `mcp-bridge-policy.json` 的 `roots`、`providers`、`maximum`、`native_plugins`，修改后重启桥接 |
| `plugin_version_mismatch` | 插件包内的 `dsh_mcp` 与 `bundle_version.json` 或已安装包版本不一致 | 重新执行 `python -m ops.m0_package <插件目录> --upgrade`，或升级 pip 包后重启客户端 |
| `job_mismatch` | 审批/提问答复的作用域、目录或 `job_id` 与目标不匹配 | 用 `dsh_list_pending_interactions` 重新取当前作用域的待处理项后再答复 |
| `backend_unverified` | 请求了尚未验证的执行端（如 ACP）且未显式允许 | 使用默认 `headless`，或确认风险后显式传 `allow_unverified=True` |
| `invalid_input` | 参数不合法、任务标识含敏感内容、交互状态非法或配置 JSON 非法 | 按返回信息修正参数后重试 |
| `scope_conflict` | 事件写入与既有记录冲突（跨作用域 `event_id` 冲突） | 刷新作用域后重新提交，不要复用其他作用域的标识 |
| `submission_uncertain` | 派发结果不确定（连接中断或响应丢失），作业可能已提交 | 先用 `dsh_jobs` 核对再决定是否重试，切勿更换标识重复提交 |
| `offline` / `rate_limited` | 检查更新无法连接 GitHub 或被限流 | 稍后重试；仅影响版本检查，本地任务不受影响，必要时改用 Release 页面手动下载 |

## 安全与隐私

- 桥接**仅面向可信本机客户端**，默认策略为只读；原生插件在 DSH 进程内无沙箱执行，启用前请核对来源与代码。
- 切勿提交本地模型配置、API 密钥、会话数据库、日志或 `doctor --paths` 输出。
- 如发现安全漏洞，请通过 [GitHub Security Advisories](https://github.com/xfx262866551/dsh-mcp/security/advisories/new) 私密报告，详见 [SECURITY.md](SECURITY.md)。

## 开发与测试

```powershell
python -m unittest discover -s tests -v
python -m ops.m4_compare
```

所有测试均在本地离线运行，不消耗模型额度。欢迎通过 [Issues](https://github.com/xfx262866551/dsh-mcp/issues) 或 Pull Request 参与贡献（见 [CONTRIBUTING.md](CONTRIBUTING.md)）。

## 许可证

本项目基于 [MIT License](LICENSE) 开源，Copyright (c) 2026 xfx262866551。
