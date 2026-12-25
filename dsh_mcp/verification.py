"""Bounded file and test-suite verification."""
from collections import deque
import json
from pathlib import Path
import subprocess
import threading
import time

from . import policy as guard
from .execution import _kill_process_tree

def _verify(folder, paths):
    checks=[]
    base=Path(folder)
    for name in paths:
        try:
            file=(base/name).resolve()
            if not file.is_relative_to(base) or not file.is_file() or file.stat().st_size==0:
                raise ValueError("missing")
            mode="nonempty"
            if file.suffix.lower() in (".py",".json"):
                if file.stat().st_size>8*1024*1024:
                    raise ValueError("oversize")
                if file.suffix.lower()==".py":
                    compile(file.read_bytes(),str(file),"exec")
                    mode="python_syntax"
                else:
                    json.loads(file.read_text(encoding="utf-8-sig"))
                    mode="json_parse"
            checks.append(dict(file=name,ok=True,check=mode))
        except Exception as exc:
            checks.append(dict(file=name,ok=False,error=type(exc).__name__))
    return checks




import sys

_TESTS = {
    "unittest": [sys.executable, "-m", "unittest", "discover"],
    "pytest": [sys.executable, "-m", "pytest", "-q"],
    "git_diff": ["git", "diff", "--check"],
}


def _acceptance(cwd, suite, bind, cancelled):
    check = dict(check=suite,ok=False)
    try:
        proc = subprocess.Popen(_TESTS[suite],cwd=cwd,stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        log=deque(maxlen=32)

        def drain():
            for line in proc.stdout:
                log.append(guard.scrub(line.decode("utf8","replace"))[-2000:])

        reader=threading.Thread(target=drain,daemon=True)
        reader.start()
        try:
            bind(proc)
            deadline=time.monotonic()+120
            while proc.poll() is None:
                if cancelled() or time.monotonic()>=deadline:
                    check["error"]="cancelled_or_timeout"
                    return check
                time.sleep(.15)
            reader.join(3)
            if reader.is_alive():
                check["error"]="incomplete_test_output"
                return check
            tail=guard.scrub("".join(log))[-2000:]
            check.update(exit_code=proc.returncode,ok=proc.returncode==0)
            if suite=="unittest" and "Ran 0 tests" in tail:
                check.update(ok=False,error="no_tests")
            if not check["ok"]:
                check["tail"]=tail[-1200:]
        finally:
            if proc.poll() is None:
                _kill_process_tree(proc)
            reader.join(2)
            if not reader.is_alive():
                proc.stdout.close()
    except OSError as exc:
        check["error"]=type(exc).__name__
    return check
