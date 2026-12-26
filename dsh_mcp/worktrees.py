"""Opt-in detached checkouts. No Git write to the primary files over MCP."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .discovery import valid, local
from . import scheduler

MAX_PATCH = 8 * 1024 * 1024


class TreeError(ValueError):
    pass


def git(folder,*args,index=None,patch=None,check=True):
    paths = (Path(raw.strip('"'))/"git.exe" for raw in os.environ.get("PATH","").split(os.pathsep))
    exe = next((p for p in paths if valid(p) and not p.resolve().is_relative_to(folder)), None)
    if not exe:
        raise TreeError("Install trusted Git for Windows on PATH.")
    env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0",GIT_OPTIONAL_LOCKS="0",GIT_NO_LAZY_FETCH="1")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        proc = subprocess.run([exe,"--no-pager","-c","core.hooksPath=NUL","-c","core.fsmonitor=false",
                               "-c","submodule.recurse=false",*args],cwd=folder,env=env,
                              capture_output=True,input=patch if patch is not None else b"",timeout=45)
    except (subprocess.TimeoutExpired,OSError):
        raise TreeError("Git did not finish. Inspect the retained worktree.") from None
    if not check:
        return proc.returncode
    if proc.returncode:
        raise TreeError("Git "+args[0]+" failed. Check repository, permissions and committed HEAD.")
    return proc.stdout


def root_of(folder):
    top = Path(git(folder,"rev-parse","--show-toplevel").decode("utf8").strip())
    if top.resolve()!=folder or not valid(folder,True):
        raise TreeError("Use an authorized local repository root.")
    return Path(git(folder,"rev-parse","--path-format=absolute","--git-common-dir").decode("utf8").strip()).resolve()


def head(folder):
    value = git(folder,"rev-parse","--verify","HEAD^{commit}").strip().decode("ascii")
    if not re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}",value):
        raise TreeError("A committed HEAD is required.")
    return value


def destination(policy, tree):
    pool = policy.worktree_root
    if (not pool or not valid(pool,True) or not re.fullmatch("dsh_[a-f0-9]{16}",tree["id"])
            or pool/tree["id"] != Path(tree["path"]) or not local(pool/tree["id"])):
        raise TreeError("Worktree directory changed or unauthorized.")
    return pool/tree["id"]


def reserve(db, policy, row, enabled):
    repo = Path(row["cwd"])
    key = (os.path.normcase(str(repo)),row["task_id"])
    db.execute("CREATE TABLE IF NOT EXISTS workspaces(repo TEXT,task TEXT,data TEXT,PRIMARY KEY(repo,task))")
    saved = db.execute("SELECT data FROM workspaces WHERE repo=? AND task=?",key).fetchone()
    if saved and not enabled:
        raise TreeError("This task is bound to a worktree. Continue with worktree=true.")
    if not enabled:
        return
    if not policy.worktree_root or not valid(policy.worktree_root,True):
        raise TreeError("Set a dedicated worktree_root in local policy.")
    if not saved:
        if row.get("intent") in ("continue","resume"):
            raise TreeError("No matching worktree. Select the original task or start a new one.")
        if not valid(repo/".git",True):
            raise TreeError("Specify the main checkout of a trusted Git repository.")
        tree = dict(id=row["job_id"],path=str(policy.worktree_root/row["job_id"]),base=None)
    else:
        tree = json.loads(saved[0])
    destination(policy,tree)
    if tree.get("applied"):
        raise TreeError("Already applied. Start a new task from the updated repository.")
    for raw, in db.execute("SELECT data FROM jobs WHERE state IN ('queued','running','cancelling','draining')"):
        other = json.loads(raw)
        if Path(other["cwd"])==repo and other["task_id"]==row["task_id"]:
            raise TreeError("Task is already active.")
    row["worktree"] = tree


def validate(policy, row):
    repo = Path(row["cwd"])
    tree = row["worktree"]
    path = destination(policy,tree)
    if (not policy.contains(repo, row.get("scope_id", "")) or not valid(repo/".git",True) or root_of(repo)!=repo/".git"
            or not valid(path/".git") or root_of(path)!=repo/".git"
            or git(path,"symbolic-ref","-q","HEAD",check=False)!=1):
        raise TreeError("Worktree identity changed. Inspect it locally.")
    admin = Path(git(path,"rev-parse","--absolute-git-dir").decode().strip()).resolve()
    if (not admin.is_relative_to(repo/".git"/"worktrees") or not valid(admin/"gitdir")
            or Path((admin/"gitdir").read_text(encoding="utf8").strip()).resolve()!=path/".git"):
        raise TreeError("Worktree registration mismatch.")
    return path


def prepare(store,policy,row):
    tree = row["worktree"]
    repo = Path(row["cwd"])
    if not tree["base"]:
        path = destination(policy,tree)
        if (not policy.contains(repo, row.get("scope_id", "")) or not valid(repo/".git",True) or root_of(repo)!=repo/".git"
                or path.exists()):
            raise TreeError("Invalid repository root or occupied worktree path.")
        tree["base"] = head(repo)
        git(repo,"worktree","add","--detach","--quiet",str(path),tree["base"])
        validate(policy,row)
        with scheduler.journal(store) as db:
            db.execute("INSERT INTO workspaces VALUES(?,?,?)",
                       (os.path.normcase(str(repo)),row["task_id"],json.dumps(tree)))
            saved = scheduler._read(db,row["job_id"])
            saved["worktree"] = tree
            scheduler._save(db,saved)
    return validate(policy,row)


def preview(policy,row):
    """Review final files versus start commit, independent of the task's real index."""
    tree = row["worktree"]
    path = validate(policy,row)
    repo = Path(row["cwd"])
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp)/"index"
        git(path,"read-tree","HEAD",index=index)
        git(path,"add","-N","-A","--",".",index=index)
        opts = ("--no-ext-diff","--no-textconv","--no-renames",tree["base"],"--")
        names = git(path,"diff","--name-only","-z",*opts,index=index)
        for raw in names.split(b"\0"):
            if raw:
                name = Path(raw.decode("utf8"))
                if (name.is_absolute() or not local(repo/name) or not local(path/name)
                        or not (repo/name).is_relative_to(repo)):
                    raise TreeError("Unsafe path. Review manually.")
        delta = git(path,"diff","--binary",*opts,index=index)
    if len(delta)>MAX_PATCH:
        raise TreeError("Diff exceeds 8 MiB. Inspect the worktree manually.")
    blocked = bool(delta and git(repo,"apply","--check","--whitespace=nowarn","-",patch=delta,check=False))
    dirty = bool(git(repo,"status","--porcelain=v1","--untracked-files=no"))
    target = head(repo)
    digest = hashlib.sha256(json.dumps([row["job_id"],tree["base"],target,str(repo)]).encode()+delta).hexdigest()
    return dict(files=names.count(b"\0"),bytes=len(delta),conflict=blocked,
                tracked_changes=dirty,can_apply=bool(delta and not dirty and not blocked)),delta,digest


def review(store,policy,jid,approval=None):
    """Local CLI only. Hold the dispatch lock from recheck through apply."""
    with scheduler.journal(store) as db:
        row = scheduler._read(db,jid)
        if (not row or not row.get("worktree") or not policy.accepts_row(row)
                or policy.maximum=="read-only" or row["status"] in scheduler._ACTIVE):
            raise TreeError("Select an idle authorized worktree job.")
        tree = row["worktree"]
        repo = Path(row["cwd"])
        key = (os.path.normcase(str(repo)),row["task_id"])
        saved = db.execute("SELECT data FROM workspaces WHERE repo=? AND task=?",key).fetchone()
        if tree.get("applied") or not saved or json.loads(saved[0])!=tree:
            raise TreeError("Binding changed or already applied.")
        for raw, in db.execute("SELECT data FROM jobs WHERE id!=?",(jid,)):
            other = json.loads(raw)
            if other.get("worktree",{}).get("id")==tree["id"] and other["started_at"]>=row["started_at"]:
                raise TreeError("Review the latest job in this worktree.")
            if other["status"] in scheduler._ACTIVE and scheduler._overlap(row,other):
                raise TreeError("Another task is active. Retry after it finishes.")
        info,delta,digest = preview(policy,row)
        info["can_apply"] &= row["status"]=="completed"
        if approval is None:
            return dict(info,target=str(repo),base=tree["base"],source=tree["path"]),delta,digest
        if not info["can_apply"] or digest!=approval:
            raise TreeError("Blocked or changed since review. Review the latest diff again.")
        git(repo,"apply","--whitespace=nowarn","-",patch=delta)
        tree["applied"] = True
        row["review"] = dict(info,can_apply=False,applied=True)
        db.execute("UPDATE workspaces SET data=? WHERE repo=? AND task=?",(json.dumps(tree),*key))
        scheduler._save(db,row)
        return info,delta,digest

