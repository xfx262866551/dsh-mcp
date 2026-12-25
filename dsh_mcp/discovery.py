"""Bounded Windows discovery. Candidate paths are data, never commands."""
from dataclasses import dataclass
import ctypes
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import threading

SUFFIX = Path("resources/app/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js")
KEYS = ("DSH_MCP_CLI_JS", "DSH_MCP_NODE", "DSH_MCP_WINDOWS_EXE", "DSH_MCP_ROOT", "DSH_HOME")
FIX = {
    "dependencies": "Install this package and its dependencies in the Python environment running the bridge",
    "multiple_cli": "Choose one DSH_MCP_CLI_JS",
    "multiple_node": "Choose one DSH_MCP_NODE",
    "missing_cli": "Install DSH or set DSH_MCP_ROOT",
    "missing_node": "Install Node or set DSH_MCP_NODE",
    "confirm_cli": "Check the candidate locally and set DSH_MCP_CLI_JS",
    "confirm_node": "Check the candidate locally and set DSH_MCP_NODE",
    "selection": "Repair or reset the saved selection",
    "policy": "Repair the local policy and restart",
    "limited": "Search limit reached. Specify CLI and Node explicitly",
    "probe": "Check Node and DSH headless compatibility",
    "timeout": "Check the selected runtime and retry the probe",
    "plugin_version_mismatch": "Rebuild or upgrade the plugin bundle so dsh_mcp matches bundle_version.json",
}


def local(path):
    """Reject network drives and reparse points before looking below them."""
    p = Path(path)
    if not p.is_absolute() or len(p.drive) != 2 or ".." in p.parts or ":" in str(p)[2:]:
        return False
    if ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3):
        return False
    for part in (*reversed(p.parents), p):
        try:
            if part.lstat().st_file_attributes & 0x400:
                return False
        except FileNotFoundError:
            break
    return True


def valid(p, directory=False):
    try:
        return local(p) and (p.is_dir() if directory else p.is_file())
    except (OSError, ValueError, RuntimeError):
        return False


def program_files():
    # Do not grant automatic trust based on a caller-supplied ProgramFiles value.
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return Path(winreg.QueryValueEx(key, "ProgramFilesDir")[0])
    except (OSError, TypeError):
        return None


def registry_roots():
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as root:
                    for i in range(min(512, winreg.QueryInfoKey(root)[0])):
                        try:
                            with winreg.OpenKey(root, winreg.EnumKey(root, i)) as item:
                                if winreg.QueryValueEx(item, "DisplayName")[0].startswith("DeepSeek Harness"):
                                    yield Path(winreg.QueryValueEx(item, "InstallLocation")[0])
                        except (OSError, TypeError, AttributeError):
                            continue
            except OSError:
                continue


def selection_file(user):
    return user / ".dsh-mcp" / "selection.json"


def read_selection(user):
    p = selection_file(user)
    if not local(p):
        raise ValueError
    if not p.exists():
        return {}
    if p.stat().st_size > 16384:
        raise ValueError
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or set(data) - set(KEYS) or not all(isinstance(v,str) for v in data.values()):
        raise ValueError
    return data


def save_selection(user, data):
    target = selection_file(user)
    if not local(target):
        raise ValueError
    target.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf8") as f:
        json.dump(data, f)
    try:
        os.replace(f.name, target)
    finally:
        Path(f.name).unlink(missing_ok=True)


def stamp(p):
    if p is None:
        return None
    try:
        if not local(p):
            return None
        st = p.stat()
        return (st.st_ino, st.st_size, st.st_mtime_ns)
    except (OSError, ValueError):
        return None


def package_version(cli):
    if cli and cli.name == "bin.js":
        p = cli.parent.parent / "package.json"
        try:
            if valid(p) and p.stat().st_size <= 262144:
                data = json.loads(p.read_text(encoding="utf8"))
                v = data.get("version")
                if data.get("name") == "@deepseek-ai/dsh" and re.fullmatch(r"\d+\.\d+\.\d+[-.a-zA-Z0-9]*", v):
                    return v
        except (ValueError, OSError, TypeError, AttributeError, RecursionError):
            pass
    return None


@dataclass(frozen=True)
class Snapshot:
    user: Path
    home: Path
    cli: Path | None
    node: Path | None
    desktop: Path | None
    candidates: tuple
    errors: tuple
    warnings: tuple
    revision: tuple
    version: str | None
    home_source: str

    @property
    def ready(self):
        return not self.errors

    def namespace(self):
        identity = [os.path.normcase(str(p)) for p in (self.user, self.home, self.cli, self.node)]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]

    def report(self, paths=False):
        def describe(kind, p):
            return [{"source": source, "selected": value == p,
                     **({"path": str(value)} if paths else {})}
                    for k, value, source in self.candidates if k == kind]
        return dict(ready=self.ready, system=platform.system(), architecture=platform.machine(),
                    profile="headless", home_source=self.home_source,
                    desktop_profile=valid(self.home/"profiles/desktop/cordis.patch.yml"),
                    cli_version=self.version, node_version=None,
                    cli=describe("cli", self.cli), node=describe("node", self.node),
                    windows_mcp=bool(self.desktop), errors=self.errors, warnings=self.warnings,
                    **({"home": str(self.home)} if paths else {}))


def discover(env=None, *, registry=None, drives=None):
    env = dict(os.environ if env is None else env)
    user = Path(env.get("USERPROFILE") or Path.home())
    errors, warnings, candidates = [], [], {}
    try:
        saved = read_selection(user)
    except (ValueError, OSError, RecursionError):
        saved = {}
        errors.append("selection")
    config = saved | {k: env[k] for k in KEYS if k in env}
    home = Path(config.get("DSH_HOME", user/".dsh"))
    try:
        if not local(home) or (home.exists() and not home.is_dir()):
            raise ValueError
    except (ValueError, OSError):
        errors.append("DSH_HOME")
        home = user/".dsh"
    source = "environment" if "DSH_HOME" in env else "saved" if "DSH_HOME" in saved else "default"

    def offer(kind, p, origin):
        if valid(p):
            try:
                canonical = p.resolve(strict=True)
            except (ValueError, OSError, RuntimeError):
                return
            candidates.setdefault((kind, canonical), origin)

    pf = Path(env.get("ProgramFiles", ""))
    app = Path(env.get("LOCALAPPDATA", user/"AppData/Local"))
    origin = "system" if pf == program_files() else "common"
    trusted_cli = pf/"DeepSeek Harness"/SUFFIX
    trusted_node = pf/"nodejs/node.exe"
    cli_key, node_key, desktop_key, root_key, _ = KEYS
    if root_key in env and cli_key not in env:
        config.pop(cli_key, None)
    if cli_key not in config and root_key in config:
        config[cli_key] = str(Path(config[root_key])/SUFFIX)
    need_cli = cli_key not in config
    need_node = node_key not in config
    if need_cli:
        offer("cli", trusted_cli, origin)
        for base in (app, app/"Programs", pf/"Programs"):
            offer("cli", base/"DeepSeek Harness"/SUFFIX, "common")
        for base in (registry_roots() if registry is None else registry):
            offer("cli", base/SUFFIX, "registry")
        for base in ([Path(f"{d}:/") for d in "CDE"] if drives is None else drives):
            offer("cli", base/"DeepSeek Harness"/SUFFIX, "common")
        offer("cli", user/".local/bin/dsh-cli.cjs", "legacy")
    if need_node:
        offer("node", trusted_node, origin)
    if need_node or need_cli:
        parts = env.get("PATH", "").split(os.pathsep)
        if len(parts) > 128:
            errors.append("limited")
        for raw in parts[:128]:
            base = Path(raw.strip('"'))
            if need_node:
                offer("node", base/"node.exe", "PATH")
            if need_cli:
                for suffix in (SUFFIX, "dsh-cli.cjs", "node_modules/@deepseek-ai/dsh/lib/bin.js"):
                    offer("cli", base/suffix, "PATH")

    def choose(kind, key):
        if key in config:
            p = Path(config[key])
            if valid(p):
                offer(kind, p, "environment" if key in env or (kind=="cli" and root_key in env) else "saved")
                return p.resolve(strict=True)
            errors.append(root_key if kind=="cli" and cli_key not in env and root_key in config else key)
            return None
        items = [p for k,p in candidates if k == kind]
        if len(items) != 1:
            errors.append(("multiple_" if items else "missing_") + kind)
        elif (candidates[kind, items[0]] == "system" and not items[0].is_relative_to(Path.cwd())
              and (kind == "node" or package_version(items[0]))):
            return items[0]
        else:
            errors.append("confirm_" + kind)
        return None

    cli = choose("cli", cli_key)
    if cli and need_node:
        for base in list(cli.parents)[:len(SUFFIX.parts) if cli.name == "bin.js" else 1]:
            offer("node", base/"node.exe", "bundled")
            if (base/SUFFIX) == cli:
                break
    node = choose("node", node_key)
    desktop = None
    if desktop_key in config:
        p = Path(config[desktop_key])
        if valid(p):
            desktop = p
        else:
            warnings.append(desktop_key)
    else:
        tools = home/"dsh-windows-mcp/toolchain"
        if valid(tools, True):
            try:
                entries = list(islice(tools.iterdir(), 33))
                found = [x/"windows-mcp/Scripts/windows-mcp.exe" for x in entries]
                found = [x for x in found if valid(x)]
                if len(entries)<=32 and len(found)==1:
                    desktop = found[0]
                elif found:
                    warnings.append(desktop_key)
            except OSError:
                warnings.append(desktop_key)
    for child in ("profiles/desktop/cordis.patch.yml", "profiles/headless", "mcp-bridge-dev"):
        if not local(home/child):
            errors.append("DSH_HOME")
            break
    from .policy import policy_file
    policy, safe_policy = policy_file(env, home)
    if not safe_policy:
        errors.append("policy")
        policy = None
    rev = (policy, *(stamp(p) for p in (cli, node, desktop, policy, selection_file(user),
                                       home/"profiles/desktop/cordis.patch.yml")))
    return Snapshot(user, home, cli, node, desktop, tuple((*k,v) for k,v in candidates.items()),
                    tuple(errors), tuple(warnings), rev, package_version(cli), source)


def run_probe(cmd, folder, env, timeout):
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            try:
                subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/taskkill.exe"),
                                "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=5)
            finally:
                proc.kill()
                proc.wait()
            raise
        if proc.returncode:
            raise ValueError
        output.seek(0)
        return output.read(262144)


def probe(snap, timeout=30):
    try:
        return _isolated_probe(snap, timeout)
    except OSError:
        return None, "probe"


def _isolated_probe(snap, timeout):
    if not snap.ready:
        return None, "probe"
    with tempfile.TemporaryDirectory() as folder:
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
        env.update(USERPROFILE=folder, HOME=folder, APPDATA=folder, LOCALAPPDATA=folder,
                   TEMP=folder, TMP=folder, DSH_HOME=str(Path(folder)/"home"),
                   PATH=os.pathsep.join([str(snap.node.parent), str(Path(env["SystemRoot"])/"System32")]))
        try:
            v = run_probe([snap.node, "--version"], folder, env, timeout).strip()
            if not re.fullmatch(rb"v\d+\.\d+\.\d+", v):
                raise ValueError
            help_text = run_probe([snap.node, snap.cli, "headless", "--help"], folder, env, timeout)
            if b"--session-id" not in help_text:
                raise ValueError
            return v.decode("ascii"), None
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except (ValueError, OSError):
            return None, "probe"


class Environment:
    """Refresh static evidence before dispatch. Never redirect an existing server."""
    def __init__(self):
        self.lock = threading.Lock()
        self.cached = None
        self.result = None
        self.initial = self.refresh()

    def refresh(self, *, verify=False, force=False):
        with self.lock:
            current = discover()
            if force or self.cached != current:
                self.cached = current
                self.result = None
            if verify and current.ready and self.result is None:
                self.result = probe(current)
            return self.cached

    def check(self, desktop=False, *, handshake=False):
        snap = self.refresh()
        if not snap.ready or snap != self.initial:
            raise ValueError("Environment missing or changed. Run dsh-mcp doctor and restart.")
        if desktop and not snap.desktop:
            raise ValueError("Check DSH_MCP_WINDOWS_EXE")
        if handshake and snap.cli.suffix.lower() in {".js", ".cjs", ".mjs"}:
            with self.lock:
                if self.cached != snap:
                    raise ValueError("Environment changed. Restart the bridge.")
                if self.result is None:
                    self.result = probe(snap)
                if self.result[1]:
                    raise ValueError("Compatibility probe failed. Run dsh-mcp doctor --probe and restart.")
            if self.refresh() != snap:
                raise ValueError("Environment changed. Restart the bridge.")
