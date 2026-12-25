"""Prepare one local Antigravity plugin. This command never installs or edits client config."""
import argparse
import json
import shutil
import sys
import tempfile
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


def _check_upgrade_target(dest):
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


def _merge_mcp_config(staged_path, dest_path):
    """Preserve user-configured env and command entries in mcp.json during --upgrade."""
    if not (staged_path.is_file() and dest_path.is_file()):
        return
    try:
        new_spec = json.loads(staged_path.read_text(encoding="utf-8-sig"))
        old_spec = json.loads(dest_path.read_text(encoding="utf-8-sig"))
        new_entry = new_spec["mcpServers"]["dsh"]
        old_entry = old_spec["mcpServers"]["dsh"]
        if not (isinstance(new_entry, dict) and isinstance(old_entry, dict)):
            return
    except (OSError, ValueError, KeyError, TypeError):
        return
    if isinstance(old_entry.get("env"), dict) and old_entry["env"]:
        merged_env = dict(new_entry.get("env") or {})
        merged_env.update(old_entry["env"])
        new_entry["env"] = merged_env
    if isinstance(old_entry.get("command"), str) and old_entry["command"].strip():
        new_entry["command"] = old_entry["command"]
    staged_path.write_text(json.dumps(new_spec, indent=2), encoding="utf8")


def _apply_upgrade(staged, dest):
    """Replace plugin-owned files in place and leave user-created files untouched."""
    _merge_mcp_config(staged / "mcp.json", dest / "mcp.json")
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


def build(dest, config, upgrade=False):
    manual = manual_server(config)
    if dest.exists():
        if not upgrade:
            raise FileExistsError("Use an empty new destination to avoid stale registrations")
        _check_upgrade_target(dest)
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
    args = parser.parse_args()
    print(build(args.destination, args.config, upgrade=args.upgrade))
