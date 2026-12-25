# DSH MCP

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

DSH MCP 是 DeepSeekRuntime 的 Windows 专用 MCP 桥接，当前公开预览/候选版本为 2.1.0rc8（Antigravity 插件 0.9.0），基于 MIT License 开源（署名 xfx262866551）。桥接默认策略只读，调用方仍可请求更高权限，仅连接可信本机客户端。会话和作业默认保存在 DSH_HOME 下的 mcp-bridge-dev 子目录，避免与其他运行环境混用索引。不同实例之间没有全局共享调度锁，避免同时修改同一项目。

[English](README.en.md) · [变更记录](CHANGELOG.md) · [贡献](CONTRIBUTING.md) · [安全](SECURITY.md) · [许可证](LICENSE)

## 首次使用 3 步（Quick Start）

1. 装好插件：按[候选检查](docs/reports/m3.md)生成或复制 0.9.0 完整插件到客户端插件目录。
2. 打开反重力左侧「DSH 控制台 → 实时配置」，选择权限模式与 DSH 模式预设（需要多代理协作可勾选 Superagent），勾选「自动放行当前打开的项目目录」，检查模型权重队列后点「保存并立即生效」。
3. 新开一个对话直接描述目标，体验按情况自主委派：纯问答或 1-2 行极小改动直接处理；多文件阅读或修改、Bug 排查、重构、跑测试、构建与体检默认先 dsh_ready 再 dsh_delegate（仍尊重你的明确拒绝与权限边界）。详见[自主委派说明](docs/reports/m10.md)。

## 本地使用

需要 Windows、Python 3.12、Node.js 和另行安装的 DeepSeek Harness。以下命令在项目根目录运行。

```powershell
python -m pip install .
dsh-mcp doctor
dsh-mcp serve
```

MCP 客户端使用 stdio 连接，命令为 dsh-mcp，参数为 serve。先用 doctor 检查，修好 errors 后再派发任务。缺少可选桌面工具只产生警告。

## M2.1 Windows 环境选择

- python -m dsh_mcp doctor 默认仅做静态检查。加 --json 输出结构化结果，退出码 2 表示需要处理。加 --paths 可在本机核对候选路径，避免把这份输出发给别人。
- 同时发现多个版本时请明确选择。PATH、卸载注册信息、旧脚本及便携目录只提供线索。只有与系统登记的 Program Files 匹配的规范入口可自动选中，仍需在实际运行时验证。拒绝网络路径和重解析点。系统目录以外的路径请先核对来源。
- 选择顺序为当前进程环境变量、当前用户保存的路径、自动发现。错误的显式覆盖会阻止回退。DSH_HOME 默认是用户目录下的 .dsh。可选 DSH_MCP_WINDOWS_EXE 指向桌面工具。DSH_MCP_POLICY 仍按 M2 的本机策略处理，不写入选择文件。

便携版示例，先将下面两个路径换成本机可信路径。在独立终端测试，关闭终端即可撤销进程环境变量。

```powershell
$env:DSH_MCP_ROOT = 'F:\应用\DeepSeek Harness'
$env:DSH_MCP_NODE = 'F:\工具\node.exe'
python -m dsh_mcp doctor --probe --json
```

自定义 CLI 用 DSH_MCP_CLI_JS 直接指定 lib/bin.js 或旧版 dsh-cli.cjs，与 DSH_MCP_ROOT 二选一。--probe 会在临时数据目录执行所选 Node 的版本检查和 DSH headless 帮助检查。该检查不验证账号、模型或第三方插件。

如需记住选择，确认上述变量后运行 python -m dsh_mcp doctor --probe --save。它会合并本终端显式设置的五个路径变量到用户目录 .dsh-mcp/selection.json。重启 MCP 生效。用 doctor --reset 清空保存的选择，环境变量仍然优先。重置后如果存在多个候选，需重新选择。

每次 doctor 重新发现。服务在派发和启动前复核快照，首次运行 JS 入口时缓存兼容检查。安装、策略或配置变更后按提示重启，进行中的任务不会自动切换。按用户目录、DSH_HOME、CLI 与 Node 路径隔离 mcp-bridge-dev 子目录。既有其他安装或旧目录的索引不会被自动载入或改写。

详见 [M2.1 验收记录](docs/reports/m21.md)。

运行回归测试用 python -m unittest discover -s tests -v。测试不需要模型额度。

## 已有能力

- dsh_run 和 dsh_start_task 支持稳定的 task_id、临时会话和摘要交接。
- dsh_jobs、dsh_get_task 和 dsh_sessions 支持进度查询、取消、历史记录与会话恢复。
- 目录冲突排队、依赖调度、用量软上限、模型故障切换、文件检查与可选测试套件。

## 后续计划与许可

- 后续计划包括质量路由、跨平台支持等；当前 2.1.0rc8 为公开预览/候选版本，欢迎通过 [Issues](https://github.com/xfx262866551/dsh-mcp/issues) 反馈问题。
- 本项目以 [MIT License](LICENSE) 授权，Copyright (c) 2026 xfx262866551。欢迎提交 Issue 或 Pull Request（见[贡献指南](CONTRIBUTING.md)）。

请勿提交本地模型配置、密钥、会话数据库、日志或个人配置。

## M2.2 本地插件和能力清单

独立服务默认六个基础工具，完整反重力插件另有三个目标委派入口。需要查看能力时，在启动桥接的本机环境设置 DSH_MCP_CAPABILITIES=1 并重启。手动注册已有服务的兼容包不会另开服务。先查看客户端实际公布的工具列表，旧服务不会因此获得新工具。

| 可选工具 | 用途 |
| --- | --- |
| dsh_doctor | 静态诊断，不输出路径 |
| dsh_capabilities | 按配置列出插件、技能、模型、服务商、外部 MCP、Agent 预设等线索 |
| dsh_list_plugins | 区分依赖声明、配置启用、安装、授权和运行证明 |
| dsh_list_skills | 列出技能目录名和来源。按需传入策略允许的绝对 cwd，不读取正文 |
| dsh_refresh | 清除兼容检查及启动证明缓存，重新检查环境。运行中任务不会切换配置 |

清单以 schema_version=1 返回。null 表示未知，issues 表示来源读取失败。按目录限量扫描，项目技能只检查指定目录下的 .agents/skills 和 .dsh/skills。清单不代表完整的 DSH 运行时注册表。

### 使用已安装的 headless 插件

1. 先在本机 DSH 独立验证插件，检查来源和代码。支持在 profiles/headless 的 Cordis 配置中按名称和 ID 明确启用、可直接读取 node_modules 下 package.json 和 main 入口的普通插件。默认入口为 index.js。目录链接、复杂嵌套、可执行 YAML、纯 exports 入口和桌面专用插件不保证支持。桌面配置不会自动复制到 headless。
2. 仅在已有可信全权限环境中，将所需的精确版本加入本地策略 native_plugins 数组，例如 `["example-plugin@1.0.0"]`。插件能在 DSH 进程内执行任意代码。核对本地安装和依赖，版本号无法验证代码来源。不要为了绕过拒绝而放宽策略。此设置与允许安装插件的 allow_plugin_manager 相互独立。
3. 对已独立授权的 danger-full-access 任务，用 required_plugins 传入必需包名数组，用 optional_plugins 传入缺失时允许跳过的包名数组。原生配置中已经启用的插件会随进程启动，因此必须全部声明且获准。缺少必需项、未授权、版本不符或重复声明会停止派发。含原生插件的任务关闭跨服务商重试，不能混用原始 session_id、桌面工具和插件管理器。
4. 查看结果中的 capabilities.skipped、plugin_receipts 和 unverified_plugins。插件可在启动时向标准错误单独写一行 `DSH-MCP-READY <DSH_MCP_RECEIPT 环境变量值> <包名>`。仅成功任务的匹配回执会在当前进程中作为启动证明。该约定为桥接扩展，普通插件可能不提供回执。启动证明不验证插件业务操作或依赖完整性。
5. 如配置或入口文件变更，请重新检查清单，恢复原选择或新建任务。回退时先结束在途任务，撤销自己添加的策略条目和环境变量后重启。若原生 headless 仍启用了未授权插件，桥接会拒绝派发。可选用独立的干净 DSH_HOME 并设置相同或更严格的策略。原生 DSH 的插件、配置和会话不会被桥接卸载或迁移。

[查看 M2.2 实测记录](docs/reports/m22.md)

## M3 安装与候选包

建议在独立 Python 3.12 虚拟环境安装。可用 python -m pip install 加 wheel 的完整路径。按[连接示例](examples/stdio.json)填写真实路径，并将服务启动目录设为授权项目目录。用 python -m ops.m0_package 加一个新的输出目录及 --config 指向客户端实际 MCP 配置，可生成反重力本地插件。完整包依赖宿主 PATH 中的 python，已有 DSH 注册时只生成技能包。详见[候选检查](docs/reports/m3.md)。

## 升级

```powershell
python -m pip install -U .
python -m ops.m0_package <现有插件目录> --upgrade
```

`--upgrade` 只替换插件自有文件（plugin.json、hooks.json、context.py、serve.py、mcp.json、bundle_version.json、skills/、dsh_mcp/），你自己放进插件目录的其他文件保持不变；目标不是 DSH 插件目录时直接拒绝。先结束在途任务再升级，完成后重启客户端。

- 旧版本回滚读取新版本的 `mcp-bridge-policy.json` 会因未知键 fail-closed 拒绝（Unknown policy setting），因此回滚时请同时恢复旧策略文件或先删除新增键。
- `DSH_HOME/mcp-runtime-config.json` 校验失败（未知键、非法取值、损坏 JSON）时桥接降级为默认配置，控制台「实时配置」页面会显示显式的红色警告横幅说明原因与处理建议。
- 推送 `v*` tag 触发的 GitHub Release 自动附带 wheel、干净源码 zip、`dsh-mcp-antigravity-plugin.zip` 与 `SHA256SUMS.txt`，下载后请核对 SHA-256。

## M4 成本路由

默认保持现有路由，服务商范围由本机策略控制。[价格表示例](examples/mcp-prices.json)仅含模拟数据。替换为自己的同币种每百万输入、输出 token 单价，保存为 DSH_HOME 下的 mcp-prices.json。无需向桥接提交密钥。

调用 dsh_run 或 dsh_start_task 时传入 `{"routing_mode":"economy","expected_input_tokens":2000,"expected_output_tokens":100}`，两个预估量均需为正整数。经济模式只比较所选服务商下的可用模型，明确指定的模型优先。缺少基准价格时保留原选择。价格和模型能力需自行核实，路由不评估回答质量。

查看 routing.estimated_cost、currency、priced_attempts 和 attempts。仅按已报告用量核算，含未定价重试、用量不全、额外缓存或推理计数的任务总额返回 null。金额字符串为估算值，实际费用以服务商记录为准。恢复 default 即停止按价格选择。详见[对照记录](docs/reports/m4.md)。

## M5 · 并行 Git 工作树

默认关闭。仅对自己信任的本机 Git 主仓库使用。仓库须有已提交的 HEAD。安装 Git for Windows，在本地策略中按[示例](examples/worktree-policy.json)设置 worktree_root。预先创建一个专用空目录，与授权项目根目录及 DSH_HOME 互不嵌套。修改策略后重启服务。工作树共用 Git 对象和仓库配置，不提供进程安全沙箱。不要把其他任务的目录作为额外授权根。

在 dsh_run 或 dsh_start_task 中使用以下参数。反重力完整包另传当前钩子的 scope_id 和 intent。不同任务使用不同 task_id。同一任务追问或恢复仍传 worktree=true 和原主仓库 cwd。恢复时用 resume_job_id 代替 task_id。

```json
{
  "task": "修改解析器并保留改动供审阅",
  "cwd": "E:\\Projects\\Example",
  "task_id": "parser",
  "permission_mode": "workspace-write",
  "worktree": true
}
```

每个任务首次运行时从当时的 HEAD 新建 detached 工作树。未提交的修改、忽略文件和本地配置不会自动复制。目录和基准见 worktree.path、worktree.base。文件验证在独立目录执行。不同任务可并行，同一任务互斥。普通模式与工作树模式不能在同一任务间切换。禁止临时任务、原始会话 ID、额外目录、桌面控制、摘要轮换和全权限模式。

### 本机审阅及应用

1. 在相同环境和策略下，运行 `dsh-mcp worktree review JOB_ID`，替换成最新作业编号。核对目标目录、完整代码差异及冲突状态。完整差异可能包含敏感内容，请勿直接分享。二进制内容需自行检查。MCP 只提供状态和统计。
2. 确认改动无误后，由用户在本机运行 `dsh-mcp worktree apply JOB_ID --approve DIGEST`，使用刚才的 Review digest。必须是成功作业，主目录受跟踪文件干净，差异仍可应用，审核摘要未变。仅将补丁写到工作文件，不暂存、不提交、不推送。应用后请自行验收和提交，再从新任务继续。
3. 失败、取消、冲突、变更过大或任务完成后都保留目录。冲突时先人工处理，再重新审核，禁止强制覆盖。需要清理时先保全改动并核对 git worktree list，仅对不再需要的干净目录使用 git worktree remove。删除目录后原任务不能原地继续。撤销 worktree_root 并重启可关闭此功能。

[查看隔离与冲突验收](docs/reports/m5.md)

## M6 · 有限自动纠错

默认关闭。先按[本机策略示例](examples/repair-policy.json)设置 max_repairs 和 repair_token_limit，重启后通过 dsh_list_models 核对上限。以下示例通过 dsh_run 或 dsh_start_task 检查 JSON 文件，不运行项目代码。

```json
{
  "task": "生成符合项目要求的 result.json",
  "cwd": "E:\\Projects\\Example",
  "task_id": "prepare-result",
  "permission_mode": "workspace-write",
  "verify_files": ["result.json"],
  "max_repairs": 2,
  "token_budget": 8000
}
```

- 单次请求 max_repairs 默认为 0，最多 3 次额外修复，不能超过本机上限。首次执行和修复共用 token_budget 与执行阶段的 timeout_sec。策略中的 repair_token_limit 默认 50000。用量是按已报告步骤累计的软上限。
- 要运行 unittest 或 pytest，仍须由用户事先在可信项目授权对应 verify_suites、danger-full-access 和 never。不要为修复临时提权。M5 工作树仅支持 workspace-write 下的文件检查。文件检查能确认非空及 Python、JSON 语法，不能证明业务逻辑正确。
- 可传 repair_cost_limit，例如 `"USD 0.50"`。需配置同币种的本机价格表。每个已报告步骤核对累计成本，缺少可靠费用时不再自动修复。价格和 Token 不能限制服务端已发生的消耗、未报告调用及额外费用，不是账单硬上限。
- DSH 本轮成功后才执行验收。验收未通过时只提取失败测试标识或文件及错误类别，不把整段日志送入下一轮。修复复用原作业、会话、目录、权限、模型和服务商，关闭自动服务商切换。每次重新跑原验收；同一组失败连续出现即停止。
- 不适用于临时任务、原始会话、手动恢复、摘要轮换、原生插件、桌面控制或插件管理。取消、超时、执行失败、无测试、无法识别的失败、缺少可恢复会话或用量不确定时不自动重放。任务中断后先人工检查已有修改。
- 查看 repair.attempts、repair.stop、repair.rounds、total_usage 与 routing.estimated_cost。失败、取消时保留已有修改，不自动合并。关闭时将本机 max_repairs 设为 0 并重启。

[查看 M6 验收记录](docs/reports/m6.md)

## M7 · 上下文压缩与记忆隔离

默认关闭。按[本机策略示例](examples/context-policy.json)启用，改动后重启服务。`context_compact_mode` 支持 `off`、`hint`、`require`、`auto` 与 `context_compact_tokens`（1024 至 10000000）；`memory_isolation` 默认 `compat`，可选 `strict`。

- `result.context` 记录当前提示侧单步占用 `tokens`、峰值 `peak_tokens`、来源与 `status`（`reported`、`partial`、`unknown`）。`total_usage` 仍为已报告步骤的累计用量，二者不混用。用量缺失时降级为 `unknown`，不推断为零。`context_threshold_tokens` 返回当前策略阈值。
- 达到阈值时：`hint` 返回 `compact_hint` 提示；`require` 在下一步拒绝并返回 `handoff_required`，须用相同 `task_id` 传入 `handoff_summary` 或固定字段 `handoff`（`goal`、`completed`、`files`、`next_steps`、`constraints`、`risks`）；`auto` 自动执行一次只读摘要轮换。`compact=true` 在任务已存在且启用压缩时请求一次受控摘要轮换。
- 摘要轮换计入累计用量，只接受单个合法 JSON 对象并拒绝凭据样内容。摘要失败、非法输入或模型返回异常时保留原会话，不切换、不删除。成功轮换后旧任务归档到 `dsh_sessions(..., "archived")`，结果给出 `compaction` 与 `previous_task_id`。
- `memory_isolation=strict` 时每个任务使用独立会话根并在 DSH 补丁中强制 `session-query-sqlite` 使用内存且 `openAt=never`。禁止外部原始 `session_id`，响应与列表中隐藏 `session_id`，`dsh_get_task` 与 `dsh_jobs` 必须匹配 `task_id`。项目内 `AGENTS.md` 与技能文件仍按项目共享，不在隔离范围内。

[查看 M7 验收记录](docs/reports/m7.md)

## M10 自主委派

反重力根据普通项目目标选择 DSH，读取能力和本机策略，拆分独立工作，跟踪作业并验收。完整插件提供 dsh_ready、dsh_delegate、dsh_follow。仅技能包继续使用手动注册的工具。[使用与回退](docs/reports/m10.md)

## M11 控制台实时配置与模型权重队列

使用 0.9.0 完整插件时，反重力原生内嵌 DSH 控制台可实时修改权限模式、Superagent、DSH 模式预设、会话与压缩模式及推理强度，无需重启服务。内嵌面板免查看码直读 compat 记录。服务商与模型权重队列按权重优先选择可用且未冷却的模型，失败自动顺延。`follow_host_cwd` 自动放行当前打开项目；服务空闲时策略改动可热重载。配置保存在 DSH_HOME 下的 mcp-runtime-config.json，不改动 DSH 原生配置。

## M8 可视化管理面板

在项目目录运行 `python -m dsh_mcp dashboard`，浏览器自动打开本机只读面板。严格模式指定 `--task-id`，反重力作用域再传 `--scope-id`。按 Ctrl+C 退出。[说明](docs/reports/m8.md)

## M9 反重力内嵌面板

使用 0.9.0 完整插件时，在反重力 App 对话中说“打开这个任务的 DSH 面板”或“显示 DSH 进度卡片”。[操作说明与边界](docs/reports/m9.md)
