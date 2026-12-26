"""Local, secret-free version inventory for the DSH MCP bridge.

All reads are local and bounded: no network requests, no subprocesses and no
writes. The module is safe to import from a copied plugin bundle that has no
dist-info directory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

RELEASE_URL = "https://github.com/xfx262866551/dsh-mcp/releases"
PROTOCOL_VERSION = "2026-01-26"
_PROTOCOL_LABEL = "MCP Apps 2026-01-26"
_VERSION_RE = re.compile(r"^\s*[vV]?(\d+)\.(\d+)\.(\d+)")


def _safe_text(value, limit=120):
    if not isinstance(value, str):
        return ""
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:limit]


def _read_json(path, limit=16384):
    try:
        if not path.is_file() or path.stat().st_size > limit:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


def _metadata_version(metadata_dir):
    for name in ("METADATA", "PKG-INFO"):
        path = metadata_dir / name
        try:
            if not path.is_file() or path.stat().st_size > 262144:
                continue
            for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                if line.lower().startswith("version:"):
                    value = line.split(":", 1)[1].strip()
                    if value:
                        return value
        except (OSError, ValueError):
            continue
    # Fall back to a name encoded as dsh_mcp-2.1.0.dist-info.
    match = re.match(r"dsh[_-]mcp-([^/\\]+?)\.(?:dist|egg)-info$", metadata_dir.name, re.I)
    return match.group(1) if match else None


def _local_metadata(module_dir):
    """Return (version, metadata_dir, direct_url) for metadata beside the module."""
    try:
        parent = module_dir.parent
        entries = sorted(parent.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return None, None, {}
    fallback = (None, None, {})
    for entry in entries:
        name = entry.name.lower()
        if not entry.is_dir():
            continue
        if (name.startswith("dsh_mcp-") or name.startswith("dsh-mcp-")
                or name in ("dsh_mcp.egg-info", "dsh-mcp.egg-info")):
            if name.endswith(".dist-info") or name.endswith(".egg-info"):
                version = _metadata_version(entry)
                direct = _read_json(entry / "direct_url.json") or {}
                direct = direct if isinstance(direct, dict) else {}
                if version:
                    return version, entry, direct
                if fallback[1] is None:
                    fallback = (None, entry, direct)
    return fallback


def _distribution_version(module_dir):
    """Only consult global metadata for the real imported package directory."""
    try:
        actual = Path(__file__).resolve().parent
    except (OSError, RuntimeError):
        actual = None
    if actual is None or module_dir.resolve() != actual:
        return None
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("dsh-mcp")
        except PackageNotFoundError:
            return None
    except Exception:
        return None


def _cli_version(cli_path, home=None):
    if cli_path is None:
        return None
    try:
        from . import discovery
        return discovery.package_version(Path(cli_path))
    except Exception:
        return None


def _find_cli(cli=None, home=None, environ=None):
    env = os.environ if environ is None else environ
    if cli:
        return Path(cli)
    value = env.get("DSH_MCP_CLI_JS")
    if value:
        try:
            p = Path(value)
            if p.is_file():
                return p
        except (OSError, ValueError):
            pass
    root = env.get("DSH_MCP_ROOT")
    if root:
        try:
            from . import discovery
            p = Path(root) / discovery.SUFFIX
            if p.is_file():
                return p
        except Exception:
            pass
    return None


def _upgrade_command(mode, module_dir, bundle_path):
    if mode == "plugin_bundle":
        target = module_dir.parent if bundle_path else None
        shown = str(target) if target else r"$env:USERPROFILE\.gemini\config\plugins\dsh-delegate"
        return 'python ops/m0_package.py "' + shown + '" --upgrade'
    if mode == "wheel":
        return "python -m pip install -U --force-reinstall dsh-mcp"
    if mode == "editable":
        return "python -m pip install -U -e ."
    return "git pull; python -m pip install -U -e ."


def collect_version_info(home=None, *, cli=None, module_dir=None, bridge_version=None,
                         plugin_version=None, package_version=None, environ=None):
    """Collect a unified, JSON-safe version summary from local files only."""
    from . import __version__ as module_version, PLUGIN_VERSION as module_plugin

    module_dir = Path(module_dir or Path(__file__).resolve().parent)
    bridge_version = str(bridge_version or module_version)
    plugin_version = str(plugin_version or module_plugin)
    env = os.environ if environ is None else environ

    bundle_candidates = [module_dir.parent / "bundle_version.json",
                         module_dir / "bundle_version.json"]
    if env.get("DSH_MCP_PLUGIN_MODE") == "1":
        bundle_candidates.reverse()
    bundle_path = None
    bundle_data = None
    bundle_version = None
    bundle_plugin_version = None
    mismatch_reasons = []
    for candidate in dict.fromkeys(bundle_candidates):
        try:
            exists = candidate.is_file()
        except OSError:
            exists = False
        if not exists:
            continue
        bundle_path = candidate
        data = _read_json(candidate)
        if isinstance(data, dict):
            bundle_data = data
            recorded = data.get("dsh_mcp_version")
            if isinstance(recorded, str) and recorded.strip():
                bundle_version = recorded.strip()
            recorded_plugin = data.get("plugin_version")
            if isinstance(recorded_plugin, str) and recorded_plugin.strip():
                bundle_plugin_version = recorded_plugin.strip()
            if bundle_version and bundle_version != bridge_version:
                mismatch_reasons.append(
                    "bundle records bridge " + bundle_version + " but module is " + bridge_version)
            if bundle_plugin_version and bundle_plugin_version != plugin_version:
                mismatch_reasons.append(
                    "bundle records plugin " + bundle_plugin_version + " but module is " + plugin_version)
        else:
            mismatch_reasons.append("bundle_version.json is unreadable")
        break

    # Package metadata beside the module (wheel/site-packages) or editable metadata.
    local_version, metadata_dir, direct_url = _local_metadata(module_dir)
    if package_version is None:
        package_version = local_version
        if package_version is None:
            package_version = _distribution_version(module_dir)

    site_packages = any(part.lower() in ("site-packages", "dist-packages")
                        for part in module_dir.parts)
    editable_meta = False
    if isinstance(direct_url, dict):
        dir_info = direct_url.get("dir_info")
        editable_meta = isinstance(dir_info, dict) and bool(dir_info.get("editable"))
    if bundle_path is not None or env.get("DSH_MCP_PLUGIN_MODE") == "1":
        install_mode = "plugin_bundle"
    elif editable_meta:
        install_mode = "editable"
    elif metadata_dir is not None and metadata_dir.name.lower().endswith(".egg-info") \
            and (module_dir.parent / "pyproject.toml").is_file():
        install_mode = "editable"
    elif site_packages or (metadata_dir is not None and metadata_dir.name.lower().endswith(".dist-info")):
        install_mode = "wheel"
    elif (module_dir.parent / "pyproject.toml").is_file() or (module_dir.parent / ".git").exists():
        install_mode = "source"
    else:
        install_mode = "source"

    cli_path = _find_cli(cli, home, env)
    cli_version = _cli_version(cli_path, home)
    try:
        from . import sessions
        db_schema_version = int(sessions.SCHEMA_VERSION)
    except Exception:
        db_schema_version = None

    mismatch = bool(mismatch_reasons)
    return {
        "bridge_version": bridge_version,
        "package_version": package_version,
        "bundle_version": bundle_version,
        "plugin_version": plugin_version,
        "cli_version": cli_version,
        "protocol_version": PROTOCOL_VERSION,
        "protocol_label": _PROTOCOL_LABEL,
        "db_schema_version": db_schema_version,
        "install_mode": install_mode,
        "plugin_version_mismatch": mismatch,
        "plugin_version_mismatch_reason": "; ".join(mismatch_reasons),
        "upgrade_command": _upgrade_command(install_mode, module_dir, bundle_path),
        "release_url": RELEASE_URL,
    }


def summary(info=None, **kwargs):
    """Return the compact version summary embedded in dashboard/panel payloads."""
    data = info if isinstance(info, dict) else collect_version_info(**kwargs)
    return {
        "bridge_version": data.get("bridge_version"),
        "plugin_version": data.get("plugin_version"),
        "cli_version": data.get("cli_version"),
        "db_schema_version": data.get("db_schema_version"),
        "plugin_version_mismatch": bool(data.get("plugin_version_mismatch")),
        "plugin_version_mismatch_reason": data.get("plugin_version_mismatch_reason") or "",
    }
