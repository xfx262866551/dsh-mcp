# 变更记录 / Changelog

本项目遵循语义化版本预发布编号。所有版本均采用 [MIT 许可证](LICENSE)，版权归属 xfx262866551。

## 未发布 / Unreleased — M14 加固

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
