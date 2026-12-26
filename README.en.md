# DSH MCP

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](https://github.com/xfx262866551/dsh-mcp)
[![CI](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml/badge.svg)](https://github.com/xfx262866551/dsh-mcp/actions/workflows/windows.yml)

A Windows-only MCP bridge connecting trusted local MCP clients (such as Antigravity) to the DeepSeek Harness `headless` CLI. It provides scoped session reuse, local safety policies, weighted model failover, parallel Git worktree isolation, and in-place upgrades — **read-only by default, with no need to keep the DSH desktop app running**.

[中文](README.md) · [Releases](https://github.com/xfx262866551/dsh-mcp/releases) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)

> Current version: `2.1.0rc13` (Antigravity plugin `0.11.0`) · License: MIT

---

## Features

- **Headless on demand**: Connects to MCP clients over stdio and spawns the local DSH headless CLI per task — no resident desktop window required.
- **Autonomous delegation & scheduling**: The Antigravity plugin adds `dsh_ready`, `dsh_delegate`, and `dsh_follow` with parallel read-only goals, stable `task_id` session reuse, and per-directory conflict queuing.
- **Live console & weighted model queue**: The embedded Antigravity DSH Console edits permissions, Superagent mode, session/compaction settings, default read/write token budgets, Codex executor settings (toggle, read-only model dropdown from `models_cache.json` with custom fallback, reasoning effort, timeout, and path override), and weighted provider/model failover queues (with health dots, elapsed/silent timers, and automatic cooldown skipping). Run `dsh-mcp dashboard --open` to launch the standalone browser console automatically using saved plugin config, with optional scrubbed summaries for managed DSH tasks cleared on permanent purge.
- **Read-only by default**: Local policy files govern allowed roots, permissions, test suites, and native plugin allowlists. Bridge state lives under `DSH_HOME/mcp-bridge-dev` without modifying native DSH settings.
- **Advanced engineering workflows**: Opt-in Git worktree isolation, bounded automatic repairs, local cost routing, context compaction, and strict per-task memory isolation.
- **Diagnostics & safe upgrades**: Built-in `dsh-mcp doctor` checks, in-place plugin `--upgrade`, and `bundle_version.json` mismatch warnings.

## Choose DSH or Codex in Antigravity

Use a full plugin build with dual assistant support. Ask Antigravity to review an authorized file with Codex alone, or implement a change with DSH and then request a separate Codex review. Antigravity selects the assistant and checks the results. Cross-review involves two separately billed requests.

The console job detail drawer and task card add a **“让 Codex 复审” / “让 DSH 复审” (Review with Codex/DSH)** shortcut for completed jobs with a result summary: it only copies a standalone read-only review prompt with a fresh `request_id`, never runs a model automatically, and carries no original session or job IDs; a copyable text box appears when the clipboard is unavailable.

- Pass `executor="codex"` to both `dsh_ready` and `dsh_delegate` to run Codex directly. The default is `"dsh"`. Failures never switch assistants automatically. Both use the same queue, directory conflict checks, `dsh_follow`, and cancellation through `dsh_get_task`. Search the job list by assistant name.
- By default, Codex runs in a temporary, read-only session. Only the goal and optional `review_files` are supplied as task context. Select up to 16 authorized relative UTF-8 files within a combined 128 KiB limit including the goal. Contents go to the Codex model. Exclude sensitive material. The CLI runs in an empty temporary directory with shell, plugins, apps, hooks, web search and subagents disabled. No autonomous repository browsing, edits or DSH continuation. The bridge checks `verify_files` locally.
- If `policy.json` permits, select `workspace-write` or `danger-full-access` in the console to run commands, edit files in the project directory and resume Codex sessions. Inheriting the local Git and GitHub CLI environment requires both full access and an explicit `codex_allow_network_env` opt-in.
- Sign into a compatible local Codex CLI. Set a trusted absolute path for `codex.exe` in the console or via `DSH_MCP_CODEX_EXE`. An explicit DSH provider allowlist requires a pinned path. Without a pin, the bridge checks PATH and then the local installation. Turn off Codex in the console or set `DSH_MCP_CODEX_EXE=off` and restart the bridge. This environment override takes precedence over both the console switch and the configured path. Readiness checks discovery and policy only. Upgrade older CLIs missing required isolation flags.
- Codex uses its own login and default model. The read budget is soft, with warnings based on final non-cached usage. Results are available in memory until restart. Job status and usage persist. Session history and trash cover managed DSH sessions only. Use a fresh `request_id` for a new review after files change.
- In compatibility mode, enabled summaries persist up to 2,000 scrubbed characters for non-temporary DSH jobs. New Codex and temporary DSH summaries are available only in the originating bridge process for embedded review. Standalone dashboards and restarted processes cannot retrieve them. Strict isolation suppresses summary storage and display. Older temporary summaries remain on disk but are hidden.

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

Or use the one-step script (PowerShell 5.1): `ops/install.ps1` (`powershell -ExecutionPolicy Bypass -File .\ops\install.ps1`), with `-PluginDir`, `-Wheel`, `-NoPlugin` and `-OpenDashboard`. It never touches 2.0 runtime paths (`%USERPROFILE%\.dsh\mcp-bridge`, `%USERPROFILE%\.local\dsh_mcp_server.py`) or Antigravity's main `mcp_config.json`.

### 2. Run diagnostics

```powershell
dsh-mcp doctor
```

Use `dsh-mcp --version` to print the bridge and Antigravity plugin versions.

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

1. Copy the generated `0.11.0` plugin directory into your Antigravity plugins folder (or extract `dsh-mcp-antigravity-plugin.zip` from Releases; the plugin uses `python` from the host `PATH`).
2. Open **DSH 控制台 → 实时配置 (Live Config)**. Check effective permissions, tools, directories, model weights and budgets before saving.
3. Start a new chat and describe your goal: tiny questions or 1–2 line edits run directly, while multi-file reading/edits, debugging, refactoring, tests, and builds default to `dsh_ready` followed by `dsh_delegate`.

### Standalone MCP client

Without the Antigravity plugin, adapt [examples/stdio.json](examples/stdio.json) for your MCP client:

- Command: `dsh-mcp`
- Args: `["serve"]`

Never register two DSH bridge instances in the same client.

## MCP Tool Reference

**22** tools in total, grouped by registration condition. All tools are exposed over stdio unless noted.

### Always registered (6)

| Tool | Main parameters | Purpose |
| --- | --- | --- |
| `dsh_run` | `task`, `cwd`, `permission_mode`, `approval_policy`, `session_id`, `provider`, `model`, `reasoning_effort`, `add_dirs`, `task_id`, `temporary`, `handoff_summary`, `verify_suite`, `verify_files`, `token_budget`, `depends_on`, `resume_job_id`, `routing_mode`, `expected_input_tokens`, `expected_output_tokens`, `worktree`, `max_repairs`, `repair_cost_limit`, `handoff`, `compact`, `timeout_sec` (default 300) | Run one DSH headless task synchronously |
| `dsh_start_task` | Same as `dsh_run`, `timeout_sec` defaults to 900 | Submit work asynchronously and poll with `dsh_get_task` |
| `dsh_get_task` | `job_id`, `cancel`, `compact`, `scope_id`, `task_id` | Poll live phase, usage and result, or cancel a job |
| `dsh_jobs` | `cwd`, `limit` (default 15), `active_only`, `scope_id`, `task_id` | List recent jobs and session checkpoints |
| `dsh_sessions` | `cwd`, `action` (`list`/`archived`/`archive`/`restore`), `task_id`, `offset`, `scope_id` | List or archive local MCP task records; never deletes DSH chats |
| `dsh_list_models` | none | List the default model, fallback order, cooling-down models, permission modes, and provider/model pairs (no API keys) |

### Registered with `DSH_MCP_CAPABILITIES=1` (5)

| Tool | Main parameters | Purpose |
| --- | --- | --- |
| `dsh_doctor` | none | Static local environment report; launches nothing and exposes no paths |
| `dsh_capabilities` | `cwd` | Inspect profile metadata and capability inventory without activating anything |
| `dsh_list_plugins` | none | List plugin package names per profile; only explicitly trusted headless packages can run |
| `dsh_list_skills` | `cwd` | List skill names and scopes without returning skill instructions |
| `dsh_refresh` | none | Refresh static discovery only; the running backend stays pinned |

### Registered in plugin mode (8)

Plugin mode is enabled by `DSH_MCP_PLUGIN_MODE=1`; the delegation tools are additionally gated by `DSH_MCP_DELEGATION` (default `1`).

| Tool | Main parameters | Purpose |
| --- | --- | --- |
| `dsh_ready` | `cwd`, `scope_id`, `executor` | Check the selected assistant without calling a model |
| `dsh_delegate` | `goal`, `executor`, `review_files`, `cwd`, `scope_id`, `parallel_goals`, `continue_from`, `request_id`, `write`, `verify_files`, `token_budget`, `strategy`, `max_repairs`, `wait_seconds` (default 5) | Delegate goals with up to two concurrent read-only goals and identical-request reuse |
| `dsh_follow` | `run_id`, `scope_id`, `wait_seconds` (default 10, max 120), `after_seq` (default 0) | Wait for a run to converge; pass `after_seq` for incremental events, `next_seq` and `has_more` |
| `dsh_list_pending_interactions` | `cwd`, `scope_id`, `job_id` | List pending approvals/questions in the current scope |
| `dsh_respond_interaction` | `cwd`, `scope_id`, `job_id`, `interaction_id`, `decision`, `answer` | Answer an approval/question bound to scope, directory and job |
| `dsh_read_events` | `cwd`, `scope_id`, `run_id`, `job_id`, `after_seq` (default 0), `limit` (default 100) | Read the persisted event stream in ascending `seq` order, paginated and read-only |
| `dsh_panel` | `cwd`, `scope_id`, `task_id` | Open the embedded DSH Console / task panel (visible only to MCP Apps hosts) |
| `dsh_progress` | `cwd`, `scope_id`, `task_id`, `job_id` | Show a live progress card for one job (visible only to MCP Apps hosts) |

### App-only (3)

Available only inside MCP Apps host consoles (`visibility=["app"]`); hidden from the model tool list.

| Tool | Main parameters | Purpose |
| --- | --- | --- |
| `dsh_view` | `code`, `page` | Read an ephemeral scoped view or local compatibility records |
| `dsh_control` | `code`, `job_id`, `action`, `instructions`, `confirmed` | Apply confirmed job actions and manage dashboard session history |
| `dsh_runtime_config` | `action` (`get`/`save`/`check_update`), `config` | Read/save live config or trigger the update check |

When the host does not support MCP Apps, all five panel tools (`dsh_panel`, `dsh_progress`, `dsh_view`, `dsh_control`, `dsh_runtime_config`) are hidden from `tools/list`; callers should fall back to `dsh_jobs` and `dsh_get_task`.

## Upgrading

```powershell
python -m pip install -U .
python -m ops.m0_package <existing-plugin-folder> --upgrade
```

One-step upgrade (PowerShell 5.1): `ops/upgrade.ps1` (`powershell -ExecutionPolicy Bypass -File .\ops\upgrade.ps1`), with `-PluginDir`, `-Wheel`, `-BackupDir` and `-Force`. It backs up `tasks.sqlite`, `jobs.sqlite` and `mcp-bridge-policy.json` when present, upgrades the Python package, then runs `python -m ops.m0_package <plugin-folder> --upgrade` while preserving custom `env`/`args`/`command`, and never touches the 2.0 release.

- `--upgrade` replaces only plugin-owned files (`plugin.json`, `hooks.json`, `context.py`, `serve.py`, `mcp.json`, `bundle_version.json`, `skills/`, `dsh_mcp/`), preserves any custom files you added, and refuses folders that are not DSH plugin directories.
- Stop active tasks before upgrading and restart the client afterwards. If the bundled `dsh_mcp` copy differs from the installed package version, `dsh-mcp doctor` reports a `plugin_version_mismatch` warning.
- **Configuration & rollback notes**:
  - When `DSH_HOME/mcp-runtime-config.json` fails validation (unknown key, invalid value, or broken JSON), the bridge falls back to defaults and the Live Config page renders an explicit warning banner with the reason.
  - Rolling back to an older build against a newer `mcp-bridge-policy.json` fails closed on unknown keys (`Unknown policy setting`); restore the matching policy file when rolling back.
- **Back up before upgrading**: Stop active tasks and close the client first, then copy:
  - `DSH_HOME/mcp-bridge-policy.json` (or the file pointed to by `DSH_MCP_POLICY`)
  - `DSH_HOME/mcp-bridge-dev/<namespace>/tasks.sqlite`
  - `DSH_HOME/mcp-bridge-dev/<namespace>/jobs.sqlite`

  `<namespace>` is the local namespace directory under `DSH_HOME/mcp-bridge-dev/`.
- **Safe rollback**: stop the bridge and client → install the previous build (`python -m pip install <old wheel>`) → rebuild the old plugin with `python -m ops.m0_package <plugin-folder> --upgrade` → restore the policy and both SQLite files (schema migrations are forward-only, so a newer database may not open in an older build) → restart and re-check with `dsh-mcp doctor`.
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
- The lower of the operator and live permission limits applies. Superagent can request full access for delegated writes only when both allow it. It does not start extra assistants. Strict isolation and mandatory handoffs remain enforced. Compaction uses 64000 tokens when enabled without a policy threshold.
- Automatic access in Antigravity requires a project and chat binding from the host hook. A digest marker lasts 12 hours and refreshes on a new prompt. Use explicit roots if the hook is unavailable. Standalone mode follows the launch directory and its descendants. Directory checks govern task selection. A full-access executor may still access files outside the workspace.
- Headless execution supports PTC or native tools. If a legacy desktop preset reports `unsupported_preset`, select a supported tool mode in the console.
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
<summary><strong>Console version bar & "Check for updates"</strong></summary>

- The console header shows bridge version, plugin version, DSH CLI version, and database schema version; `dsh-mcp --version` prints the same bridge and plugin versions from the command line.
- The update check reads GitHub Releases and compares it with the current version, including pre-release ordering (for example `2.1.0rc10 > 2.1.0rc9`, and a final release ranks above its pre-releases).
- Results are cached in the dedicated file `DSH_HOME/mcp-bridge-dev/update-check-cache.json`; it is never written into `mcp-runtime-config.json` and never touches policy files.
- Being offline or rate-limited by GitHub does not break anything: the result reports `offline` / `rate_limited` and shows the last cached result, while all local features keep working.
- The matching upgrade command is derived from the install mode (wheel / editable / source / plugin bundle) and can be copied with one click; the bridge **never** downloads, replaces, or overwrites files of a running process automatically.

</details>

<details>
<summary><strong>Approval/question tools, incremental events & read-only event stream</strong></summary>

- `dsh_follow(after_seq)` returns incremental events, `next_seq`, and `has_more`; for long runs prefer a single call with `wait_seconds=60`–`120`. A job waiting for a human answer reports `input_required`.
- Use `dsh_list_pending_interactions` to list pending approvals/questions in the current scope and `dsh_respond_interaction` to answer; the answer must match scope, directory, and `job_id`, and stale or mismatched replies are rejected.
- `dsh_read_events` reads the persisted event stream read-only (ascending `seq`, cursor pagination, scope isolation) for review and audit.
- These tools are registered only in plugin mode (`DSH_MCP_PLUGIN_MODE=1`) and do not change the read-only default policy.

</details>

<details>
<summary><strong>Optional experimental ACP adapter (disabled by default)</strong></summary>

- `dsh_mcp/acp.py` provides a minimal ACP (Agent Client Protocol) JSON-RPC 2.0 stdio adapter. It is **disabled by default** and has not been validated on a real desktop installation.
- Backend selection goes through `backends.select_backend`: `auto` only picks verified backends; requesting `acp` explicitly while unverified returns `backend_unverified`, and it is allowed only with an explicit `allow_unverified=True` plus satisfied capabilities, in which case results are marked `experimental=True`.
- In the current capability matrix ACP supports streaming events, session resume, and approval round-trips, but not loading an existing session; validate it in a test project before relying on it.

</details>

<details>
<summary><strong>Local read-only dashboard</strong></summary>

```powershell
python -m dsh_mcp dashboard
```

Opens a browser view of local jobs, sessions, and usage. Pass `--task-id` in strict mode and `--scope-id` for scoped runs. Stop with `Ctrl+C`.

</details>

## Manage session history

Stop older processes, back up the environment's `tasks.sqlite`, `jobs.sqlite` and `sessions` folder, then restart all bridge and dashboard processes. Older clients may reactivate trashed sessions.

1. In **会话管理** (Sessions), filter by project, status or last update before local midnight. Select individual managed sessions or all matches on this page.
2. Choose **移到回收站** (Move to trash). Jobs remain readable but the session cannot resume. Filter by **回收站** (Trash) to recover into the archive, then restore for reuse.
3. For permanent removal type **永久删除**. This removes managed logs, bindings, context and identifiable jobs, events and interactions. Replay prevention retains identifier digests. The byte count covers deleted logs only. Recovery requires your own backup.

External and native DSH sessions are excluded. Shared run summaries and old events without reliable job ownership remain. Active work, outstanding approvals, worktrees and unsafe files may block removal. Each item commits separately. Refresh before retrying incomplete removals from Trash. Finish pending deletions and restore trashed items before downgrading. This does not securely erase disk sectors.

## FAQ & Troubleshooting

When something looks wrong, run these three commands first:

```powershell
dsh-mcp --version
dsh-mcp doctor
dsh-mcp doctor --probe
```

- `dsh-mcp --version` confirms the bridge and plugin versions match;
- `dsh-mcp doctor` checks dependencies, paths, policy, and `plugin_version_mismatch`; add `--json` for machine-readable output, and exit code `2` means action is needed;
- `dsh-mcp doctor --probe` checks Node and DSH CLI compatibility in a temporary home without modifying local configuration.

### Common error codes

| Error code | Meaning | What to do |
| --- | --- | --- |
| `policy_denied` | The directory, provider, permission mode, or plugin is not allowed by local policy, or policy changed while running | Review `roots`, `providers`, `maximum`, and `native_plugins` in `mcp-bridge-policy.json`, then restart the bridge |
| `plugin_version_mismatch` | The bundled `dsh_mcp` does not match `bundle_version.json` or the installed package | Re-run `python -m ops.m0_package <plugin-folder> --upgrade`, or upgrade the pip package and restart the client |
| `job_mismatch` | An approval/question reply does not match the target scope, directory, or `job_id` | Re-list pending interactions in the current scope with `dsh_list_pending_interactions`, then answer |
| `backend_unverified` | An unverified backend (such as ACP) was requested without explicit opt-in | Use the default `headless` backend, or pass `allow_unverified=True` after accepting the risk |
| `invalid_input` | Invalid parameters, sensitive task identifiers, invalid interaction state, or malformed config JSON | Correct the input described in the response and retry |
| `scope_conflict` | An event write conflicts with an existing record (cross-scope `event_id` collision) | Refresh the scope and resubmit; never reuse identifiers from another scope |
| `submission_uncertain` | Dispatch outcome is unknown (dropped connection or lost response); the job may already exist | Check `dsh_jobs` before retrying, and never retry under a different identifier |
| `offline` / `rate_limited` | The update check cannot reach GitHub or is rate-limited | Retry later; only the version check is affected, local tasks keep working, or download from the Releases page manually |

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
