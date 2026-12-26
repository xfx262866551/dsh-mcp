"""Local dashboard. Reads never start the executor or migrate its databases."""
import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import time
from urllib.parse import urlparse
import webbrowser

from . import __version__, codex_worker, discovery, history, policy, runtime_config, scope, updates, version_info
from .dashboard_ui import PAGE

LIMIT = 500
PLUGIN_ENV_KEYS = ("DSH_MCP_NODE", "DSH_MCP_CLI_JS", "DSH_MCP_POLICY",
                   "DSH_MCP_CODEX_EXE", "DSH_MCP_HOME", "DSH_MCP_ROOT")
HEALTH_ERROR_LIMIT = 120


def _load_plugin_env(plugin_root=None):
    """Fill missing whitelisted environment variables from the local plugin mcp.json only."""
    applied = {}
    try:
        base = (Path(plugin_root) if plugin_root is not None
                else Path.home() / ".gemini" / "config" / "plugins" / "dsh-delegate")
        path = base if base.is_file() or base.suffix.lower() == ".json" else base / "mcp.json"
        if not path.is_absolute():
            path = path.resolve()
        if path.resolve() != path.absolute() or not discovery.local(path):
            return applied
        if not path.is_file() or path.stat().st_size > 65536:
            return applied
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return applied
        env = None
        servers = data.get("mcpServers")
        if isinstance(servers, dict):
            entry = servers.get("dsh")
            if not isinstance(entry, dict):
                entry = next((value for value in servers.values() if isinstance(value, dict)), {})
            env = entry.get("env") if isinstance(entry, dict) else None
        if not isinstance(env, dict):
            env = data.get("env")
        if not isinstance(env, dict):
            return applied
        for key in PLUGIN_ENV_KEYS:
            if key in os.environ or key not in env:
                continue
            value = env[key]
            if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                continue
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                continue
            os.environ[key] = value
            applied[key] = value
    except (OSError, ValueError, TypeError, RuntimeError):
        return applied
    return applied


def _cooling_keys(cooling):
    keys, providers = set(), set()
    if not cooling:
        return keys, providers
    items = cooling.keys() if isinstance(cooling, dict) else cooling
    for item in items:
        provider = model = None
        if isinstance(item, dict):
            provider, model = item.get("provider"), item.get("model")
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            provider, model = item
        elif isinstance(item, str) and item:
            keys.add(item)
            continue
        if isinstance(provider, str) and isinstance(model, str) and provider:
            if model == "*":
                providers.add(provider)
            elif model:
                keys.add(provider + "/" + model)
    return keys, providers


def _row_attempts(row):
    if not isinstance(row, dict):
        return []
    sources = [row.get("attempts")]
    for field in ("result", "routing"):
        nested = row.get(field)
        if isinstance(nested, dict):
            sources.append(nested.get("attempts"))
    for source in sources:
        if isinstance(source, list):
            return [item for item in source if isinstance(item, dict)]
    if isinstance(row.get("provider"), str) and isinstance(row.get("model"), str):
        return [row]
    return []


def provider_health(rows, cooling=None, window_days=None, now=None):
    """Recent per provider/model health derived from job attempt records."""
    cooling_keys, cooling_providers = _cooling_keys(cooling)
    cutoff = None
    if (isinstance(window_days, (int, float)) and not isinstance(window_days, bool)
            and window_days > 0):
        reference = now if isinstance(now, (int, float)) and not isinstance(now, bool) else time.time()
        cutoff = float(reference) - float(window_days) * 86400
    timed = []
    for index, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        stamp = row.get("finished_at") or row.get("started_at") or row.get("ts")
        if (cutoff is not None and isinstance(stamp, (int, float))
                and not isinstance(stamp, bool) and stamp < cutoff):
            continue
        order = stamp if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) else index
        timed.append((order, index, row))
    timed.sort(key=lambda item: (item[0], item[1]))
    stats = {}
    total_ok = total_fail = 0
    elapsed_total = 0.0
    elapsed_count = 0

    def bucket(key):
        return stats.setdefault(key, dict(ok_count=0, fail_count=0, elapsed_total=0.0,
                                          elapsed_count=0, last_ok=None, last_error="", samples=0))

    for key in cooling_keys:
        bucket(key)
    for _, _, row in timed:
        for attempt in _row_attempts(row):
            provider, model = attempt.get("provider"), attempt.get("model")
            if not isinstance(provider, str) or not isinstance(model, str) or not provider or not model:
                continue
            item = bucket(provider + "/" + model)
            item["samples"] += 1
            ok = attempt.get("ok")
            if ok is True:
                item["ok_count"] += 1
                total_ok += 1
                item["last_ok"] = True
            elif ok is False:
                item["fail_count"] += 1
                total_fail += 1
                item["last_ok"] = False
            elapsed = attempt.get("elapsed_sec", attempt.get("elapsed"))
            if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool):
                item["elapsed_total"] += max(0.0, float(elapsed))
                item["elapsed_count"] += 1
                elapsed_total += max(0.0, float(elapsed))
                elapsed_count += 1
            error = attempt.get("error")
            if isinstance(error, str) and error.strip():
                item["last_error"] = policy.scrub(
                    error.replace("\r", " ").replace("\n", " ")).strip()[:HEALTH_ERROR_LIMIT]
    health = {}
    for key in sorted(stats):
        item = stats[key]
        provider = key.split("/", 1)[0]
        if key in cooling_keys or provider in cooling_providers:
            status = "cooling"
        elif item["samples"] == 0 or (item["ok_count"] == 0 and item["fail_count"] == 0):
            status = "unknown"
        elif item["last_ok"] is False:
            status = "failing"
        elif item["last_ok"] is True:
            status = "healthy"
        else:
            status = "unknown"
        avg = round(item["elapsed_total"] / item["elapsed_count"], 2) if item["elapsed_count"] else 0
        health[key] = {
            "status": status,
            "ok_count": item["ok_count"],
            "fail_count": item["fail_count"],
            "avg_elapsed_sec": avg,
            "last_error": item["last_error"],
        }
    if window_days is not None:
        samples = total_ok + total_fail
        ranked = []
        for key, item in health.items():
            count = item["ok_count"] + item["fail_count"]
            if count:
                ranked.append((-(item["ok_count"] / count), -item["ok_count"],
                               item["avg_elapsed_sec"], key))
        health["window_days"] = int(window_days)
        health["summary"] = {
            "total_ok": total_ok,
            "total_fail": total_fail,
            "success_rate": round(100.0 * total_ok / samples, 2) if samples else 0,
            "avg_elapsed_sec": round(elapsed_total / elapsed_count, 2) if elapsed_count else 0,
            "top_provider": min(ranked)[3] if ranked else None,
        }
    return health


def health_7d(store, now=None):
    """Seven-day channel health summary from the local job journal (read-only)."""
    rows = []
    if store:
        try:
            for row, _ in records(store, "jobs", "", "", "", False):
                if isinstance(row, dict):
                    rows.append(row)
        except Exception:
            rows = []
    return provider_health(rows, None, window_days=7, now=now)


PROBE_TIMEOUT = 2.0


def _probe_home(home):
    if home is not None:
        return Path(home)
    configured = os.environ.get("DSH_HOME")
    if configured:
        return Path(configured)
    return Path.home() / ".dsh"


def _probe_reason(exc):
    text = str(exc) if exc is not None else ""
    text = policy.scrub(text).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"(?i)\bhttps?://[^\s]+", "<endpoint>", text)
    text = re.sub(r"(?i)(?:[a-z]:\\[^\s]+|/(?:[^\s/]+/){2,}[^\s]+)", "<path>", text)
    return text.strip()[:120] or "unreachable"


def _provider_endpoints(home):
    """Collect only configured baseURL strings; never read credentials or auth fields."""
    endpoints = {}
    if home is None:
        return endpoints
    try:
        from . import capabilities
        patch = Path(home) / "profiles" / "desktop" / "cordis.patch.yml"
        raw = capabilities.read(patch, 524288)
        for item in capabilities.entries(raw):
            if not isinstance(item, dict) or item.get("id") != "llm-pi-ai":
                continue
            providers = (item.get("config") or {}).get("providers") or {}
            if not isinstance(providers, dict):
                continue
            for pid, pcfg in providers.items():
                if not isinstance(pid, str) or not isinstance(pcfg, dict):
                    continue
                url = pcfg.get("baseURL") or pcfg.get("baseUrl") or pcfg.get("endpoint")
                if isinstance(url, str) and url.strip():
                    endpoints[pid] = url.strip()
                else:
                    endpoints.setdefault(pid, "")
    except Exception:
        pass
    return endpoints


def _config_providers(config):
    providers = []
    if not isinstance(config, dict):
        return providers
    sources = [config]
    if isinstance(config.get("config"), dict):
        sources.insert(0, config["config"])
    for source in sources:
        queue = source.get("queue")
        if isinstance(queue, list):
            for item in queue:
                if isinstance(item, dict):
                    pid = item.get("provider")
                    if isinstance(pid, str) and pid and pid not in providers:
                        providers.append(pid)
        configured = source.get("providers")
        if isinstance(configured, dict):
            for pid in configured:
                if isinstance(pid, str) and pid and pid not in providers:
                    providers.append(pid)
        elif isinstance(configured, list):
            for item in configured:
                pid = item.get("provider") or item.get("id") if isinstance(item, dict) else item
                if isinstance(pid, str) and pid and pid not in providers:
                    providers.append(pid)
        discovered = source.get("discovered")
        if isinstance(discovered, list):
            for item in discovered:
                pid = item.get("provider") if isinstance(item, dict) else None
                if isinstance(pid, str) and pid and pid not in providers:
                    providers.append(pid)
    return providers


def _config_endpoints(config):
    endpoints = {}
    if not isinstance(config, dict):
        return endpoints
    sources = [config]
    if isinstance(config.get("config"), dict):
        sources.append(config["config"])
    for source in sources:
        configured = source.get("providers")
        items = []
        if isinstance(configured, dict):
            items = [(pid, pcfg) for pid, pcfg in configured.items()]
        elif isinstance(configured, list):
            items = [(item.get("provider") or item.get("id"), item)
                     for item in configured if isinstance(item, dict)]
        for pid, pcfg in items:
            if not isinstance(pid, str) or not isinstance(pcfg, dict):
                continue
            url = pcfg.get("baseURL") or pcfg.get("baseUrl") or pcfg.get("endpoint")
            if isinstance(url, str) and url.strip():
                endpoints[pid] = url.strip()
    return endpoints


def _probe_endpoint(url, timeout=PROBE_TIMEOUT):
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if scheme not in ("http", "https") or not host:
            return {"status": "unreachable", "reason": "invalid_endpoint"}
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return {"status": "unreachable", "reason": "invalid_endpoint"}
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=min(float(timeout), PROBE_TIMEOUT)):
            pass
    except Exception as exc:
        return {"status": "unreachable", "reason": _probe_reason(exc),
                "host": host, "port": port}
    return {"status": "reachable", "latency_ms": int((time.monotonic() - started) * 1000),
            "host": host, "port": port}


def _probe_cli_node():
    env = os.environ
    try:
        saved = discovery.read_selection(Path.home()) or {}
    except Exception:
        saved = {}
    suffix = discovery.SUFFIX

    def first_file(candidates):
        for source, value in candidates:
            if not isinstance(value, str) or not value.strip():
                continue
            try:
                path = Path(value)
                if path.is_file():
                    return source
            except (OSError, ValueError, TypeError):
                continue
        return "missing"

    root_env = env.get("DSH_MCP_ROOT") or saved.get("DSH_MCP_ROOT")
    cli_candidates = [
        ("env", env.get("DSH_MCP_CLI_JS")), ("saved", saved.get("DSH_MCP_CLI_JS")),
        ("root", str(Path(root_env) / suffix) if root_env else ""),
        ("path", shutil.which("dsh-cli.cjs") or ""),
    ]
    node_candidates = [
        ("env", env.get("DSH_MCP_NODE")), ("saved", saved.get("DSH_MCP_NODE")),
        ("path", shutil.which("node.exe") or ""), ("path", shutil.which("node") or ""),
    ]
    cli_source = first_file(cli_candidates)
    node_source = first_file(node_candidates)
    return ({"status": "ok" if cli_source != "missing" else "missing", "source": cli_source},
            {"status": "ok" if node_source != "missing" else "missing", "source": node_source})


def probe_channels(home=None, config=None, rules=None):
    """Lightweight read-only channel liveness probe; never calls a model or returns credentials."""
    flat = {}
    if isinstance(config, dict):
        flat = config["config"] if isinstance(config.get("config"), dict) else config
    elif home is not None:
        try:
            active_rules = rules if rules is not None else policy.Policy.load(home)
            loaded, _status, _error, _warning = runtime_config.load_report(home, active_rules)
            if isinstance(loaded, dict):
                flat = loaded
        except Exception:
            flat = {}
    try:
        codex_info = codex_worker.status(flat, rules)
    except Exception:
        codex_info = {"enabled": True, "available": False, "source": "missing",
                      "mode": "read-only-ephemeral", "warning": "Codex status is unavailable"}
    if codex_info.get("available"):
        codex_status = "available"
    elif codex_info.get("enabled") is False:
        codex_status = "disabled"
    else:
        codex_status = "unavailable"
    codex_channel = {
        "channel": "codex",
        "status": codex_status,
        "enabled": bool(codex_info.get("enabled", True)),
        "available": bool(codex_info.get("available")),
        "source": str(codex_info.get("source") or "missing"),
        "mode": str(codex_info.get("mode") or ""),
    }
    if codex_info.get("warning"):
        codex_channel["warning"] = policy.scrub(str(codex_info["warning"]))[:200]
    home_path = _probe_home(home)
    try:
        home_ok = home_path.is_dir()
    except (OSError, ValueError):
        home_ok = False
    cli, node = _probe_cli_node()
    endpoints = _provider_endpoints(home_path)
    provider_config = config if isinstance(config, dict) else flat
    endpoints.update(_config_endpoints(provider_config))
    providers = _config_providers(provider_config)
    for pid in endpoints:
        if pid not in providers:
            providers.append(pid)
    results = []
    for pid in providers:
        entry = {"provider": pid}
        url = endpoints.get(pid)
        if not url:
            entry.update(status="configured", reason="no_endpoint")
        else:
            entry.update(_probe_endpoint(url))
        results.append(entry)
    issues = []
    if not home_ok:
        issues.append("home_missing")
    if cli["status"] != "ok":
        issues.append("cli_missing")
    if node["status"] != "ok":
        issues.append("node_missing")
    if any(item.get("status") == "unreachable" for item in results):
        issues.append("provider_unreachable")
    if not home_ok:
        dsh_status = "unavailable"
    elif issues:
        dsh_status = "degraded"
    else:
        dsh_status = "ok"
    dsh_channel = {
        "channel": "dsh",
        "status": dsh_status,
        "home": {"status": "ok" if home_ok else "missing"},
        "cli": cli,
        "node": node,
        "providers": results,
    }
    if issues:
        dsh_channel["detail"] = ",".join(issues)
    return {"ok": True, "probed_at": int(time.time()),
            "channels": {"codex": codex_channel, "dsh": dsh_channel}}


def records(store, table, wanted="", tag="", job="", rank=False):
    path = store / (table + ".sqlite")
    if not path.exists():
        return
    if path.resolve() != path.absolute():
        raise ValueError("linked database")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if table == "jobs":
            # Rank before selecting the card, just like the queue's transactional check.
            order = "json_extract(data,'$.started_at') DESC, rowid DESC"
            position = ("row_number() OVER (PARTITION BY json_extract(data,'$.cwd'), "
                        "json_extract(data,'$.task_id') ORDER BY " + order + ")") if rank else "1"
            query = f"""SELECT data, pos FROM (
                SELECT id, state, ts, data, {position} AS pos FROM jobs
                WHERE (?='' OR json_extract(data,'$.task_id')=?)
                  AND (?='' OR json_extract(data,'$.scope_id')=?)
            ) WHERE (?='' OR id=?)
            ORDER BY state IN ('queued','running','cancelling','draining') DESC, ts DESC, id DESC"""
            for raw, pos in db.execute(query, (wanted,wanted,tag,tag,job,job)):
                yield json.loads(raw), pos == 1
        elif not job:
            db.row_factory = sqlite3.Row
            prefix = scope.prefix(tag) if tag else ""
            query = """SELECT t.session_id,t.session_root,t.managed,t.cwd,t.task_id,t.turns,t.updated,t.archived,c.context_tokens,c.peak_tokens
                       FROM tasks t LEFT JOIN task_context c USING(cwd,task_id)
                       WHERE (?='' OR t.task_id=?) AND substr(t.task_id,1,length(?))=?
                       ORDER BY t.updated DESC,t.cwd,t.task_id"""
            for row in db.execute(query, (wanted,wanted,prefix,prefix)):
                yield dict(row), True


def number(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def _infer_home(store):
    try:
        path = Path(store)
        if path.parent.name == "mcp-bridge-dev":
            return path.parent.parent
    except (OSError, ValueError):
        pass
    return None


def _runtime_status(home, rules):
    if home is not None:
        try:
            cfg, status, error, warning = runtime_config.load_report(home, rules)
            read_budget = cfg.get("read_token_budget", runtime_config.DEFAULT_READ_TOKEN_BUDGET)
            write_budget = cfg.get("write_token_budget", runtime_config.DEFAULT_WRITE_TOKEN_BUDGET)
            autonomous = (read_budget == runtime_config.AUTO_TOKEN_BUDGET
                          and write_budget == runtime_config.AUTO_TOKEN_BUDGET)
            return dict(status=status, error=error, warning=warning,
                        budget_mode="autonomous" if autonomous else "limited")
        except Exception:
            return dict(status="invalid", error="Runtime config status is unavailable",
                        warning=runtime_config.INVALID_WARNING, budget_mode="limited")
    return dict(status="default", error="", warning="", budget_mode="autonomous")


def _version_summary(home=None, cli=None):
    try:
        return version_info.summary(home=home, cli=cli)
    except Exception:
        return {"bridge_version": __version__, "plugin_version": None, "cli_version": None,
                "db_schema_version": None, "plugin_version_mismatch": False,
                "plugin_version_mismatch_reason": ""}


def selection(rules, task, folder, tag, plugin):
    strict = rules.memory_isolation == "strict"
    if strict and not task:
        raise policy.Denied("strict requires --task-id")
    if plugin and not tag:
        raise policy.Denied("missing scope")
    if tag and not (folder and (scope.valid(tag) if plugin else task and scope.valid(tag, str(folder)))):
        raise policy.Denied("invalid scope")
    return scope.key(tag, task) if tag and task else task


def snapshot(store, rules, task="", folder=None, tag="", *, plugin=False, job="", controls=None,
             page=0, home=None, view="", cooling=None, temporary_summary=None):
    if type(page) is not int or not 0 <= page <= 999999:
        raise ValueError("invalid page")
    strict = rules.memory_isolation == "strict"
    wanted = selection(rules, task, folder, tag, plugin)
    result = dict(jobs=[], tasks=[], strict=strict, now=int(time.time()), limit=LIMIT, page=page, more={})
    job_rows = []
    for table in ("jobs", "tasks"):
        skip = page * LIMIT
        result["more"][table] = False
        for row, latest in records(store, table, wanted, tag if plugin else "", job, bool(controls)):
            key = row.get("task_id") or ""
            if plugin:
                if not key.startswith(scope.prefix(tag)) or Path(row["cwd"]).resolve() != folder:
                    continue
                if table == "jobs" and row.get("scope_id") != tag:
                    continue
                if job and (table != "jobs" or row.get("job_id") != job):
                    continue
            if task and (key != wanted or Path(row["cwd"]).resolve() != folder):
                continue
            if not rules.accepts_row(row):
                continue
            if table == "jobs":
                job_rows.append(row)
            if skip:
                skip -= 1
                continue
            if len(result[table]) == LIMIT:
                result["more"][table] = True
                break
            name = key.split(":", 2)[-1] if key.startswith("ag1:") else key
            item = dict(task=policy.scrub(name)[:100] or "临时任务",
                        project=policy.scrub(Path(row["cwd"]).name)[:80],
                        group=scope.folder_tag(row["cwd"])[:8])
            if table == "jobs":
                if controls:
                    item["actions"] = controls(row) if latest else []
                progress = row.get("progress") or {}
                usage = progress.get("usage") or {}
                status = row["status"]
                started = row.get("started_at")
                finished = row.get("finished_at") or result["now"]
                elapsed = (round(max(0, finished - started), 2)
                           if isinstance(started, (int, float)) and isinstance(finished, (int, float))
                           and not isinstance(started, bool) and not isinstance(finished, bool) else 0)
                # Ignore legacy temporary summaries on disk, even after a restart.
                raw_summary = ""
                if not strict and status == "completed":
                    if row.get("temporary") or row.get("executor") == "codex":
                        if temporary_summary is not None:
                            raw_summary = temporary_summary(row["job_id"])
                    else:
                        raw_summary = row.get("result_summary")
                summary = policy.scrub(raw_summary)[:2000] if isinstance(raw_summary, str) else ""
                item.update(executor=row.get("executor", "dsh"), id=policy.scrub(row["job_id"])[:64], status=row["status"],
                            at=int(row["started_at"]), end=int(row.get("finished_at") or 0),
                            total=number(usage.get("totalTokens")), net=number(policy.budget_tokens(usage)),
                            partial=bool(progress.get("unreported_steps")), budget=number(row.get("budget")),
                            budget_exceeded=bool(row.get("budget_exceeded")),
                            steps=number(progress.get("steps")), tools=number(progress.get("tool_calls")),
                            context=number((progress.get("context") or {}).get("tokens")),
                            elapsed_sec=elapsed, result_summary=summary)
                if status == "running":
                    last = progress.get("last_event", row.get("run_at", started))
                    if isinstance(last, (int, float)) and not isinstance(last, bool):
                        silent = max(0, int(result["now"] - last))
                        item["silent_sec"] = silent
                        item["possibly_stalled"] = silent >= 120
            else:
                if row["managed"] and row["session_id"]:
                    item["ref"] = history.reference(store, row, view)
                item.update(status=history.STATES[row["archived"]], at=int(row["updated"]),
                            turns=number(row["turns"]), context=number(row["context_tokens"]),
                            peak=number(row["peak_tokens"]))
            result[table].append(item)
    resolved_home = Path(home) if home is not None else _infer_home(store)
    result["health"] = provider_health(job_rows, cooling)
    result["health_7d"] = provider_health(job_rows, cooling, window_days=7, now=result["now"])
    result["version_info"] = _version_summary(home=resolved_home)
    result["runtime_status"] = _runtime_status(resolved_home, rules)
    return result


def _save_policy_roots(home, roots_raw):
    """Validate and atomically update only the `roots` list in the active policy file."""
    import os, tempfile
    if not isinstance(roots_raw, list) or not roots_raw or len(roots_raw) > 32:
        raise ValueError("roots 必须是 1–32 个本地目录")
    cleaned = []
    seen = set()
    for item in roots_raw:
        if not isinstance(item, str):
            raise ValueError("目录路径必须是字符串")
        raw = item.strip()
        if not raw:
            continue
        p = Path(raw)
        if not p.is_absolute() or not p.is_dir() or not discovery.local(p):
            raise ValueError("目录不存在或不是安全的本地绝对路径: " + raw)
        resolved = str(p.resolve())
        key = resolved.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(resolved)
    if not cleaned:
        raise ValueError("至少保留一个有效项目目录")
    import os as _os
    target, usable = policy.policy_file(_os.environ, home)
    if not usable:
        raise ValueError("当前策略文件路径不可写或不安全")
    existing = json.loads(target.read_text(encoding="utf-8-sig")) if target.is_file() else {}
    if not isinstance(existing, dict):
        raise ValueError("现有策略文件格式异常")
    existing["roots"] = cleaned
    payload = json.dumps(existing, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".policy-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return cleaned


def _discover_desktop_models(home):
    """Best-effort secret-free read of desktop cordis.patch.yml providers/models."""
    patch = Path(home) / "profiles" / "desktop" / "cordis.patch.yml"
    if not patch.is_file() or not discovery.local(patch):
        return [], {}
    try:
        from . import server as bridge
        entries, default_cfg = bridge._load_desktop_model_entries()
    except Exception:
        return [], {}
    out = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("id") != "llm-pi-ai":
            continue
        providers = (entry.get("config") or {}).get("providers") or {}
        if not isinstance(providers, dict):
            continue
        for pid, pcfg in providers.items():
            if not isinstance(pcfg, dict):
                continue
            models = [
                {
                    "id": str(m.get("id", "")),
                    "reasoningEfforts": list((m.get("reasoningEfforts") or {}).keys())
                    if isinstance(m.get("reasoningEfforts"), dict) else [],
                }
                for m in (pcfg.get("models") or [])
                if isinstance(m, dict) and m.get("id")
            ]
            out.append({"provider": str(pid), "displayName": str(pcfg.get("displayName", pid)), "models": models})
    return out, default_cfg if isinstance(default_cfg, dict) else {}


def server(read, config_get=None, config_save=None, version_get=None,
           update_get=None, update_check=None, history_change=None, probe=None):
    secret = secrets.token_urlsafe(32)
    if version_get is None:
        def version_get():
            return version_info.collect_version_info()
    if update_get is None:
        def update_get():
            return updates.read_update_cache(__version__)
    if update_check is None:
        def update_check():
            return updates.check_for_updates(__version__, force=True)
    if probe is None:
        def probe():
            return probe_channels()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _check_origin_auth(self, need_auth=True):
            host = "127.0.0.1:" + str(self.server.server_port)
            if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
                return False
            if need_auth and not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), ("Bearer " + secret).encode()
            ):
                return False
            return True

        def _send(self, code, data, mime="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, code, payload):
            return self._send(code, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode())

        def do_GET(self):
            if not self._check_origin_auth(need_auth=False):
                return self.send_error(403)
            if self.path == "/":
                return self._send(200, PAGE.encode(), "text/html")
            if self.path == "/config":
                if not self._check_origin_auth(need_auth=True):
                    return self.send_error(403)
                if not config_get:
                    return self.send_error(404)
                try:
                    return self._send(200, json.dumps(config_get(), ensure_ascii=False, allow_nan=False).encode())
                except Exception:
                    return self.send_error(503, "Unavailable")
            if self.path == "/version":
                if not self._check_origin_auth(need_auth=True):
                    return self._send_json(403, {"ok": False, "error": "forbidden"})
                try:
                    data = version_get()
                except Exception:
                    return self._send_json(503, {"ok": False, "error": "unavailable"})
                return self._send_json(200, data)
            if self.path == "/update":
                if not self._check_origin_auth(need_auth=True):
                    return self._send_json(403, {"ok": False, "error": "forbidden"})
                try:
                    data = update_get()
                except Exception:
                    return self._send_json(503, {"ok": False, "status": "error",
                                                 "error": "unavailable",
                                                 "message": "Update cache is unavailable"})
                return self._send_json(200, data)
            if match := re.fullmatch(r"/data(?:\?page=([0-9]{1,6}))?", self.path):
                if not self._check_origin_auth(need_auth=True):
                    return self.send_error(403)
                try:
                    page = int(match.group(1) or 0)
                    return self._send(200, json.dumps(read(page) if page else read(), allow_nan=False).encode())
                except Exception:
                    return self.send_error(503, "Unavailable")
            return self.send_error(404)

        def _discard_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return
            if 0 < length <= runtime_config.MAX_BYTES:
                try:
                    self.rfile.read(length)
                except OSError:
                    pass

        def do_POST(self):
            if self.path == "/update/check":
                if not self._check_origin_auth(need_auth=True):
                    self._discard_body()
                    return self._send_json(403, {"ok": False, "status": "error",
                                                 "error": "forbidden",
                                                 "message": "Same-origin token required"})
                try:
                    data = update_check()
                    if not isinstance(data, dict):
                        raise ValueError("invalid response")
                except Exception:
                    return self._send_json(503, {"ok": False, "status": "error",
                                                 "error": "unavailable",
                                                 "message": "Update check failed"})
                return self._send_json(200, data)
            if self.path == "/probe":
                self._discard_body()
                if not self._check_origin_auth(need_auth=True):
                    return self._send_json(403, {"ok": False, "status": "error",
                                                 "error": "forbidden",
                                                 "message": "Same-origin token required"})
                try:
                    data = probe()
                    if not isinstance(data, dict):
                        raise ValueError("invalid response")
                except Exception:
                    return self._send_json(503, {"ok": False, "status": "error",
                                                 "error": "unavailable",
                                                 "message": "Channel probe failed"})
                return self._send_json(200, data)
            if not self._check_origin_auth(need_auth=True):
                self._discard_body()
                return self.send_error(403)
            change = {"/config": config_save, "/history": history_change}.get(self.path)
            if not change:
                self._discard_body()
                return self.send_error(404)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= runtime_config.MAX_BYTES:
                    return self.send_error(400, "Invalid size")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    return self.send_error(400)
                saved = change(body)
                return self._send(200, json.dumps(saved, ensure_ascii=False, allow_nan=False).encode())
            except ValueError as exc:
                return self._send(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode())
            except Exception:
                return self.send_error(503, "Unavailable")

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    return http, f"http://127.0.0.1:{http.server_port}/#{secret}"


def main(argv):
    parser = argparse.ArgumentParser(prog="dsh-mcp dashboard")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--open", action="store_true", help="Open the local dashboard in the default browser")
    parser.add_argument("--task-id", default="", help="Required for strict mode within the current project")
    parser.add_argument("--scope-id", default="", help="Antigravity scope for the selected task")
    args = parser.parse_args(argv)
    _load_plugin_env()
    env = discovery.Environment().initial
    store = env.home / "mcp-bridge-dev" / env.namespace()
    folder = Path.cwd().resolve()

    cache_path = store / updates.CACHE_FILENAME

    def read(page=0):
        return snapshot(store, runtime_config.live_policy(env.home), args.task_id.strip(), folder,
                        args.scope_id, page=page, home=env.home)

    def history_change(body):
        return history.apply(store, runtime_config.live_policy(env.home), body, task=args.task_id.strip(),
                             folder=folder, tag=args.scope_id)

    def version_get():
        return version_info.collect_version_info(home=env.home, cli=env.cli)

    def update_get():
        return updates.read_update_cache(__version__, cache_path)

    def update_check():
        return updates.check_for_updates(__version__, cache_path, force=True)

    def config_get():
        rules = policy.Policy.load(env.home)
        providers, default_cfg = _discover_desktop_models(env.home)
        snap = runtime_config.snapshot(env.home, rules, providers, default_cfg)
        snap["policy_roots"] = [str(r) for r in rules.roots]
        snap["version_info"] = version_info.summary(home=env.home, cli=env.cli)
        snap["runtime_status"] = dict(status=snap.get("status", ""),
                                       error=snap.get("error", ""),
                                       warning=snap.get("warning", ""),
                                       budget_mode=snap.get("budget_mode", "limited"))
        snap["health_7d"] = health_7d(store)
        return snap

    def config_save(raw):
        if isinstance(raw, dict) and "roots" in raw:
            runtime_config.validate({k: v for k, v in raw.items() if k != "roots"}, policy.Policy.load(env.home))
            _save_policy_roots(env.home, raw["roots"])
            raw = {k: v for k, v in raw.items() if k != "roots"}
        rules = policy.Policy.load(env.home)
        runtime_config.save(env.home, raw, rules)
        return {"ok": True, **config_get()}

    def probe():
        rules = policy.Policy.load(env.home)
        return probe_channels(home=env.home, rules=rules)

    try:
        read()
    except policy.Denied:
        parser.error("Check policy. Strict mode requires --task-id and scoped tasks also need --scope-id.")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        parser.error("Cannot read local job data. Check your DSH environment and database version.")
    http, url = server(read, config_get=config_get, config_save=config_save,
                       version_get=version_get, update_get=update_get, update_check=update_check,
                       history_change=history_change, probe=probe)
    banner_version = version_info.collect_version_info(home=env.home, cli=env.cli)
    with http:
        print(f"DSH dashboard | bridge v{banner_version.get('bridge_version')} · "
              f"plugin v{banner_version.get('plugin_version')} | Local only | Ctrl+C to stop\n" + url,
              flush=True)
        if args.open or not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
