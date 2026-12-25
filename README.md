# DSH MCP

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](https://github.com/xfx262866551/dsh-mcp)
[![CI](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml/badge.svg)](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml)

面向 Windows 的 MCP 桥接服务，将可信本机 MCP 客户端（如 Antigravity）与 DeepSeek Harness（`headless` CLI）安全衔接。支持会话复用、权限策略、模型权重队列、Git Worktree 并行隔离与原地升级，**默认只读、无需提前启动 DSH 桌面端**。

[English](README.en.md) · [Releases](https://github.com/xfx262866551/dsh-mcp/releases) · [变更记录](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [许可证](LICENSE)

> 当前版本：`2.1.0rc9`（Antigravity 插件 `0.9.0`） · 开源协议：MIT

---

## 核心特性

- **按需拉起，无需常驻桌面端**：通过 stdio 连接 MCP 客户端，任务执行时直接调用本地 DSH headless CLI。
- **自主委派与并发调度**：Antigravity 插件提供 `dsh_ready`、`dsh_delegate`、`dsh_follow`，支持多只读目标并发、稳定 `task_id` 会话复用与目录冲突排队。
- **实时控制台与模型权重队列**：Antigravity 内嵌「DSH 控制台」支持热更新权限模式、Superagent、会话/压缩模式、默认读写 token 预算与多服务商/模型权重队列（失败自动顺延，冷却期自动跳过）。
- **安全边界默认只读**：独立本机策略文件控制授权目录、权限等级、测试套件与插件白名单，所有状态数据保存在 `DSH_HOME/mcp-bridge-dev` 下，不修改 DSH 原生配置。
- **工程级进阶能力**：可选的 Git Worktree 并行隔离、有限自动纠错、本地成本路由、上下文压缩与严格任务级记忆隔离。
- **开箱自检与安全升级**：内置 `dsh-mcp doctor` 环境诊断、插件原地 `--upgrade` 升级与 `bundle_version.json` 版本错配告警。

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

### 2. 环境自检

```powershell
dsh-mcp doctor
```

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

1. 将生成的 `0.9.0` 插件目录放入 Antigravity 客户端插件目录（完整插件也可直接从 Releases 下载 `dsh-mcp-antigravity-plugin.zip` 解压使用，依赖宿主 `PATH` 中的 Python 3.12+）。
2. 打开左侧 **「DSH 控制台 → 实时配置」**，选择权限模式与 DSH 模式预设（需要多代理协作可勾选 Superagent），勾选「自动放行当前打开的项目目录」，确认模型权重队列与默认读写 token 预算后点击 **「保存并立即生效」**。
3. 新开对话直接描述目标即可：纯问答或 1–2 行极小改动直接处理，多文件读写、排查、重构、测试与构建默认先调用 `dsh_ready` 再 `dsh_delegate`。

### 独立 MCP 客户端接入

如不安装 Antigravity 插件，可参考 [examples/stdio.json](examples/stdio.json) 在 MCP 客户端中配置 stdio 启动项：

- Command：`dsh-mcp`
- Args：`["serve"]`

请勿在同一客户端内重复注册两份 DSH 桥接服务。

## 升级

```powershell
python -m pip install -U .
python -m ops.m0_package <现有插件目录> --upgrade
```

- `--upgrade` 仅更新插件自有文件（`plugin.json`、`hooks.json`、`context.py`、`serve.py`、`mcp.json`、`bundle_version.json`、`skills/`、`dsh_mcp/`），保留你在插件目录中自建的其他文件；若目标目录不是 DSH 插件目录会直接拒绝。
- 请先结束在途任务再升级，完成后重启客户端；若插件内 `dsh_mcp` 副本版本与已安装包不一致，`dsh-mcp doctor` 会给出 `plugin_version_mismatch` 警告。
- **配置与回滚提示**：
  - `DSH_HOME/mcp-runtime-config.json` 校验失败（未知键、非法取值或损坏 JSON）时会回退为默认配置，控制台「实时配置」页面会显示显式警告横幅与原因。
  - 若将程序回滚至旧版本并读取新版本生成的 `mcp-bridge-policy.json`，未知键会触发 fail-closed 拒绝（`Unknown policy setting`），回滚时请同步恢复匹配的策略文件。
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
<summary><strong>本地只读管理面板</strong></summary>

```powershell
python -m dsh_mcp dashboard
```

自动打开浏览器查看本机作业、会话与用量面板。严格隔离模式需传 `--task-id`，反重力作用域再传 `--scope-id`。按 `Ctrl+C` 退出。

</details>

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
