# DSH MCP for Windows · 2.1.0rc8

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[中文](README.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)

DSH MCP is a Windows-only MCP bridge connecting a trusted MCP client to the DeepSeekRuntime headless CLI. This public preview / release candidate (2.1.0rc8, Antigravity plugin 0.9.0) is licensed under the [MIT License](LICENSE), Copyright (c) 2026 xfx262866551. Install DSH and Node separately. Use Python 3.12 on Windows. No model credentials, DSH binaries or user profiles ship with the package. Native plugin processes run unsandboxed inside the DSH process.

## First 3 steps (Quick Start)

1. Install the plugin: stage or copy the 0.9.0 full plugin into the client plugin folder as described in [candidate checks](docs/reports/m3.md).
2. Open the Antigravity sidebar `DSH 控制台` → `实时配置` (Live Config), choose the permission mode and DSH mode preset (tick Superagent for multi-agent work), tick `自动放行当前打开的项目目录` to allow the opened project, review the model weight queue and click `保存并立即生效`.
3. Start a new chat and state the goal. Tiny questions or 1-2 line edits are handled directly; multi-file reading or edits, bug hunting, refactoring, tests, builds and reviews default to dsh_ready then dsh_delegate, while still respecting explicit opt-outs and permission limits. See [goal delegation](docs/reports/m10.md).

## Install

From the unpacked source folder in PowerShell, use a new environment.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install .
.venv/Scripts/dsh-mcp.exe doctor --paths
```

For wheel installation replace the dot with the wheel path. Keep paths private. Select trusted DSH_MCP_ROOT or DSH_MCP_CLI_JS and DSH_MCP_NODE if multiple candidates exist. Use doctor --probe for an isolated compatibility check, --save to persist explicit selections and --reset to clear them. DSH_HOME defaults to the user's .dsh directory. Restart after changing policy or installation.

Adapt [the stdio example](examples/stdio.json) to the actual executable and start directory. Default policy is read-only in that directory with the default provider. [Policy example](examples/mcp-bridge-policy.json). Never register two bridges for one client. Use python -m ops.m0_package <destination> with a new local folder to stage Antigravity integration. Pass --config with the actual MCP configuration to detect an existing registration. The full plugin runs python from the host PATH, so select the installed environment there.

## Upgrade

```powershell
python -m pip install -U .
python -m ops.m0_package <existing plugin folder> --upgrade
```

`--upgrade` replaces only plugin-owned files (plugin.json, hooks.json, context.py, serve.py, mcp.json, bundle_version.json, skills/, dsh_mcp/) and leaves your own files in that folder untouched; it refuses a folder that is not the DSH plugin directory. Stop running jobs before upgrading and restart the client afterwards.

- An older build rolled back against a newer `mcp-bridge-policy.json` fails closed on unknown keys (Unknown policy setting); restore the matching policy file or drop the new keys when rolling back.
- When `DSH_HOME/mcp-runtime-config.json` fails validation (unknown key, invalid value, broken JSON) the bridge falls back to defaults and the console live-config page shows an explicit warning banner with the reason and fix.
- Pushing a `v*` tag publishes a GitHub Release with the wheel, the clean source zip, `dsh-mcp-antigravity-plugin.zip` and `SHA256SUMS.txt`; verify the SHA-256 after download.

## M10 goal delegation

The full plugin adds dsh_ready, dsh_delegate and dsh_follow. Antigravity decides how to divide work and review results. Scoped runs reuse identical requests. Three independent reads can share a soft budget. Edits require local permission. See [usage and limitations](docs/reports/m10.md).

## M11 live console configuration and weighted queue

With the 0.9.0 full plugin, the Antigravity native embedded DSH console edits permission mode, Superagent, DSH mode presets, session and compaction modes and reasoning effort in place without restarting the bridge. The embedded console reads compat records directly without view codes. The provider and model weight queue prefers available non-cooling models by weight and falls back on failure. follow_host_cwd allows the currently opened project automatically, and policy changes reload while idle. Settings live in DSH_HOME/mcp-runtime-config.json and never edit native DSH configuration.

## Use

Use dsh_run or dsh_start_task with a stable task_id and cwd. Poll dsh_get_task, review dsh_jobs and dsh_sessions, and check dsh_list_models. In plugin mode pass the hook scope_id and explicit new, continue or resume intent. Review interrupted operations before resuming. Temporary tasks do not bind a persistent session.

DSH_MCP_CAPABILITIES=1 adds five inventory tools. Desktop-only declarations do not prove headless support. Already active native plugins require a trusted local full-access policy, exact native_plugins version pins and explicit package names on each request. Receipts report startup only. Unknown capabilities remain unverified. Disabling inventory does not disable plugins in DSH itself.

## Cost routing

Copy [synthetic example rates](examples/mcp-prices.json) to mcp-prices.json under DSH_HOME only after replacing them with your own rates per million input and output tokens. Use one currency. Supply routing_mode=economy and positive expected_input_tokens and expected_output_tokens. The bridge ranks known healthy models within the selected provider. Explicit models stay pinned. Without a base price it keeps the original model. Costs are estimates from reported usage, never invoices. Unpriced or incomplete attempts make the total unknown. Default mode retains policy-controlled failover.

## Verification

Run python -m unittest discover -s tests, then python -m ops.m4_compare. See [candidate checks](docs/reports/m3.md) and [synthetic comparison](docs/reports/m4.md). Licensed under the MIT License. Report suspected vulnerabilities privately through [GitHub Security Advisories](https://github.com/xfx262866551/dsh-mcp/security/advisories/new).

## M5 · Opt-in Git worktrees

Use a trusted primary checkout with a commit and Git for Windows on PATH. Follow [the local policy example](examples/worktree-policy.json) and create a dedicated worktree_root outside authorized roots and DSH_HOME. Restart after changing policy. This isolates files and indexes, not process permissions or shared Git metadata.

Pass worktree=true, permission_mode=workspace-write, the original repository root as cwd and a stable task_id to dsh_run or dsh_start_task. Keep the flag and logical cwd on follow-ups. Different tasks can run concurrently. Each starts detached at committed HEAD. Uncommitted files are not copied. Temporary mode, additional roots, desktop control, raw sessions and full access are unavailable.

Inspect the latest job locally with `dsh-mcp worktree review JOB_ID`. Only after checking the target and patch, use `dsh-mcp worktree apply JOB_ID --approve DIGEST`. Changes apply to working files only. Failed, cancelled, stale or conflicting runs cannot be applied. No automatic cleanup, commit, push or merge. Save changes before manually removing a worktree. See [verification](docs/reports/m5.md).

## M6 · Bounded automatic repairs

Disabled by default. See [local policy](examples/repair-policy.json). Restart after changing it. Set max_repairs on both policy and request, with a maximum of three additional turns. Provide a positive token_budget up to repair_token_limit (default 50000) and verify_files or a previously authorized unittest or pytest suite. Never elevate permissions to enable retries. Workspace-write worktrees support file checks only.

The original execution and corrective turns share the time and token budgets. Optional repair_cost_limit accepts a value such as USD 0.50 and requires matching local prices. Reported usage and estimated costs are soft limits. Completed provider calls and unreported fees can exceed them.

A successful execution with a recognized verification failure can receive a structured correction in the same session and checkout. The bridge pins the selected model, disables automatic failover and reruns the original checks. Consecutive identical failures, uncertain execution, missing usage, cancellation and exhausted budgets stop repairs. Inspect repair.stop, repair.rounds and total_usage. No automatic rollback, commit or merge. [Trial notes](docs/reports/m6.md).

## M7 · Context compaction and memory isolation

Disabled by default. Enable with [the local policy example](examples/context-policy.json) and restart. context_compact_mode accepts off, hint, require or auto with context_compact_tokens between 1024 and 10000000. memory_isolation defaults to compat and optionally strict.

result.context reports prompt-side per-step occupancy (tokens, peak_tokens, status reported/partial/unknown and source). total_usage remains cumulative reported usage. Missing usage degrades to unknown rather than zero. context_threshold_tokens carries the configured threshold.

At or above the threshold: hint adds compact_hint; require returns handoff_required on the next turn until the same task_id supplies handoff_summary or a structured handoff object with goal, completed, files, next_steps, constraints and risks; auto runs one bounded read-only summary rotation. compact=true requests one controlled summary rotation when an existing task and policy mode allow it.

The summary turn counts toward reported usage and must return one strict JSON handoff object without credential-like content. Invalid output, failed summary turns or unknown summary usage retain the old session. Successful rotation archives the previous task and reports compaction plus previous_task_id.

With memory_isolation=strict each task gets a dedicated local session root under the bridge store and the DSH patch forces session-query-sqlite to :memory: with openAt=never. Raw external session_id is denied, session_id is hidden in responses and task listings, and dsh_get_task or dsh_jobs require the matching task_id. Project AGENTS.md and skill files remain shared.

## M8 local dashboard

Run `python -m dsh_mcp dashboard` in your project for the read-only local dashboard. Strict mode requires `--task-id`. Supply `--scope-id` for scoped tasks. Stop with Ctrl+C.

## M9 Antigravity MCP Apps

Ask the full plugin to open the DSH panel or show the current job card. See [scope and action limits](docs/reports/m9.md).
