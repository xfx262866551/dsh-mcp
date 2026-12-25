"""Prepare one local Antigravity plugin. This command never installs or edits client config."""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins" / "antigravity"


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


def build(dest, config):
    manual = manual_server(config)
    if dest.exists():
        raise FileExistsError("Use an empty new destination to avoid stale registrations")
    dest.mkdir(parents=True)
    shutil.copy2(SOURCE / "plugin.json", dest / "plugin.json")
    shutil.copytree(SOURCE / "skills", dest / "skills")
    if manual:
        return "skills-only"
    for name in ("hooks.json", "context.py", "serve.py"):
        shutil.copy2(SOURCE / name, dest / name)
    shutil.copytree(ROOT / "dsh_mcp", dest / "dsh_mcp", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    server = dict(type="stdio", command="python", args=["${PLUGIN_ROOT}/serve.py"])
    spec = {"$schema": "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json",
            "mcpServers": {"dsh": server}}
    (dest / "mcp.json").write_text(json.dumps(spec, indent=2), encoding="utf8")
    return "bundled"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--config", type=Path, default=Path.home()/".gemini/config/mcp_config.json")
    args = parser.parse_args()
    print(build(args.destination, args.config))

