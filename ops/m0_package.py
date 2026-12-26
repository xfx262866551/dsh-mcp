"""Prepare one local Antigravity plugin. This command never installs or edits client config."""
import argparse
import json
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins" / "antigravity"
VERSION_FILE = "bundle_version.json"
# Files and folders owned by the packaged plugin. Anything else in the target stays put.
PLUGIN_FILES = ("plugin.json", "hooks.json", "context.py", "serve.py", "mcp.json", VERSION_FILE)
PLUGIN_DIRS = ("skills", "dsh_mcp")


def manual_server(config):
    if not config.exists():
        return False
    try:
        obj = json.loads(config.read_text(encoding="utf-8-sig"))
        servers = obj["mcpServers"]
        if not isinstance(servers, dict):
            raise ValueError()
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                raise ValueError()
            command = json.dumps([entry.get("command"),entry.get("args")]).casefold()
            argv = entry.get("args", [])
            if not isinstance(argv,list) or not all(isinstance(arg,str) for arg in argv):
                raise ValueError()
            parts = [arg.replace(chr(92),"/").lower() for arg in argv]
            if any(arg.endswith("/dsh-delegate/serve.py") or arg in ("dsh_mcp","dsh-mcp")
                   for arg in parts):
                return True
            if name.casefold() in {"dsh", "dsh-mcp", "dsh_mcp"} or any(
                marker in command for marker in ("dsh_mcp", "dsh-mcp")):
                return True
    except (KeyError, TypeError, ValueError, OSError):
        raise ValueError("Cannot safely determine DSH registration. Check MCP configuration.") from None
    return False


def versions():
    """Read the single-source package and plugin versions recorded in the bundle."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from dsh_mcp import PLUGIN_VERSION, __version__
    return {"dsh_mcp_version": __version__, "plugin_version": PLUGIN_VERSION}


def _populate(dest, manual):
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SOURCE / "plugin.json", dest / "plugin.json")
    shutil.copytree(SOURCE / "skills", dest / "skills")
    mode = "skills-only"
    if not manual:
        for name in ("hooks.json", "context.py", "serve.py"):
            shutil.copy2(SOURCE / name, dest / name)
        shutil.copytree(ROOT / "dsh_mcp", dest / "dsh_mcp", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        server = dict(type="stdio", command="python", args=["${PLUGIN_ROOT}/serve.py"])
        spec = {"$schema": "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json",
                "mcpServers": {"dsh": server}}
        (dest / "mcp.json").write_text(json.dumps(spec, indent=2), encoding="utf8")
        mode = "bundled"
    (dest / VERSION_FILE).write_text(json.dumps(versions(), indent=2) + "\n", encoding="utf8")
    return mode


def _compare_versions(dest, label, old, new, force):
    if force or not old or not new:
        return
    try:
        from dsh_mcp.updates import parse_version
        installed_version, bundle_version = parse_version(old), parse_version(new)
    except Exception:
        if old != new:
            warnings.warn(f"Upgrade target {dest.name} has {label} {old} but bundle has {new}.",
                          RuntimeWarning, stacklevel=3)
        return
    if installed_version > bundle_version:
        warnings.warn(
            f"Downgrade warning: {dest.name} has {label} {old}, newer than bundle {new}. "
            "Use --force to acknowledge this downgrade.",
            RuntimeWarning, stacklevel=3)
    elif installed_version == bundle_version:
        warnings.warn(
            f"{dest.name} already has {label} {old}; upgrading will reinstall the same version. "
            "Use --force to suppress this warning.",
            RuntimeWarning, stacklevel=3)


def _check_upgrade_target(dest, force=False):
    if not dest.is_dir():
        raise ValueError("Destination exists and is not a plugin directory")
    manifest = dest / "plugin.json"
    try:
        expected = json.loads((SOURCE / "plugin.json").read_text(encoding="utf-8")).get("name")
        current = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ValueError("Destination has no readable plugin.json; refusing to upgrade") from None
    if not isinstance(current, dict) or not expected or current.get("name") != expected:
        raise ValueError("Destination is not the DSH plugin directory; refusing to upgrade")
    try:
        new_versions = versions()
    except Exception:
        new_versions = {}
    new_bridge = new_versions.get("dsh_mcp_version")
    new_plugin = new_versions.get("plugin_version")
    old_bridge = None
    old_plugin = current.get("version") if isinstance(current.get("version"), str) else None
    bundle = dest / VERSION_FILE
    if bundle.is_file():
        try:
            recorded = json.loads(bundle.read_text(encoding="utf-8-sig"))
            if isinstance(recorded, dict):
                if isinstance(recorded.get("dsh_mcp_version"), str):
                    old_bridge = recorded["dsh_mcp_version"]
                if isinstance(recorded.get("plugin_version"), str):
                    old_plugin = recorded["plugin_version"]
        except (OSError, ValueError):
            if not force:
                warnings.warn(
                    f"Existing {VERSION_FILE} in {dest.name} is unreadable; version comparison skipped.",
                    RuntimeWarning, stacklevel=2)
    _compare_versions(dest, "bridge", old_bridge, new_bridge, force)
    _compare_versions(dest, "plugin", old_plugin, new_plugin, force)


def _merge_mcp_config(staged_path, dest_path):
    """Preserve every user-configured mcpServers.dsh field during --upgrade."""
    if not (staged_path.is_file() and dest_path.is_file()):
        return
    try:
        new_spec = json.loads(staged_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError("Generated mcp.json is not readable JSON; refusing upgrade") from exc
    try:
        old_text = dest_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise RuntimeError(
            "Cannot read existing mcp.json; fix permissions or back it up before upgrading") from exc
    try:
        old_spec = json.loads(old_text)
    except ValueError as exc:
        raise ValueError(
            "Existing mcp.json is not valid JSON; repair or back it up before upgrading") from exc
    if not isinstance(old_spec, dict):
        raise ValueError("Existing mcp.json is not a JSON object; repair or back it up before upgrading")
    servers = old_spec.get("mcpServers")
    if servers is None:
        return
    if not isinstance(servers, dict):
        raise ValueError("Existing mcp.json has invalid mcpServers; repair or back it up before upgrading")
    old_entry = servers.get("dsh")
    if not isinstance(old_entry, dict):
        return
    new_servers = new_spec.get("mcpServers") if isinstance(new_spec, dict) else None
    new_entry = new_servers.get("dsh") if isinstance(new_servers, dict) else None
    if not isinstance(new_entry, dict):
        return
    merged = dict(new_entry)
    for key, value in old_entry.items():
        if key == "env" and isinstance(value, dict):
            merged_env = dict(merged.get("env") or {}) if isinstance(merged.get("env"), dict) else {}
            merged_env.update(value)
            merged["env"] = merged_env
        else:
            merged[key] = value
    new_entry.clear()
    new_entry.update(merged)
    staged_path.write_text(json.dumps(new_spec, indent=2), encoding="utf8")


def _replace_tree(staged, dest):
    """Replace plugin-owned files in place and leave user-created files untouched."""
    for entry in staged.iterdir():
        target = dest / entry.name
        if entry.is_dir():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            shutil.copytree(entry, target)
        else:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            shutil.copy2(entry, target)
    for name in PLUGIN_FILES + PLUGIN_DIRS:
        if (staged / name).exists():
            continue
        stale = dest / name
        if stale.is_dir() and not stale.is_symlink():
            shutil.rmtree(stale)
        elif stale.exists() or stale.is_symlink():
            stale.unlink()


def _restore_tree(backup, dest):
    for entry in list(dest.iterdir()):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for entry in backup.iterdir():
        target = dest / entry.name
        if entry.is_dir() and not entry.is_symlink():
            shutil.copytree(entry, target)
        else:
            shutil.copy2(entry, target)


def _apply_upgrade(staged, dest):
    """Back up, replace and roll back on failure; leave user files untouched."""
    _merge_mcp_config(staged / "mcp.json", dest / "mcp.json")
    backup_root = Path(tempfile.mkdtemp(prefix=f".{dest.name}.backup-", dir=dest.parent))
    backup = backup_root / dest.name
    try:
        shutil.copytree(dest, backup, symlinks=True)
    except Exception as exc:
        shutil.rmtree(backup_root, ignore_errors=True)
        raise RuntimeError("Could not back up the existing plugin; upgrade aborted") from exc
    try:
        _replace_tree(staged, dest)
    except Exception as exc:
        try:
            _restore_tree(backup, dest)
        except Exception as restore_exc:
            raise RuntimeError(
                f"Upgrade failed and rollback was incomplete; backup kept at {backup}: {restore_exc}") from exc
        raise RuntimeError(
            f"Upgrade failed and was rolled back; backup kept at {backup}: {exc}") from exc
    shutil.rmtree(backup_root, ignore_errors=True)


def build(dest, config, upgrade=False, force=False):
    manual = manual_server(config)
    if dest.exists():
        if not upgrade:
            raise FileExistsError("Use an empty new destination to avoid stale registrations")
        _check_upgrade_target(dest, force=force)
        with tempfile.TemporaryDirectory(prefix=f".{dest.name}.upgrade-", dir=dest.parent) as tmp:
            staged = Path(tmp) / dest.name
            mode = _populate(staged, manual)
            _apply_upgrade(staged, dest)
        return mode
    return _populate(dest, manual)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--config", type=Path, default=Path.home()/".gemini/config/mcp_config.json")
    parser.add_argument("--upgrade", action="store_true", help="Update an existing DSH plugin directory in place")
    parser.add_argument("--force", action="store_true", help="Suppress same-version or downgrade warnings")
    args = parser.parse_args()
    print(build(args.destination, args.config, upgrade=args.upgrade, force=args.force))
