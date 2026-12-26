"""Independent live runtime configuration with weighted provider/model queue.

Stored at DSH_HOME/mcp-runtime-config.json so the local console can edit
permission ceiling, superagent mode, session mode, compaction mode and the
weighted provider/model queue without touching DSH native configs or requiring
a restart.
"""
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import tempfile

from . import discovery, policy, scope

# Never derive a grant from a tool argument or from a later chdir.
STARTUP_PROJECT = Path.cwd().resolve()
DEFAULT_COMPACT_TOKENS = 64000
HEADLESS_PRESETS = ("ptc", "native")

FILENAME = "mcp-runtime-config.json"
MAX_BYTES = 65536
MAX_QUEUE = 64
ALLOWED_KEYS = frozenset({
    "permission_mode",
    "superagent",
    "follow_host_cwd",
    "agent_preset",
    "session_mode",
    "context_compact_mode",
    "read_token_budget",
    "write_token_budget",
    "codex_enabled",
    "codex_permission_mode",
    "codex_allow_network_env",
    "codex_model",
    "codex_reasoning_effort",
    "codex_timeout_sec",
    "codex_exe",
    "save_result_summary",
    "queue",
})
# Budget semantics (M15.2):
#   0                -> autonomous: no bridge-imposed default cap; usage is still reported.
#   MIN..MAX integer -> explicit soft cap checked against reported usage (never a bill hard limit).
# The legacy positive defaults are kept for upgraded configs that lack the fields and for
# explicit console values, so existing effective limits are never silently relaxed.
AUTO_TOKEN_BUDGET = 0
DEFAULT_READ_TOKEN_BUDGET = 100000
DEFAULT_WRITE_TOKEN_BUDGET = 300000
MIN_TOKEN_BUDGET = 1000
MAX_TOKEN_BUDGET = 10000000
QUEUE_KEYS = frozenset({
    "provider",
    "model",
    "weight",
    "enabled",
    "reasoningEffort",
})
COMPACT_MODES = ("off", "hint", "require", "auto")
SESSION_MODES = ("compat", "strict")
CODEX_MODEL = re.compile(r"[A-Za-z0-9._:/-]{0,128}")
CODEX_REASONING_EFFORTS = ("", "low", "medium", "high", "xhigh", "max")
CODEX_TIMEOUT_MIN = 10
CODEX_TIMEOUT_MAX = 1800
BUILTIN_PRESETS = (
    ("standard", "标准模式"),
    ("chat", "聊天模式"),
    ("ptc", "PTC 模式"),
    ("minimal", "极简模式"),
    ("claude-code", "Claude Code"),
    ("creator", "创造模式"),
)


def config_path(home) -> Path:
    return Path(home) / FILENAME


def _is_clean_text(value, limit=160) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value.strip()) <= limit
        and policy.scrub(value) == value
        and "\n" not in value
        and "\r" not in value
    )


def _preset_label(child: Path) -> str:
    """Label a custom preset directory by name, or an optional clean metadata label."""
    meta = child / "preset.json"
    try:
        if meta.is_file() and discovery.local(meta) and meta.stat().st_size <= 4096:
            data = json.loads(meta.read_text(encoding="utf-8-sig"))
            label = data.get("label") if isinstance(data, dict) else None
            if _is_clean_text(label, 80):
                return label.strip()
    except (OSError, ValueError, TypeError, RuntimeError):
        pass
    return child.name


def budget_valid(value) -> bool:
    """0 means autonomous (no bridge default cap); otherwise a bounded positive soft cap."""
    return type(value) is int and (
        value == AUTO_TOKEN_BUDGET or MIN_TOKEN_BUDGET <= value <= MAX_TOKEN_BUDGET
    )


def codex_timeout_valid(value) -> bool:
    """0 follows the caller default; positive caps are bounded to 10..1800 seconds."""
    return type(value) is int and (
        value == 0 or CODEX_TIMEOUT_MIN <= value <= CODEX_TIMEOUT_MAX
    )


def codex_model_valid(value) -> bool:
    """Empty (default) or a CLI-safe model token; never whitespace or a leading dash."""
    return (
        isinstance(value, str)
        and CODEX_MODEL.fullmatch(value) is not None
        and not value.startswith("-")
    )


def codex_exe_valid(value) -> bool:
    """Accept only an existing absolute local path whose filename is codex.exe."""
    if not isinstance(value, str) or not value or len(value) > 260:
        return False
    if value != value.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    path = Path(value)
    return path.is_absolute() and path.name.lower() == "codex.exe" and discovery.valid(path)


def defaults(rules, autonomous: bool = False) -> dict:
    """Config defaults. autonomous=True is the fresh-install (no file) autonomous mode."""
    read_budget = AUTO_TOKEN_BUDGET if autonomous else DEFAULT_READ_TOKEN_BUDGET
    write_budget = AUTO_TOKEN_BUDGET if autonomous else DEFAULT_WRITE_TOKEN_BUDGET
    return {
        "permission_mode": rules.maximum,
        "superagent": False,
        "follow_host_cwd": bool(getattr(rules, "follow_host_cwd", False)),
        "agent_preset": "",
        "session_mode": rules.memory_isolation,
        "context_compact_mode": rules.context_compact_mode,
        "read_token_budget": read_budget,
        "write_token_budget": write_budget,
        "codex_enabled": True,
        "codex_permission_mode": "read-only",
        "codex_allow_network_env": False,
        "codex_model": "",
        "codex_reasoning_effort": "",
        "codex_timeout_sec": 0,
        "codex_exe": "",
        "save_result_summary": True,
        "queue": [],
    }


def validate(raw, rules=None) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Runtime config must be a JSON object")
    extra = set(raw) - ALLOWED_KEYS
    if extra:
        raise ValueError("Unknown runtime config setting: " + ", ".join(sorted(extra)))
    base = defaults(rules) if rules is not None else {
        "permission_mode": "read-only",
        "superagent": False,
        "follow_host_cwd": False,
        "agent_preset": "",
        "session_mode": "compat",
        "context_compact_mode": "off",
        "read_token_budget": DEFAULT_READ_TOKEN_BUDGET,
        "write_token_budget": DEFAULT_WRITE_TOKEN_BUDGET,
        "codex_enabled": True,
        "codex_permission_mode": "read-only",
        "codex_allow_network_env": False,
        "codex_model": "",
        "codex_reasoning_effort": "",
        "codex_timeout_sec": 0,
        "codex_exe": "",
        "save_result_summary": True,
        "queue": [],
    }
    perm = raw.get("permission_mode", base["permission_mode"])
    if not isinstance(perm, str) or perm not in policy.MODES:
        raise ValueError("Invalid permission_mode")
    superagent = raw.get("superagent", base["superagent"])
    if type(superagent) is not bool:
        raise ValueError("superagent must be a boolean")
    follow_host_cwd = raw.get("follow_host_cwd", base["follow_host_cwd"])
    if type(follow_host_cwd) is not bool:
        raise ValueError("follow_host_cwd must be a boolean")
    agent_preset = raw.get("agent_preset", base["agent_preset"])
    if not isinstance(agent_preset, str) or len(agent_preset) > 80 or (agent_preset and policy.scrub(agent_preset) != agent_preset):
        raise ValueError("Invalid agent_preset")
    session_mode = raw.get("session_mode", base["session_mode"])
    if not isinstance(session_mode, str) or session_mode not in SESSION_MODES:
        raise ValueError("Invalid session_mode")
    compact = raw.get("context_compact_mode", base["context_compact_mode"])
    if not isinstance(compact, str) or compact not in COMPACT_MODES:
        raise ValueError("Invalid context_compact_mode")
    codex_enabled = raw.get("codex_enabled", base["codex_enabled"])
    if type(codex_enabled) is not bool:
        raise ValueError("codex_enabled must be a boolean")
    codex_perm = raw.get("codex_permission_mode", base["codex_permission_mode"])
    if not isinstance(codex_perm, str) or codex_perm not in policy.MODES:
        raise ValueError("Invalid codex_permission_mode")
    codex_net_env = raw.get("codex_allow_network_env", base["codex_allow_network_env"])
    if type(codex_net_env) is not bool:
        raise ValueError("codex_allow_network_env must be a boolean")
    codex_model = raw.get("codex_model", base["codex_model"])
    if not codex_model_valid(codex_model):
        raise ValueError(
            "Invalid codex_model: use up to 128 characters from A-Za-z0-9._:/- and never start with '-'")
    codex_effort = raw.get("codex_reasoning_effort", base["codex_reasoning_effort"])
    if not isinstance(codex_effort, str) or codex_effort not in CODEX_REASONING_EFFORTS:
        raise ValueError(
            "Invalid codex_reasoning_effort: choose '', low, medium, high, xhigh or max")
    codex_timeout = raw.get("codex_timeout_sec", base["codex_timeout_sec"])
    if not codex_timeout_valid(codex_timeout):
        raise ValueError(
            "codex_timeout_sec must be 0 (caller default) or an integer between 10 and 1800")
    codex_exe = raw.get("codex_exe", base["codex_exe"])
    if codex_exe != "" and not codex_exe_valid(codex_exe):
        raise ValueError(
            "Invalid codex_exe: use an existing absolute local path whose filename is codex.exe")
    save_result_summary = raw.get("save_result_summary", base["save_result_summary"])
    if type(save_result_summary) is not bool:
        raise ValueError("save_result_summary must be a boolean")
    read_budget = raw.get("read_token_budget", base["read_token_budget"])
    if not budget_valid(read_budget):
        raise ValueError("read_token_budget must be 0 (autonomous) or an integer between 1000 and 10000000")
    write_budget = raw.get("write_token_budget", base["write_token_budget"])
    if not budget_valid(write_budget):
        raise ValueError("write_token_budget must be 0 (autonomous) or an integer between 1000 and 10000000")
    queue_raw = raw.get("queue", base["queue"])
    if not isinstance(queue_raw, list) or len(queue_raw) > MAX_QUEUE:
        raise ValueError("queue must be a list of up to 64 entries")
    queue = []
    seen = set()
    for item in queue_raw:
        if not isinstance(item, dict):
            raise ValueError("queue item must be an object")
        qextra = set(item) - QUEUE_KEYS
        if qextra:
            raise ValueError("Unknown queue key: " + ", ".join(sorted(qextra)))
        provider = item.get("provider", "")
        model = item.get("model", "")
        if not _is_clean_text(provider) or not _is_clean_text(model):
            raise ValueError("Invalid provider or model in queue")
        provider, model = provider.strip(), model.strip()
        key = (provider, model)
        if key in seen:
            raise ValueError("Duplicate provider/model in queue")
        seen.add(key)
        weight = item.get("weight", 100)
        if type(weight) is not int or not 1 <= weight <= 1000:
            raise ValueError("weight must be an integer between 1 and 1000")
        enabled = item.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        effort = item.get("reasoningEffort", "")
        if not isinstance(effort, str) or len(effort) > 40 or (effort and policy.scrub(effort) != effort):
            raise ValueError("Invalid reasoningEffort in queue")
        queue.append({
            "provider": provider,
            "model": model,
            "weight": weight,
            "enabled": enabled,
            "reasoningEffort": effort.strip(),
        })
    if rules is not None and getattr(rules, "providers", ()):
        allowed = set(rules.providers)
        for entry in queue:
            if entry["enabled"] and entry["provider"] not in allowed:
                raise ValueError(
                    "Queue model " + entry["provider"] + "/" + entry["model"]
                    + " is disabled by policy; allowed providers: " + ", ".join(sorted(allowed)))
    return {
        "permission_mode": perm,
        "superagent": superagent,
        "follow_host_cwd": follow_host_cwd,
        "agent_preset": agent_preset.strip(),
        "session_mode": session_mode,
        "context_compact_mode": compact,
        "read_token_budget": read_budget,
        "write_token_budget": write_budget,
        "codex_enabled": codex_enabled,
        "codex_permission_mode": codex_perm,
        "codex_allow_network_env": codex_net_env,
        "codex_model": codex_model,
        "codex_reasoning_effort": codex_effort,
        "codex_timeout_sec": codex_timeout,
        "codex_exe": codex_exe,
        "save_result_summary": save_result_summary,
        "queue": queue,
    }


INVALID_WARNING = (
    "Runtime config was rejected, so defaults are active; fix the file or save again "
    "from the local console."
)


def _safe_error(exc) -> str:
    """Return a short, secret-free description of a validation failure."""
    text = str(exc) or type(exc).__name__
    cleaned = policy.scrub(text).replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:160] or "Runtime config is invalid"


def load_report(home, rules) -> tuple[dict, str, str, str]:
    """Hot-reload runtime config as (config, status, error, warning).

    status is 'configured'|'default'|'invalid'. When validation fails the readable,
    secret-free error explains the downgrade and warning states that defaults are active.
    A missing file (fresh install) reports status='default' with autonomous budgets (0).
    An unreadable or invalid file falls back conservatively to the legacy positive caps,
    never silently to unlimited.
    """
    path = config_path(home)
    if not path.exists():
        return defaults(rules, autonomous=True), "default", "", ""
    try:
        if not path.is_absolute() or not discovery.local(path):
            return defaults(rules), "invalid", "Runtime config path is not a safe local file", INVALID_WARNING
        if path.stat().st_size > MAX_BYTES:
            return defaults(rules), "invalid", f"Runtime config exceeds {MAX_BYTES} bytes", INVALID_WARNING
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError:
            return defaults(rules), "invalid", "Runtime config is not valid JSON", INVALID_WARNING
        return validate(data, rules), "configured", "", ""
    except ValueError as exc:
        return defaults(rules), "invalid", _safe_error(exc), INVALID_WARNING
    except OSError:
        return defaults(rules), "invalid", "Cannot read the runtime config file", INVALID_WARNING
    except (TypeError, RuntimeError):
        return defaults(rules), "invalid", "Runtime config could not be validated", INVALID_WARNING


def load(home, rules) -> tuple[dict, str]:
    """Hot-reload runtime config. Returns (config, status: 'configured'|'default'|'invalid')."""
    config, status, _error, _warning = load_report(home, rules)
    return config, status


def save(home, raw, rules=None) -> dict:
    """Validate and atomically write DSH_HOME/mcp-runtime-config.json."""
    cleaned = validate(raw, rules)
    home_path = Path(home)
    home_path.mkdir(parents=True, exist_ok=True)
    target = config_path(home_path)
    if target.exists() and not discovery.local(target):
        raise ValueError("Target runtime config is not a safe local file")
    payload = json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n"
    if len(payload.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Runtime config exceeds size limit")
    fd, tmp_name = tempfile.mkstemp(prefix=".runtime-cfg-", suffix=".tmp", dir=str(home_path))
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


def ordered_queue(cfg: dict, available: set | None = None, cooldowns: set | None = None) -> list[dict]:
    """Return enabled queue entries sorted by weight desc (ties keep configured order)."""
    cooling = cooldowns or set()
    rows = []
    for idx, item in enumerate(cfg.get("queue") or []):
        if not item.get("enabled", True):
            continue
        key = (item["provider"], item["model"])
        if available is not None and key not in available:
            continue
        if key in cooling:
            continue
        rows.append((item["weight"], -idx, item))
    rows.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [dict(item) for _, _, item in rows]


def effective_permission(cfg: dict, rules) -> str:
    """The console can reduce the operator ceiling, never raise it."""
    requested = cfg.get("permission_mode") or rules.maximum
    return min(requested, rules.maximum, key=policy.MODES.index)


def effective_policy(rules, cfg):
    follow = bool(cfg.get("follow_host_cwd"))
    root = STARTUP_PROJECT
    windows = Path(os.environ.get("SystemRoot", "C:/Windows")).resolve()
    if (scope.desktop_bundle() or root.parent == root or root == Path.home().resolve() or root.is_relative_to(windows)
            or not discovery.valid(root, directory=True)):
        root = None
    strict = rules.memory_isolation == "strict" or cfg.get("session_mode") == "strict"
    mode = cfg.get("context_compact_mode", rules.context_compact_mode)
    if rules.context_compact_mode == "require":
        mode = "require"
    threshold = (rules.context_compact_tokens or DEFAULT_COMPACT_TOKENS) if mode != "off" else 0
    return replace(rules, maximum=effective_permission(cfg, rules),
                   follow_host_cwd=follow, host_root=root if follow else None,
                   memory_isolation="strict" if strict else "compat",
                   context_compact_mode=mode, context_compact_tokens=threshold)


def live_policy(home):
    rules = policy.Policy.load(home)
    cfg, status = load(home, rules)
    if status == "invalid":
        # A damaged live file must not restore wider policy grants.
        cfg.update(permission_mode="read-only", session_mode="strict")
    return effective_policy(rules, cfg)


def resolve_primary(cfg: dict, catalog: dict, default_cfg: dict, rules, cooldowns: set | None = None):
    """Choose the primary (provider, model, effort) from weighted queue or fallback to allowed catalog."""
    default_provider = str(default_cfg.get("provider", ""))
    allowed = {k: v for k, v in catalog.items() if rules.allows(k[0], default_provider)}
    ranked = ordered_queue(cfg, available=set(allowed), cooldowns=cooldowns)
    if ranked:
        top = ranked[0]
        return top["provider"], top["model"], top.get("reasoningEffort", "")
    # If all enabled queued models are cooling down, ignore cooldown before giving up.
    ranked_any = ordered_queue(cfg, available=set(allowed), cooldowns=None)
    if ranked_any:
        top = ranked_any[0]
        return top["provider"], top["model"], top.get("reasoningEffort", "")
    # Use desktop default if allowed by policy.
    if default_provider and rules.allows(default_provider, default_provider):
        return (
            default_provider,
            str(default_cfg.get("model", "")),
            str(default_cfg.get("reasoningEffort", "")),
        )
    # Real-device fix: if desktop default is disallowed by policy, fall back to the first allowed model.
    if allowed:
        (p, m), meta = next(iter(sorted(allowed.items())))
        efforts = meta.get("reasoningEfforts") or []
        return p, m, (efforts[0] if efforts else "")
    return default_provider, str(default_cfg.get("model", "")), str(default_cfg.get("reasoningEffort", ""))


def discover_desktop_meta(home) -> dict:
    """Read non-secret DSH desktop defaults: permission preset and agent presets."""
    import yaml
    from . import capabilities as caps

    presets = [{"id": pid, "label": label, "source": "builtin"} for pid, label in BUILTIN_PRESETS]
    seen = {pid for pid, _ in BUILTIN_PRESETS}
    preset_dir = Path(home) / ".agent-presets"
    if preset_dir.is_dir():
        for child in sorted(preset_dir.iterdir()):
            if child.is_dir() and child.name not in seen and len(child.name) <= 80:
                presets.append({"id": child.name, "label": _preset_label(child), "source": "custom"})
                seen.add(child.name)
    dsh_permission = ""
    dsh_permission_presets: list[str] = []
    dsh_agent_preset = ""
    patch = Path(home) / "profiles" / "desktop" / "cordis.patch.yml"
    if patch.is_file() and discovery.local(patch):
        try:
            raw = yaml.load(patch.read_text(encoding="utf-8-sig"), Loader=caps.StaticLoader)
            if isinstance(raw, list):
                for row in raw:
                    if not isinstance(row, dict):
                        continue
                    cfg = row.get("config") or {}
                    if not isinstance(cfg, dict):
                        continue
                    if row.get("id") == "permission":
                        dp = cfg.get("defaultPreset")
                        if isinstance(dp, str):
                            dsh_permission = dp
                        ps = cfg.get("presets")
                        if isinstance(ps, dict):
                            dsh_permission_presets = [str(k) for k in ps.keys()]
                    elif row.get("id") == "agent-preset-registry":
                        sd = cfg.get("selectedDefault") or cfg.get("default")
                        if isinstance(sd, str):
                            dsh_agent_preset = sd
        except Exception:
            pass
    if dsh_agent_preset and dsh_agent_preset not in seen:
        presets.append({"id": dsh_agent_preset, "label": dsh_agent_preset, "source": "desktop"})
    return {
        "dsh_permission": dsh_permission,
        "dsh_permission_presets": dsh_permission_presets,
        "dsh_agent_preset": dsh_agent_preset,
        "agent_presets": presets,
    }


def snapshot(home, rules, discovered_providers: list[dict], default_cfg: dict, cooldowns: set | None = None) -> dict:
    """Build a secret-free view for the local console and dsh_ready."""
    cfg, status, error, warning = load_report(home, rules)
    if status == "invalid":
        cfg.update(permission_mode="read-only", session_mode="strict")
    effective = effective_policy(rules, cfg)
    meta = discover_desktop_meta(home)
    available = {}
    models_list = []
    for p in discovered_providers:
        pid = str(p.get("provider", ""))
        for m in p.get("models") or []:
            mid = str(m.get("id", ""))
            if not pid or not mid:
                continue
            efforts = m.get("reasoningEfforts") or []
            available[(pid, mid)] = {"reasoningEfforts": efforts}
            models_list.append({
                "provider": pid,
                "model": mid,
                "displayName": str(p.get("displayName") or pid),
                "reasoningEfforts": efforts,
                "policyAllowed": rules.allows(pid, str(default_cfg.get("provider", ""))),
            })
    active_p, active_m, active_e = resolve_primary(cfg, available, default_cfg, rules, cooldowns=cooldowns)
    ranked = ordered_queue(cfg, available=set(available), cooldowns=cooldowns)
    read_budget = cfg.get("read_token_budget", DEFAULT_READ_TOKEN_BUDGET)
    write_budget = cfg.get("write_token_budget", DEFAULT_WRITE_TOKEN_BUDGET)
    autonomous = read_budget == AUTO_TOKEN_BUDGET and write_budget == AUTO_TOKEN_BUDGET
    try:
        from . import version_info
        version_summary = version_info.summary(home=home)
    except Exception:
        version_summary = {}
    try:
        from . import codex_worker
        codex_status = codex_worker.status(cfg, rules)
    except Exception:
        codex_status = {
            "enabled": bool(cfg.get("codex_enabled", True)),
            "available": False,
            "source": "missing",
            "model": str(cfg.get("codex_model") or ""),
            "reasoning_effort": str(cfg.get("codex_reasoning_effort") or ""),
            "timeout_sec": cfg.get("codex_timeout_sec", 0),
            "mode": "read-only-ephemeral",
            "warning": "Codex status is unavailable",
        }
    try:
        from . import codex_worker
        codex_models = codex_worker.list_models()
        if not isinstance(codex_models, list):
            codex_models = []
        codex_models = codex_models[:100]
    except Exception:
        codex_models = []
    return {
        "status": status,
        "error": error,
        "warning": warning,
        "config": cfg,
        "effective_permission": effective.maximum,
        "superagent_active": bool(cfg.get("superagent") and effective.maximum == "danger-full-access"),
        "host_project": str(effective.host_root) if effective.host_root else "",
        "host_binding": scope.desktop_bundle(),
        "context_compact_tokens": effective.context_compact_tokens,
        "superagent": bool(cfg.get("superagent")),
        "follow_host_cwd": bool(cfg.get("follow_host_cwd")),
        "agent_preset": cfg.get("agent_preset") or "ptc",
        "headless_presets": list(HEADLESS_PRESETS),
        "dsh_permission": meta["dsh_permission"],
        "dsh_permission_presets": meta["dsh_permission_presets"],
        "dsh_agent_preset": meta["dsh_agent_preset"],
        "agent_presets": meta["agent_presets"],
        "session_mode": effective.memory_isolation,
        "context_compact_mode": effective.context_compact_mode,
        "read_token_budget": read_budget,
        "write_token_budget": write_budget,
        "budget_mode": "autonomous" if autonomous else "limited",
        "budget_source": {"default": "default", "configured": "configured"}.get(status, "fallback"),
        "active_primary": (
            {"provider": active_p, "model": active_m, "reasoningEffort": active_e}
            if active_p else {}
        ),
        "ordered_queue": ranked,
        "discovered": models_list,
        "default_model": {
            k: str(default_cfg.get(k, "")) for k in ("provider", "model", "reasoningEffort")
        } if default_cfg else {},
        "policy_maximum": rules.maximum,
        "policy_providers": list(rules.providers),
        "cooling_down": sorted(f"{p}/{m}" for p, m in (cooldowns or set())),
        "codex_status": codex_status,
        "codex_models": codex_models,
        "version": version_summary,
    }
