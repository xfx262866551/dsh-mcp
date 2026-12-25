"""Stateless routing hints. Never use a caller-supplied scope for authorization."""
import hashlib
import json
import ntpath
import re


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
