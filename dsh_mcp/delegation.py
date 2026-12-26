"""Scoped goal delegation. The host plans work, the existing queue executes it."""
import asyncio
import hashlib
import inspect
import json
from pathlib import Path
import re
import time

from . import backends, codex_worker, events, interactions, policy, pricing, runtime_config, scope

TOOLS = {"dsh_ready", "dsh_delegate", "dsh_follow",
         "dsh_list_pending_interactions", "dsh_respond_interaction", "dsh_read_events"}
MAX_WAIT = 120
EVENT_LIMIT = 50


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def fail(reason, **extra):
    return dict(ok=False, reason=reason, **extra)


def encode(value):
    return json.dumps(policy.clean(value), ensure_ascii=False)


def _store(b):
    return getattr(b, "_STORE", None)


def _record(b, event_id, kind, **fields):
    """Best-effort event write; persistence failures stay diagnostic and never block tasks."""
    store = _store(b)
    if store is None:
        return dict(ok=False, reason="no_store")
    try:
        return events.append_event(store, event_id=event_id, kind=kind, **fields)
    except Exception as exc:
        events._note(f"{type(exc).__name__}: {exc}")
        return dict(ok=False, reason="write_failed", error=type(exc).__name__)


def project(b, cwd, tag, *, require_dsh=True):
    if require_dsh:
        b._preflight()
    else:
        b._preflight(policy_only=True)
    if not cwd or not scope.valid(tag, cwd) or not b.POLICY.contains(cwd, tag) or not Path(cwd).is_dir():
        raise policy.Denied("Select an authorized project with the current hook scope")
    return str(Path(cwd).resolve())


def ready(b, cwd, tag, executor="dsh"):
    if executor not in ("dsh", "codex"):
        return fail("invalid_executor")
    folder = project(b, cwd, tag, require_dsh=executor == "dsh")
    if executor == "codex":
        config, _ = runtime_config.load(b.DSH_HOME, b.POLICY)
        if not codex_worker.enabled(config):
            return fail("codex_disabled", executor="codex")
        configured = str(config.get("codex_exe") or "")
        exe = codex_worker.executable(configured) if configured else codex_worker.executable()
        if not exe:
            return fail("codex_unavailable", executor="codex")
        if not codex_worker.permitted(b.POLICY, configured):
            return fail("codex_requires_local_opt_in", executor="codex")
        codex_status = codex_worker.status(config, b.POLICY)
        eff_perm = codex_status.get("effective_permission", "read-only")
        return dict(ok=True, executor="codex", effective_permission=eff_perm,
                    ephemeral=eff_perm == "read-only", login_verified=False, max_parallel=b._LIMIT,
                    read_token_budget=config.get("read_token_budget", 0),
                    write_token_budget=config.get("write_token_budget", 0),
                    can_write=eff_perm != "read-only",
                    evidence="cwd" if eff_perm != "read-only" else "goal and review_files only",
                    max_input_bytes=codex_worker.MAX_INPUT,
                    codex_enabled=True,
                    codex_permission_mode=codex_status.get("permission_mode", "read-only"),
                    codex_allow_network_env=bool(codex_status.get("allow_network_env", False)),
                    codex_model=str(config.get("codex_model") or ""),
                    codex_reasoning_effort=str(config.get("codex_reasoning_effort") or ""),
                    codex_timeout_sec=config.get("codex_timeout_sec", 0),
                    codex_exe_source=codex_status.get("source", "missing"),
                    codex_status=codex_status)
    catalog = json.loads(b.dsh_list_models())
    if catalog.get("reason"):
        return fail("configuration")
    providers = catalog.get("providers", [])
    cooling = {
        (c["provider"], c["model"])
        for c in (catalog.get("cooling_down") or [])
        if isinstance(c, dict) and c.get("provider") and c.get("model")
    }
    rt = runtime_config.snapshot(b.DSH_HOME, b.POLICY, providers, catalog.get("default_model") or {}, cooldowns=cooling)
    has_models = sum(len(p["models"]) for p in providers) > 0
    info = dict(
        ok=has_models, executor="dsh",
        maximum=b.POLICY.maximum,
        effective_permission=rt["effective_permission"],
        superagent=rt["superagent_active"],
        agent_preset=rt["agent_preset"],
        context_compact_tokens=rt["context_compact_tokens"],
        isolation=rt["session_mode"],
        session_mode=rt["session_mode"],
        max_parallel=b._LIMIT,
        default_model=catalog.get("default_model"),
        active_primary=rt["active_primary"],
        queue=rt["ordered_queue"],
        runtime_config_status=rt["status"],
        model_count=sum(len(p["models"]) for p in providers),
        verification=list(b.POLICY.suites),
        max_repairs=b.POLICY.max_repairs,
        worktree=bool(b.POLICY.worktree_root),
        native_inventory=b._EXTENDED,
        compaction=rt["context_compact_mode"],
        read_token_budget=rt.get("read_token_budget", runtime_config.AUTO_TOKEN_BUDGET),
        write_token_budget=rt.get("write_token_budget", runtime_config.AUTO_TOKEN_BUDGET),
        budget_mode=rt.get("budget_mode", "autonomous"),
        budget_source=rt.get("budget_source", "default"),
    )
    if rt["agent_preset"] not in runtime_config.HEADLESS_PRESETS:
        info.update(ok=False, reason="unsupported_preset")
        return info
    if not has_models:
        info["reason"] = "no_allowed_provider"
        return info
    info["models"] = [{"provider": p["provider"], "model": m.get("id")}
                      for p in providers for m in p["models"]][:32]
    rates = pricing.load(b.DSH_HOME)
    info["local_prices"] = bool(rates.prices)
    if b._EXTENDED:
        report = json.loads(b._inventory(cwd=folder, tag=tag))
        if report.get("reason"):
            return fail(report["reason"])
        items = report["items"]
        info["skills"] = [r["name"] for r in items if r["kind"] == "skill"][:64]
        info["headless_plugins"] = [
            {k: r.get(k) for k in ("name", "installed", "enabled", "authorized", "verified")}
            for r in items if r["kind"] == "plugin" and r["source"] == "headless"][:32]
        info["inventory_issues"] = report["issues"]
        info["more_inventory"] = report["truncated"] or len(items) > 32
    try:
        b.caps.plan(b.DSH_HOME, b.POLICY, "read-only", [], [])
    except policy.Denied:
        info.update(ok=False, reason="headless_profile_requires_review",
                    next="Review dsh_list_plugins and use authorized advanced tools. Never elevate automatically.")
    return info


def job_summary(b, row, tag):
    jid = row["job_id"]
    task = b._plain_task_id(row)
    snap = json.loads(b.dsh_get_task(jid,scope_id=tag,task_id=task))
    if "status" not in snap:
        raise policy.Denied("Unavailable job")
    result = snap.get("result") or {}
    progress = snap.get("progress") or {}
    state = snap["status"]
    verified = snap.get("verification_ok")
    text = str(result.get("text") or "")
    reason = snap.get("reason")
    if state in b._ACTIVE:
        action = "wait"
    elif state == "completed":
        action = "review_result" if result else "inspect_artifacts"
        if not result and row.get("executor") == "codex":
            action = "result_unavailable_after_restart"
    elif state == "interrupted":
        action = "inspect_before_confirmed_resume"
    elif reason == "handoff_required":
        action = "prepare_handoff"
    elif reason == "verification_failed":
        action = "review_checks"
    else:
        action = "stop_and_inspect"
    attempts = result.get("attempts") or []
    denied = {key: result[key] for key in ("denied_file", "denied_kind")
              if isinstance(result.get(key), str) and result[key]}
    return dict(job_id=jid, task_id=task, executor=row.get("executor","dsh"), index=row["delegation"]["index"], status=state,
                phase=progress.get("phase"), steps=progress.get("steps"), reason=reason,
                next=action, verification="passed" if verified else "failed" if verified is False else "not_run",
                checks=snap.get("checks",[]), result_available=bool(result), text=text[:6000],
                truncated=len(text)>6000, turns=result.get("turns"), possibly_stalled=snap.get("possibly_stalled",False),
                budget=row["budget"], tokens=policy.budget_tokens(progress.get("usage")),
                usage_status=progress.get("usage_status"), routing=snap.get("routing"),
                budget_exceeded=bool(snap.get("budget_exceeded")),
                model=attempts[-1].get("model") if attempts else None,
                attempts=len(attempts), compact_hint=bool(result.get("compact_hint") or result.get("handoff_hint")),
                repair_stop=(snap.get("repair") or {}).get("stop"), **denied)


def status(b, tag, run):
    if not scope.valid(tag) or not re.fullmatch(r"run_[a-f0-9]{32}", run):
        return fail("unknown_run")
    with b._journal() as db:
        rows = [json.loads(raw) for raw, in db.execute(
            """SELECT data FROM jobs WHERE json_extract(data,'$.delegation.run_id')=?
               AND json_extract(data,'$.scope_id')=? ORDER BY json_extract(data,'$.delegation.index')""",
            (run,tag))]
    if not rows:
        return fail("unknown_run")
    executor = rows[0].get("executor", "dsh")
    try:
        if executor == "codex":
            b._preflight(policy_only=True)
        else:
            b._preflight()
    except Exception:
        return fail("restart_required")
    if not all(b.POLICY.accepts_row(r) and r.get("executor", "dsh") == executor for r in rows):
        return fail("unknown_run")
    jobs = [job_summary(b,row,tag) for row in rows]
    count = rows[0]["delegation"]["count"]
    pending = any(j["status"] in b._ACTIVE for j in jobs)
    terminal_count = sum(1 for j in jobs if j["status"] not in b._ACTIVE)
    complete = len(rows)==count and all(j["status"]=="completed" for j in jobs)
    if executor == "codex" and not all(j["result_available"] for j in jobs):
        complete = False
    summary_ready = len(rows)==count and terminal_count==count
    known = sum(j["tokens"] or 0 for j in jobs)
    return dict(ok=True,run_id=run,executor=executor,jobs=jobs,expected=count,pending=pending,
                terminal_count=terminal_count,summary_ready=summary_ready,
                outcome="partial_submission" if len(rows)!=count else "running" if pending else
                        "completed" if complete else "needs_review",
                reported_non_cached_tokens=known if any(j["tokens"] is not None for j in jobs) else None,
                usage_complete=len(rows)==count and all(j["usage_status"]=="reported" for j in jobs),
                next="dsh_follow" if pending else "review_results_and_checks" if complete else "inspect_before_retry")


def _summary_kind(report):
    outcome = report.get("outcome")
    if outcome == "completed":
        return "completed"
    if outcome == "cancelled":
        return "cancelled"
    return "failed"


def _summarize(b, tag, run, report):
    if not report.get("ok") or not report.get("summary_ready"):
        return
    jobs = report.get("jobs") or []
    payload = dict(outcome=report.get("outcome"), expected=report.get("expected"),
                   terminal_count=report.get("terminal_count"),
                   jobs=[dict(job_id=j.get("job_id"), status=j.get("status"),
                              verification=j.get("verification")) for j in jobs[:8]])
    _record(b, f"{run}:summary", _summary_kind(report), scope_id=tag, run_id=run,
            job_id="", task_id="", payload=payload)


def replay_assessment(*, delivered=False, error_code=None, attempt=0, method="dsh_delegate"):
    """Structured retry guidance for delegation submission; never replays writes blindly."""
    policy_label = backends.classify_replay(
        method, delivered=delivered, error_code=error_code, attempt=attempt)
    not_delivered = backends.is_not_delivered(error_code)
    safe_to_retry = bool(policy_label == "retry_pre_dispatch" and not_delivered and not delivered)
    return dict(replay_policy=policy_label, safe_to_retry=safe_to_retry,
                not_delivered=not_delivered)


def _pending_for_run(b, tag, run):
    store = _store(b)
    if store is None:
        return []
    try:
        listed = interactions.list_pending(store, tag)
        items = listed.get("interactions", []) if listed.get("ok") else []
        with b._journal() as db:
            job_ids = {r[0] for r in db.execute(
                """SELECT id FROM jobs WHERE json_extract(data,'$.delegation.run_id')=?
                   AND json_extract(data,'$.scope_id')=?""", (run, tag))}
        return [x for x in items if x.get("run_id") == run or x.get("job_id") in job_ids]
    except Exception:
        return []


async def follow(b, tag, run, seconds, after_seq=0):
    if not 0 <= seconds <= MAX_WAIT:
        return fail("invalid_wait")
    try:
        cursor = max(0, int(after_seq or 0))
    except (TypeError, ValueError):
        return fail("invalid_cursor")
    deadline = time.monotonic()+seconds
    delay = .2
    pending_input = []
    while True:
        report = await asyncio.to_thread(status,b,tag,run)
        if report.get("ok"):
            pending_input = _pending_for_run(b, tag, run)
        left = deadline-time.monotonic()
        if not report.get("pending") or left <= 0 or pending_input:
            break
        await asyncio.sleep(min(left,delay))
        delay = min(1.5,delay*1.6)
    if report.get("ok"):
        report["input_required"] = bool(pending_input)
        report["pending_interactions"] = pending_input
        _summarize(b, tag, run, report)
        store = _store(b)
        if store is None:
            report.update(after_seq=cursor, events=[], next_seq=cursor, has_more=False,
                          last_seq=cursor)
            return report
        try:
            page = events.read_events(store, after_seq=cursor, limit=EVENT_LIMIT,
                                      run_id=run, scope_id=tag)
            if page.get("error"):
                report["events_error"] = page["error"]
            report.update(after_seq=page.get("next_seq", cursor),
                          events=page.get("events", []),
                          next_seq=page.get("next_seq", cursor),
                          has_more=bool(page.get("has_more")),
                          last_seq=page.get("last_seq", cursor))
        except Exception as exc:
            events._note(f"{type(exc).__name__}: {exc}")
            report.update(after_seq=cursor, events=[], next_seq=cursor, has_more=False,
                          last_seq=cursor, events_error=type(exc).__name__)
    return report


def submit(b, cwd, tag, goal, parallel, previous, request_id, write, files, budget, mode, repairs,
           executor="dsh", review_files=None):
    if executor not in ("dsh", "codex"):
        return fail("invalid_executor")
    codex = executor == "codex"
    review_files = review_files or []
    if (review_files and not codex) or len(review_files) > 16:
        return fail("invalid_review_files")
    folder = project(b,cwd,tag,require_dsh=not codex)
    rt_cfg, _rt_status = runtime_config.load(b.DSH_HOME, b.POLICY)
    codex_eff = codex_worker.effective_permission(rt_cfg, b.POLICY) if codex else "read-only"
    if codex:
        if not codex_worker.enabled(rt_cfg):
            return fail("codex_disabled", executor=executor)
        if write and codex_eff == "read-only":
            return fail("codex_read_only_ephemeral", executor=executor)
        if (repairs or mode == "economy") or (previous and codex_eff == "read-only"):
            return fail("codex_read_only_ephemeral", executor=executor)
        configured = str(rt_cfg.get("codex_exe") or "")
        exe = codex_worker.executable(configured) if configured else codex_worker.executable()
        if not exe:
            return fail("codex_unavailable", executor=executor)
        if not codex_worker.permitted(b.POLICY, configured):
            return fail("codex_requires_local_opt_in", executor=executor)
    goals = [goal.strip()] + [item.strip() for item in parallel]
    count = len(goals)
    if (count>b._LIMIT or not all(0<len(g)<=32000 for g in goals) or len(set(goals))!=count
            or mode not in ("auto","default","economy") or budget<0
            or len(request_id)>120 or len(files)>100 or repairs<0):
        return fail("invalid_plan")
    if budget == 0:
        # Tool parameter 0 keeps its meaning: use the live config. A configured value of 0 is
        # autonomous mode (no bridge default cap), so the task runs unlimited (token_budget=0).
        if write:
            budget = int(rt_cfg.get("write_token_budget", runtime_config.DEFAULT_WRITE_TOKEN_BUDGET))
        else:
            read_default = int(rt_cfg.get("read_token_budget", runtime_config.DEFAULT_READ_TOKEN_BUDGET))
            # Each parallel read gets its own configured default budget.
            budget = read_default * count if count > 1 and read_default > 0 else read_default
    if budget < 0 or (budget > 0 and not count<=budget<=10**9):
        return fail("invalid_plan")
    if parallel and (write or files or previous or repairs):
        return fail("parallel_requires_independent_reads")
    if repairs and not (write and files):
        return fail("repairs_require_writable_checks")
    if write and mode=="economy":
        return fail("writes_use_default_model")
    key = str(Path(folder)).casefold()
    # Preserve existing DSH run identifiers. Distinct executors have independent replay keys.
    plan = [goals, previous, write, files, budget, mode, repairs]
    if codex:
        key = "codex:" + key
        plan.extend([executor, review_files])
    fingerprint = digest(plan)
    run = "run_"+digest([tag,key,("id",request_id) if request_id else ("plan",fingerprint)])[:32]
    if previous:
        with b._journal() as db:
            prior = b._read(db,previous)
        if (not prior or prior.get("executor","dsh")!=executor or prior.get("scope_id")!=tag or prior["cwd"]!=folder
                or not b.POLICY.accepts_row(prior) or not prior.get("delegation")
                or not prior.get("session_id") or prior["status"]!="completed"):
            return fail("select_completed_delegation")
        task = b._plain_task_id(prior)
    economy = mode=="economy" or (not codex and mode=="auto" and not write and not previous
                                   and bool(pricing.load(b.DSH_HOME).prices))
    # Authorize at most one same-provider retry for independent reads. The
    # executor still decides whether a failure is transient and resumable.
    ceiling = codex_eff if codex else runtime_config.effective_permission(rt_cfg, b.POLICY)
    if write and ceiling == "read-only":
        return fail("policy_denied", executor=executor)
    if codex:
        write_perm = codex_eff if write else "read-only"
    else:
        write_perm = "danger-full-access" if rt_cfg.get("superagent") and ceiling == "danger-full-access" else "workspace-write"
    retry_read = not codex and not write and not previous
    accepted = []
    for i, instruction in enumerate(goals):
        marker = dict(run_id=run,index=i,count=count,fingerprint=fingerprint)
        if codex:
            marker["executor"] = executor
        options = dict(task=instruction,scope_id=tag,cwd=cwd,intent="continue" if previous else "new",
                       task_id=task if previous else f"auto-{run[4:]}-{i+1}",
                       permission_mode=write_perm if write else "read-only",
                       token_budget=budget//count + int(i<budget%count),verify_files=files,
                       max_repairs=repairs,auto_fallback=retry_read,max_fallbacks=1 if retry_read else 0)
        if codex:
            options["task_id"] = f"codex-{run[4:]}-{i+1}"
        if economy:
            options.update(routing_mode="economy",expected_input_tokens=1024+len(instruction),
                           expected_output_tokens=1024)
        bound = inspect.signature(b.dsh_start_task).bind(**options)
        bound.apply_defaults()
        extra = {"review_files": review_files} if codex else {}
        response = b._submit(dict(bound.arguments),True,expected_job=previous or None,delegation=marker, **extra)
        if not response.get("job_id"):
            return dict(response,run_id=run,accepted=accepted)
        accepted.append(response["job_id"])
    _record(b, f"{run}:queued", "queued", scope_id=tag, run_id=run, job_id="", task_id="",
            payload=dict(expected=count, write=bool(write), mode=mode, executor=executor))
    return dict(ok=True,run_id=run)


def register(b):
    @b.mcp.tool()
    def dsh_ready(cwd: str, scope_id: str, executor: str="dsh") -> str:
        """Check only the selected executor (dsh or codex). No model call or login check."""
        try:
            return encode(ready(b,cwd,scope_id,executor))
        except Exception:
            return encode(fail("check_project_policy_or_environment"))

    @b.mcp.tool()
    async def dsh_delegate(goal: str, cwd: str, scope_id: str, parallel_goals: list[str] | None=None,
                           continue_from: str="", request_id: str="", write: bool=False,
                           verify_files: list[str] | None=None, token_budget: int=0,
                           strategy: str="auto", max_repairs: int=0, wait_seconds: int=5,
                           executor: str="dsh", review_files: list[str] | None=None) -> str:
        """Delegate a concrete project goal without a task ID. Pass current hook scope and absolute cwd.
        Choose executor=dsh (default) or codex directly. Codex is read-only and ephemeral:
        supply evidence in goal or authorized relative UTF-8 review_files, no tools or continuation.
        Add up to two independent read-only goals to run concurrently. For the same task pass its latest
        completed job_id as continue_from. Identical requests reuse jobs. A fresh request_id starts distinct
        work. Use write only for authorized project edits. verify_files checks relative files. Soft budget
        shared across jobs; 0 uses the live config (write_token_budget for writes, read_token_budget
        per read goal for parallel reads; a configured 0 means autonomous, no bridge default cap).
        auto favors priced reads, default for edits. Follow pending runs with dsh_follow;
        wait_seconds accepts 0-120 and long runs converge faster with a single long wait."""
        if not 0 <= wait_seconds <= MAX_WAIT:
            return encode(fail("invalid_wait"))
        try:
            reply = await asyncio.to_thread(submit,b,cwd,scope_id,goal,parallel_goals or [],
                continue_from,request_id,write,verify_files or [],token_budget,strategy,max_repairs,executor,review_files)
            if not reply.get("ok"):
                return encode(dict(replay_assessment(delivered=True), **reply))
            result = await follow(b,scope_id,reply["run_id"],wait_seconds,0)
            return encode(dict(replay_assessment(delivered=True), **result))
        except policy.Denied:
            return encode(fail("policy_denied"))
        except Exception as exc:
            code = getattr(exc, "error_code", None) or getattr(exc, "errno_code", None)
            return encode(dict(fail("submission_uncertain",next="Inspect jobs. Never retry under a different ID."),
                               **replay_assessment(delivered=True, error_code=code)))

    @b.mcp.tool()
    async def dsh_follow(run_id: str, scope_id: str, wait_seconds: int=10, after_seq: int=0) -> str:
        """Wait 0-120 seconds for this run; returns as soon as every job is terminal or the wait expires.
        Pass after_seq to receive incremental events, next_seq and has_more. For long runs prefer one call
        with wait_seconds=60-120 instead of repeated 5-10 second polls. Inspect each status, text and
        verification; ok means query succeeded."""
        try:
            return encode(await follow(b,scope_id,run_id,wait_seconds,after_seq))
        except Exception:
            return encode(fail("inspection_failed"))

    @b.mcp.tool()
    def dsh_list_pending_interactions(cwd: str, scope_id: str, job_id: str | None = None) -> str:
        """List pending approvals/questions for scope_id and cwd (optionally filtered by job_id)."""
        try:
            folder = project(b, cwd, scope_id)
        except policy.Denied:
            return encode(fail("policy_denied"))
        store = _store(b)
        if store is None:
            return encode(fail("no_store"))
        try:
            result = interactions.list_pending(store, scope_id, cwd=folder, job_id=job_id or "")
            items = result.get("interactions", []) if result.get("ok") else []
            extra = {"reason": result["reason"]} if result.get("reason") else {}
            return encode(dict(ok=bool(result.get("ok")), interactions=items,
                               count=len(items), expired=result.get("expired", []), **extra))
        except ValueError:
            return encode(fail("invalid_input"))

    @b.mcp.tool()
    def dsh_respond_interaction(cwd: str, scope_id: str, job_id: str, interaction_id: str,
                                decision: str, answer: str | None = None) -> str:
        """Respond to a pending approval/question bound to scope_id, cwd and job_id."""
        try:
            folder = project(b, cwd, scope_id)
        except policy.Denied:
            return encode(fail("policy_denied"))
        store = _store(b)
        if store is None:
            return encode(fail("no_store"))
        try:
            return encode(interactions.respond_interaction(
                store, interaction_id, scope_id, folder, decision,
                answer=answer, job_id=job_id))
        except ValueError as exc:
            return encode(fail("invalid_input", error=str(exc)))

    @b.mcp.tool()
    def dsh_read_events(cwd: str, scope_id: str, run_id: str | None = None,
                        job_id: str | None = None, after_seq: int = 0,
                        limit: int = 100) -> str:
        """Read persisted events after_seq cursor in ascending seq order for this scope."""
        try:
            project(b, cwd, scope_id, require_dsh=False)
        except policy.Denied:
            return encode(fail("policy_denied"))
        store = _store(b)
        if store is None:
            return encode(fail("no_store"))
        page = events.read_events(store, after_seq=after_seq, limit=limit,
                                  run_id=run_id or "", job_id=job_id or "",
                                  scope_id=scope_id)
        result = dict(page, ok=not bool(page.get("error")))
        return encode(result)
