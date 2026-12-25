# DSH MCP

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](https://github.com/xfx262866551/dsh-mcp)
[![CI](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml/badge.svg)](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml)

A Windows-only MCP bridge connecting trusted local MCP clients (such as Antigravity) to the DeepSeek Harness `headless` CLI. It provides scoped session reuse, local safety policies, weighted model failover, parallel Git worktree isolation, and in-place upgrades — **read-only by default, with no need to keep the DSH desktop app running**.

[中文](README.md) · [Releases](https://github.com/xfx262866551/dsh-mcp/releases) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)

> Current version: `2.1.0rc9` (Antigravity plugin `0.9.0`) · License: MIT

---

## Features

- **Headless on demand**: Connects to MCP clients over stdio and spawns the local DSH headless CLI per task — no resident desktop window required.
- **Autonomous delegation & scheduling**: The Antigravity plugin adds `dsh_ready`, `dsh_delegate`, and `dsh_follow` with parallel read-only goals, stable `task_id` session reuse, and per-directory conflict queuing.
- **Live console & weighted model queue**: The embedded Antigravity DSH Console edits permissions, Superagent mode, session/compaction settings, default read/write token budgets, and weighted provider/model failover queues without restarting the bridge.
- **Read-only by default**: Local policy files govern allowed roots, permissions, test suites, and native plugin allowlists. Bridge state lives under `DSH_HOME/mcp-bridge-dev` without modifying native DSH settings.
- **Advanced engineering workflows**: Opt-in Git worktree isolation, bounded automatic repairs, local cost routing, context compaction, and strict per-task memory isolation.
- **Diagnostics & safe upgrades**: Built-in `dsh-mcp doctor` checks, in-place plugin `--upgrade`, and `bundle_version.json` mismatch warnings.

## Requirements

- Windows (10 / 11)
- Python **3.12+**
- Node.js
- **DeepSeek Harness** installed and configured with working model access (desktop app does not need to stay open)
- *(Optional)* Git for Windows (only required for parallel Git worktrees)

## Quick Start

### 1. Install the bridge

Download the `.whl` from [GitHub Releases](https://github.com/xfx262866551/dsh-mcp/releases), or install from source:

```powershell
git clone https://github.com/xfx262866551/dsh-mcp.git
cd dsh-mcp
python -m pip install .
```

### 2. Run diagnostics

```powershell
dsh-mcp doctor
```

If multiple DSH or Node candidates exist on your machine, select trusted paths explicitly and save them:

```powershell
$env:DSH_MCP_ROOT = 'F:\Apps\DeepSeek Harness'
$env:DSH_MCP_NODE = 'F:\Tools\node.exe'
python -m dsh_mcp doctor --probe --save
```

### 3. Install the Antigravity plugin (3 steps)

```powershell
python -m ops.m0_package <plugin-destination>
```

1. Copy the generated `0.9.0` plugin directory into your Antigravity plugins folder (or extract `dsh-mcp-antigravity-plugin.zip` from Releases; the plugin uses `python` from the host `PATH`).
2. Open the sidebar **DSH 控制台 → 实时配置 (Live Config)**, choose the permission mode and preset (enable Superagent for multi-agent work), tick auto-allow for the opened project folder, review the model weight queue and default read/write token budgets, then click save.
3. Start a new chat and describe your goal: tiny questions or 1–2 line edits run directly, while multi-file reading/edits, debugging, refactoring, tests, and builds default to `dsh_ready` followed by `dsh_delegate`.

### Standalone MCP client

Without the Antigravity plugin, adapt [examples/stdio.json](examples/stdio.json) for your MCP client:

- Command: `dsh-mcp`
- Args: `["serve"]`

Never register two DSH bridge instances in the same client.

## Upgrading

```powershell
python -m pip install -U .
python -m ops.m0_package <existing-plugin-folder> --upgrade
```

- `--upgrade` replaces only plugin-owned files (`plugin.json`, `hooks.json`, `context.py`, `serve.py`, `mcp.json`, `bundle_version.json`, `skills/`, `dsh_mcp/`), preserves any custom files you added, and refuses folders that are not DSH plugin directories.
- Stop active tasks before upgrading and restart the client afterwards. If the bundled `dsh_mcp` copy differs from the installed package version, `dsh-mcp doctor` reports a `plugin_version_mismatch` warning.
- **Configuration & rollback notes**:
  - When `DSH_HOME/mcp-runtime-config.json` fails validation (unknown key, invalid value, or broken JSON), the bridge falls back to defaults and the Live Config page renders an explicit warning banner with the reason.
  - Rolling back to an older build against a newer `mcp-bridge-policy.json` fails closed on unknown keys (`Unknown policy setting`); restore the matching policy file when rolling back.
- **Release verification**: Every `v*` tag publishes the `.whl`, `dsh-mcp-source.zip`, `dsh-mcp-antigravity-plugin.zip`, and `SHA256SUMS.txt`. Verify the SHA-256 checksums after downloading.

## Configuration & Advanced Features

The default policy allows **read-only** access to the launch directory and default provider only. Restart the bridge after editing local policy files:

<details>
<summary><strong>Environment discovery & variables</strong></summary>

- Precedence: process environment variables > `%USERPROFILE%\.dsh-mcp\selection.json` > auto-discovery (network drives and reparse points are rejected).
- Variables: `DSH_HOME` (defaults to `%USERPROFILE%\.dsh`), `DSH_MCP_ROOT` / `DSH_MCP_CLI_JS` (mutually exclusive), `DSH_MCP_NODE`, `DSH_MCP_WINDOWS_EXE` (optional desktop tool), `DSH_MCP_POLICY`.
- Useful flags: `doctor --json` (exit code `2` indicates action needed), `doctor --paths` (local inspection only — keep private), `doctor --probe` (isolated compatibility check), `doctor --reset` (clear saved selections).

</details>

<details>
<summary><strong>Live config & weighted model queue</strong></summary>

- Managed from the embedded Antigravity console and stored in `DSH_HOME/mcp-runtime-config.json` without touching native DSH config. Changes reload live.
- Controls permission mode, Superagent, session/compaction modes, reasoning effort, default read/write token budgets, provider/model weight queue (prefers highest-weight healthy models with cooldown failover), and `follow_host_cwd`.
- A fresh install defaults to `0/0` read/write budgets (autonomous, no bridge-imposed cap); a corrupt or invalid config falls back conservatively to `100000/300000` and shows a warning banner.
- Completed runs that slightly exceed a soft token budget return `completed` with `budget_exceeded: true`; in-flight budget overruns stop immediately.

</details>

<details>
<summary><strong>Local cost routing</strong></summary>

- Copy [examples/mcp-prices.json](examples/mcp-prices.json) to `DSH_HOME/mcp-prices.json` after replacing the synthetic values with your own per-million input/output token rates in a single currency.
- Pass `{"routing_mode":"economy","expected_input_tokens":2000,"expected_output_tokens":100}` to `dsh_run` / `dsh_start_task`. Ranks healthy models within the selected provider; missing prices or incomplete usage yield `null` estimated cost.

</details>

<details>
<summary><strong>Parallel Git worktrees</strong></summary>

- Requires Git for Windows and a repository with at least one commit. Configure a dedicated `worktree_root` outside authorized roots and `DSH_HOME` following [examples/worktree-policy.json](examples/worktree-policy.json), then restart.
- Pass `worktree: true`, `permission_mode: "workspace-write"`, the primary checkout as `cwd`, and a stable `task_id`. Each task runs concurrently in a detached worktree.
- Review and apply locally (working files only — no auto stage/commit/push):
  ```powershell
  dsh-mcp worktree review JOB_ID
  dsh-mcp worktree apply JOB_ID --approve DIGEST
  ```

</details>

<details>
<summary><strong>Bounded automatic repairs</strong></summary>

- Disabled by default. Enable `max_repairs` (0–3) and `repair_token_limit` in local policy following [examples/repair-policy.json](examples/repair-policy.json).
- Supply `verify_files` (or an authorized `verify_suite`), `max_repairs`, `token_budget`, and optional `repair_cost_limit` (e.g. `"USD 0.50"`). Sends only structured failure summaries back to the same session and stops on repeated failures, exhausted budgets, or unknown usage.

</details>

<details>
<summary><strong>Context compaction & strict memory isolation</strong></summary>

- Disabled by default. Configure `context_compact_mode` (`off` / `hint` / `require` / `auto`), `context_compact_tokens`, and `memory_isolation` (`compat` / `strict`) using [examples/context-policy.json](examples/context-policy.json).
- In `strict` mode each task gets its own session root, raw `session_id` values are hidden from responses and listings, and lookups require a matching `task_id`. Project `AGENTS.md` and skill files remain shared.

</details>

<details>
<summary><strong>Native headless plugins & capability inventory</strong></summary>

- Set `DSH_MCP_CAPABILITIES=1` before starting the bridge to expose five read-only inventory tools: `dsh_doctor`, `dsh_capabilities`, `dsh_list_plugins`, `dsh_list_skills`, and `dsh_refresh`.
- To run native plugins already installed under `profiles/headless` in a `danger-full-access` task, pin exact versions in policy `native_plugins` (e.g. `["example-plugin@1.0.0"]`) and declare `required_plugins` / `optional_plugins` on each request. Desktop config is never copied automatically to headless.

</details>

<details>
<summary><strong>Local read-only dashboard</strong></summary>

```powershell
python -m dsh_mcp dashboard
```

Opens a browser view of local jobs, sessions, and usage. Pass `--task-id` in strict mode and `--scope-id` for scoped runs. Stop with `Ctrl+C`.

</details>

## Security & Privacy

- Intended **only for trusted local MCP clients**. Default policy is read-only; native headless plugins run unsandboxed inside the DSH process.
- Never commit model credentials, API keys, session databases, logs, or `doctor --paths` output.
- Report suspected vulnerabilities privately through [GitHub Security Advisories](https://github.com/xfx262866551/dsh-mcp/security/advisories/new). See [SECURITY.md](SECURITY.md).

## Development & Testing

```powershell
python -m unittest discover -s tests -v
python -m ops.m4_compare
```

All tests run locally offline without consuming model quota. Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Released under the [MIT License](LICENSE), Copyright (c) 2026 xfx262866551.
