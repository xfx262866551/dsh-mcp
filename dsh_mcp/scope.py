"""Stateless routing hints. Never use a caller-supplied scope for authorization."""
import hashlib
import json
import ntpath
import re
import os
import time
from pathlib import Path


def folder_tag(cwd):
    path = ntpath.normcase(ntpath.normpath(cwd))
    return hashlib.sha256(path.encode()).hexdigest()[:16]


def scope_id(root, cwd):
    folder = folder_tag(cwd)
    key = json.dumps([root, folder]).encode()
    return hashlib.sha256(key).hexdigest()[:24] + "." + folder


def valid(scope, cwd=None):
    return bool(re.fullmatch(r"[0-9a-f]{24}\.[0-9a-f]{16}", scope)
                and (cwd is None or (ntpath.isabs(cwd) and scope.endswith("." + folder_tag(cwd)))))


def prefix(scope):
    return "ag1:" + scope + ":"


def key(scope, task):
    if not re.fullmatch(r"[\w.-]{1,100}", task) or task in (".", ".."):
        raise ValueError("Select an explicit task_id (1–100 letters, digits, dot, dash or underscore)")
    return prefix(scope) + task


def display(row, scope):
    if scope and row.get("task_id"):
        row["task_id"] = row["task_id"].removeprefix(prefix(scope))
    return row

# The desktop launches the bridge inside the plugin bundle. Only a host hook
# observes the active project's cwd. Keep no prompt, project path or chat ID.
BINDING_TTL = 12 * 3600


def desktop_bundle():
    root = os.environ.get("PLUGIN_ROOT")
    return bool(root and Path(root).resolve() == Path(__file__).resolve().parents[1])


def _binding(tag, cwd):
    from . import discovery
    data = os.environ.get("PLUGIN_DATA")
    if not data or not desktop_bundle() or not valid(tag):
        return None
    root = Path(cwd)
    if not discovery.valid(root, directory=True):
        return None
    root = root.resolve()
    if (root.parent == root or root == Path.home().resolve()
            or root.is_relative_to(Path(os.environ.get("SystemRoot","C:/Windows")).resolve())
            or Path(__file__).resolve().is_relative_to(root)):
        return None
    name = hashlib.sha256(json.dumps([tag, ntpath.normcase(str(root))]).encode()).hexdigest()
    marker = Path(data)/"project-bindings"/(name+".bound")
    return marker if discovery.local(marker) else None


def confirm_project(tag, cwd):
    """Called only by the trusted host hook, never by MCP tool handlers."""
    try:
        marker = _binding(tag, cwd)
        if marker is None:
            return
        marker.parent.mkdir(parents=True, exist_ok=True)
        if marker.exists() and (not marker.is_file() or marker.stat().st_nlink != 1):
            return
        marker.touch()
        for old in marker.parent.glob("*.bound"):
            if (re.fullmatch(r"[a-f0-9]{64}",old.stem) and old.is_file()
                    and time.time()-old.stat().st_mtime > BINDING_TTL):
                old.unlink(missing_ok=True)
    except (OSError, RuntimeError, ValueError):
        return


def confirmed_project(tag, cwd):
    try:
        marker = _binding(tag, cwd)
        if marker and marker.is_file():
            info = marker.stat()
            return info.st_nlink == 1 and info.st_size == 0 and 0 <= time.time()-info.st_mtime <= BINDING_TTL
    except (OSError, RuntimeError, ValueError):
        pass
    return False
