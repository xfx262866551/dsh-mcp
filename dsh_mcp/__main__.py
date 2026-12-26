import argparse
import json
from importlib.metadata import version, PackageNotFoundError
import os
from pathlib import Path
import sys

from . import discovery as d
from .policy import Policy, Denied


def _bundle_version_warning():
    """Report a packaged bundle whose dsh_mcp version differs from this module."""
    from . import __version__
    module = Path(__file__).resolve().parent
    candidates = [module.parent / "bundle_version.json", module / "bundle_version.json"]
    if os.environ.get("DSH_MCP_PLUGIN_MODE") == "1":
        candidates.reverse()
    for path in dict.fromkeys(candidates):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return "plugin_version_mismatch"
        recorded = data.get("dsh_mcp_version") if isinstance(data, dict) else None
        if recorded != __version__:
            return "plugin_version_mismatch"
        return None
    return None


def doctor(args):
    user = Path.home()
    if args.reset:
        d.save_selection(user, {})
    if args.save:
        selected = {k: os.environ[k] for k in d.KEYS if k in os.environ}
        if not selected:
            raise ValueError
        if "DSH_MCP_ROOT" in selected and "DSH_MCP_CLI_JS" in selected:
            raise ValueError
    runtime = d.Environment()
    snap = runtime.initial
    report = snap.report(args.paths)
    errors = list(snap.errors)
    missing = []
    for name in ("mcp", "mcp-types", "pywin32", "PyYAML", "psutil"):
        try:
            version(name)
        except PackageNotFoundError:
            missing.append(name)
    report["missing_packages"] = missing
    if missing:
        errors.append("dependencies")
    if "policy" not in errors and "DSH_HOME" not in errors:
        try:
            Policy.load(snap.home)
            report["policy"] = "configured" if (
                "DSH_MCP_POLICY" in os.environ or (snap.home / "mcp-bridge-policy.json").exists()
            ) else "default"
        except Denied:
            errors.append("policy")
            report["policy"] = "invalid"
    attempted = args.probe and not errors
    if attempted:
        if runtime.refresh(verify=True) != snap:
            errors.append("probe")
        else:
            report["node_version"], error = runtime.result
            if error:
                errors.append(error)
    if args.save and not errors:
        if snap.warnings:
            errors.extend(snap.warnings)
        else:
            saved = d.read_selection(user)
            if "DSH_MCP_ROOT" in selected:
                saved.pop("DSH_MCP_CLI_JS", None)
            if "DSH_MCP_CLI_JS" in selected:
                saved.pop("DSH_MCP_ROOT", None)
            d.save_selection(user, saved | selected)
    try:
        from . import version_info
        info = version_info.collect_version_info(home=snap.home, cli=snap.cli)
        report["bridge_version"] = info.get("bridge_version")
        report["plugin_version"] = info.get("plugin_version")
    except Exception:
        from . import __version__, PLUGIN_VERSION
        report["bridge_version"] = __version__
        report["plugin_version"] = PLUGIN_VERSION
    warnings = list(snap.warnings)
    bundle_warning = _bundle_version_warning()
    if bundle_warning and bundle_warning not in warnings:
        warnings.append(bundle_warning)
    report.update(ready=not errors, errors=errors, warnings=warnings,
                  actions=[d.FIX.get(k, "Check " + k) for k in errors + warnings],
                  probe="passed" if report["node_version"] else "failed" if attempted else "not_run")
    if args.json:
        print(json.dumps(report))
    else:
        for k,v in report.items():
            print(k, json.dumps(v, ensure_ascii=False))
    return 2 if errors else 0


def worktree_cli(args):
    from . import worktrees
    from .server import POLICY, _STORE
    parser = argparse.ArgumentParser(prog="dsh-mcp worktree")
    parser.add_argument("action",choices=["review","apply"])
    parser.add_argument("job_id")
    parser.add_argument("--approve")
    opts = parser.parse_args(args)
    if (opts.action=="apply") != (opts.approve is not None):
        parser.error("Only apply requires --approve with the local review digest.")
    try:
        info,delta,digest = worktrees.review(_STORE,POLICY,opts.job_id,opts.approve)
    except (ValueError,OSError) as exc:
        parser.error(str(exc) if isinstance(exc,worktrees.TreeError) else "Could not verify the checkout")
    if opts.action=="review":
        print(json.dumps(info),flush=True)
        # Avoid treating control bytes in changed files as terminal commands.
        import re
        safe = re.sub(rb"[\x00-\x08\x0b-\x1f\x7f]",lambda m: b"\\x"+m[0].hex().encode(),delta)
        sys.stdout.buffer.write(safe)
        sys.stdout.buffer.flush()
        if info["can_apply"]:
            print("Review digest",digest)
    else:
        print("Applied to working files only. Worktree retained.")


def main():
    if sys.platform == "win32" and sys.argv[1:2] == ["dashboard"]:
        from .dashboard import main as dashboard
        return dashboard(sys.argv[2:])
    if sys.platform=="win32" and sys.argv[1:2]==["worktree"]:
        return worktree_cli(sys.argv[2:])
    parser = argparse.ArgumentParser(prog="dsh-mcp",epilog="See dsh-mcp dashboard --help for local monitoring and dsh-mcp worktree --help for local review and apply.")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "doctor"])
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--paths", action="store_true", help="show private paths locally")
    parser.add_argument("--probe", action="store_true", help="run selected Node and DSH help in temporary home")
    parser.add_argument("--version", action="store_true", help="show bridge and plugin versions")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", action="store_true", help="remember explicit environment choices")
    group.add_argument("--reset", action="store_true", help="clear this user's saved choices")
    args = parser.parse_args()
    if args.version:
        from . import PLUGIN_VERSION, __version__
        print(f"dsh-mcp {__version__} (plugin {PLUGIN_VERSION})")
        return
    if sys.platform != "win32":
        parser.error("This build requires Windows.")
    if args.command == "serve":
        if any((args.json,args.paths,args.probe,args.save,args.reset)):
            parser.error("Use doctor for diagnostic options.")
        from .server import mcp
        mcp.run(transport="stdio")
        return
    try:
        code = doctor(args)
    except (ValueError, OSError, RuntimeError):
        print(json.dumps(dict(ready=False, errors=["configuration"], actions=["Check local paths and selection"])))
        code = 2
    raise SystemExit(code)


if __name__ == "__main__":
    main()
