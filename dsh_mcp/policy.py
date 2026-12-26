"""Local launch policy. No policy path or privilege override is accepted over MCP."""
from dataclasses import dataclass
from decimal import Decimal
import json
import os
from pathlib import Path
import re

MODES = ("read-only", "workspace-write", "danger-full-access")
SUITES = {"unittest", "pytest", "git_diff"}
COMPACT_MODES = ("off", "hint", "require", "auto")
ISOLATION_MODES = ("compat", "strict")


class Denied(ValueError):
    pass


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise Denied("Duplicate policy setting")
        result[key] = value
    return result


def _strings(value):
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() == v and v for v in value):
        raise Denied("Invalid policy list")
    return tuple(value)


@dataclass(frozen=True)
class Policy:
    roots: tuple[Path, ...]
    maximum: str = "read-only"
    providers: tuple[str, ...] = ()
    desktop: bool = False
    suites: tuple[str, ...] = ()
    plugins: bool = False
    native: tuple[str, ...] = ()
    worktree_root: Path | None = None
    max_repairs: int = 0
    repair_token_limit: int = 50000
    context_compact_mode: str = "off"
    context_compact_tokens: int = 0
    memory_isolation: str = "compat"
    follow_host_cwd: bool = False
    host_root: Path | None = None

    @classmethod
    def load(cls, home):
        override = os.environ.get("DSH_MCP_POLICY")
        path, usable = policy_file(os.environ, home)
        if override is None and not path.exists():
            return cls((Path.cwd().resolve(),))
        try:
            if not usable:
                raise Denied("Use an absolute policy path")
            obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
            if not isinstance(obj, dict) or set(obj) - {
                "roots","max_permission","providers","allow_desktop","verify_suites","allow_plugin_manager","native_plugins","worktree_root","max_repairs","repair_token_limit","context_compact_mode","context_compact_tokens","memory_isolation"
            }:
                raise Denied("Unknown policy setting")
            roots = tuple(Path(v) for v in _strings(obj.get("roots")))
            if not roots or not all(r.is_absolute() and r.is_dir() for r in roots):
                raise Denied("Expected existing absolute root directories")
            mode = obj.get("max_permission","read-only")
            desktop = obj.get("allow_desktop",False)
            plugins = obj.get("allow_plugin_manager",False)
            native = _strings(obj.get("native_plugins",[]))
            if any(not re.fullmatch(r"(?:@[a-zA-Z0-9_-]+/)?[\w.+-]+@\d+\.\d+\.\d+[-.a-zA-Z0-9+]*",v) for v in native):
                raise Denied("Use exact package versions")
            suites = _strings(obj.get("verify_suites",[]))
            providers = _strings(obj.get("providers",[]))
            if "providers" in obj and not providers:
                raise Denied("Specify allowed providers or omit the setting for the default only")
            if mode not in MODES or type(desktop) is not bool or type(plugins) is not bool or set(suites)-SUITES:
                raise Denied("Invalid policy setting")
            repairs = obj.get("max_repairs",0)
            tokens = obj.get("repair_token_limit",50000)
            if type(repairs) is not int or not 0<=repairs<=3 or type(tokens) is not int or not 0<tokens<=10**9:
                raise Denied("Invalid repair limits")
            compact_mode = obj.get("context_compact_mode","off")
            compaction_tokens = obj.get("context_compact_tokens",0)
            isolation = obj.get("memory_isolation","compat")
            if type(compact_mode) is not str or compact_mode not in COMPACT_MODES:
                raise Denied("Invalid context compaction mode")
            if type(isolation) is not str or isolation not in ISOLATION_MODES:
                raise Denied("Invalid memory isolation mode")
            if type(compaction_tokens) is not int:
                raise Denied("Invalid context compaction token threshold")
            if compact_mode == "off":
                if compaction_tokens != 0:
                    raise Denied("context_compact_tokens must be 0 when context_compact_mode is off")
            elif not 1024 <= compaction_tokens <= 10**7:
                raise Denied("context_compact_tokens must be between 1024 and 10000000 when enabled")
            pool = None
            if "worktree_root" in obj:
                from .discovery import valid
                pool = Path(obj["worktree_root"])
                if not valid(pool, True) or mode=="read-only":
                    raise Denied("Use a dedicated local worktree directory with write permissions")
                pool = pool.resolve()
                for root in (*roots,home):
                    root = root.resolve()
                    if pool.is_relative_to(root) or root.is_relative_to(pool):
                        raise Denied("Keep worktrees separate from projects and DSH data")
            return cls(tuple(r.resolve(strict=True) for r in roots),mode,providers,desktop,suites,plugins,native,pool,repairs,tokens,
                       compact_mode,compaction_tokens,isolation)
        except (OSError, ValueError, RuntimeError, TypeError):
            raise Denied("Invalid or unreadable local MCP policy. Fix configuration and restart.") from None

    def contains(self, value, tag=""):
        try:
            p = Path(value)
            if not p.is_absolute() or str(p).startswith(("\\\\?\\", "\\\\.\\")):
                return False
            real = p.resolve()
            if self.follow_host_cwd:
                if self.host_root is None:
                    from .scope import confirmed_project
                    return confirmed_project(tag, real)
                return real.is_dir() and real.is_relative_to(self.host_root)
            return any(real.is_relative_to(root) for root in self.roots)
        except (ValueError, RuntimeError, OSError):
            return False

    def accepts_row(self, row):
        tag = row.get("scope_id", "")
        key = row.get("task_id", "")
        if not tag and key and key.startswith("ag1:"):
            tag = key.split(":", 2)[1]
        return all(self.contains(x, tag) for x in (row["cwd"], *row.get("roots", [])))

    def check(self, opts, suite, tag=""):
        mode = opts["permission_mode"]
        if mode not in MODES or MODES.index(mode) > MODES.index(self.maximum):
            raise Denied("Permission exceeds local policy")
        if opts.get("compact") and self.context_compact_mode == "off":
            raise Denied("Context compaction is disabled in local policy")
        if not self.contains(opts["cwd"], tag) or any(not self.contains(d, tag) or not Path(d).is_dir()
                                                for d in opts["add_dirs"] or ()):
            raise Denied("Directory outside allowed roots or unavailable")
        if opts["enable_windows_mcp"] and not (self.desktop and mode == MODES[-1]):
            raise Denied("Desktop control is not allowed")
        if opts["enable_plugin_manager"] and not (self.plugins and mode == MODES[-1]):
            raise Denied("Plugin management is not allowed")
        if suite_problem(self, suite, mode, opts.get("approval_policy", "never")):
            raise Denied("Verification suite is not allowed")

    def allows(self, provider, default):
        return provider in self.providers if self.providers else provider == default


def policy_file(env, home):
    """Resolve DSH_MCP_POLICY once and reject relative, UNC or reparse-point paths."""
    from .discovery import local
    override = env.get("DSH_MCP_POLICY")
    path = Path(override) if override is not None else Path(home) / "mcp-bridge-policy.json"
    try:
        usable = path.is_absolute() and local(path)
    except (OSError, ValueError, RuntimeError):
        usable = False
    return path, usable


MAX_REPAIRS = 3


def _problem(reason, message):
    return reason, message


def scope_problem(scoped, scope_ok):
    if scoped and not scope_ok:
        return _problem("selection_required", "Missing scope or changed cwd. Refresh the hook and select explicitly.")
    return None


def worktree_problem(opts, policy):
    if not opts.get("worktree"):
        return None
    if (not policy.worktree_root or opts.get("temporary") or opts.get("session_id")
            or opts.get("add_dirs") or opts.get("permission_mode") != "workspace-write"
            or opts.get("enable_windows_mcp") or opts.get("enable_plugin_manager")
            or opts.get("handoff_summary") or opts.get("handoff") is not None or opts.get("compact")
            or not (opts.get("task_id", "").strip() or opts.get("resume_job_id", "").strip())):
        return _problem("policy_denied", "Worktree requires local worktree_root, workspace-write and a persistent task without other directories.")
    return None


def routing_problem(opts):
    mode = opts.get("routing_mode", "default")
    estimates = (opts.get("expected_input_tokens", 0), opts.get("expected_output_tokens", 0))
    if mode not in ("default", "economy") or any(type(x) is not int or not 0 <= x <= 10**9 for x in estimates):
        return _problem("invalid_input", "Use default or economy and nonnegative token estimates")
    if mode == "economy" and not all(estimates):
        return _problem("invalid_input", "Economy requires positive expected_input_tokens and expected_output_tokens")
    return None


def selection_problem(scoped, opts):
    if not scoped:
        return None
    if opts.get("session_id") or (opts.get("temporary") and (
            opts.get("intent") or opts.get("task_id") or opts.get("resume_job_id")
            or opts.get("handoff_summary") or opts.get("handoff") is not None or opts.get("compact"))):
        return _problem("conflict", "Do not mix raw session IDs, temporary and persistent operations.")
    return None


def memory_isolation_problem(policy, opts):
    if getattr(policy, "memory_isolation", "compat") == "strict" and str(opts.get("session_id") or "").strip():
        return _problem("memory_isolation_denied", "Raw session_id is not allowed with strict memory isolation")
    return None


def compact_problem(policy, opts):
    if not opts.get("compact"):
        return None
    if policy.context_compact_mode == "off":
        return _problem("policy_denied", "Context compaction is disabled in local policy")
    if (opts.get("temporary") or opts.get("worktree") or opts.get("max_repairs")
            or str(opts.get("session_id") or "").strip()
            or str(opts.get("resume_job_id") or "").strip()
            or opts.get("required_plugins") or opts.get("optional_plugins") or opts.get("native_plugins")
            or str(opts.get("handoff_summary") or "").strip() or opts.get("handoff") is not None):
        return _problem("conflict", "compact requires a persistent task without temporary, worktree, repairs, raw session, resume, native plugins or handoff")
    return None


def plugin_session_problem(plugins, opts):
    if plugins and (opts.get("session_id") or opts.get("enable_plugin_manager") or opts.get("enable_windows_mcp")):
        return _problem("capability_denied", "Native plugins require managed sessions and separate privileges.")
    return None


def suite_problem(policy, suite, permission_mode, approval_policy="never"):
    """Single verification-suite gate shared by Policy.check and the server."""
    if not suite:
        return None
    if suite not in SUITES or permission_mode != MODES[-1] or approval_policy != "never":
        return _problem("invalid_suite", "Only explicit pytest, unittest or git_diff in full-access/never mode")
    if suite not in policy.suites:
        return _problem("policy_denied", "Verification suite is not allowed")
    return None


def repair_problem(policy, opts, suite, checks, limit, budget, ceiling, native):
    """Pure repair gates; pricing lookup stays in repair.validate."""
    if type(limit) is not int or not 0 <= limit <= min(policy.max_repairs, MAX_REPAIRS):
        return _problem("policy_denied", "max_repairs exceeds local policy")
    if not limit:
        if ceiling:
            return _problem("policy_denied", "repair_cost_limit requires bounded repairs")
        return None
    if (not 0 < budget <= policy.repair_token_limit or not (checks or suite in ("unittest", "pytest"))
            or opts.get("permission_mode") == "read-only" or opts.get("temporary") or opts.get("session_id")
            or opts.get("enable_windows_mcp") or opts.get("enable_plugin_manager") or native
            or opts.get("handoff_summary") or opts.get("handoff") is not None or opts.get("compact")
            or opts.get("resume_job_id") or suite == "git_diff"):
        return _problem("policy_denied", "Repairs require a persistent writable task, verification and bounded token_budget without extra privileges")
    if ceiling and (not re.fullmatch(r"[A-Z]{3} \d{1,8}(?:\.\d{1,8})?", ceiling)
                    or Decimal(ceiling[4:]) <= 0):
        return _problem("policy_denied", "Use repair_cost_limit like USD 0.50")
    return None


def temporary_problem(opts):
    if opts.get("temporary") and (opts.get("task_id", "").strip() or opts.get("session_id", "").strip()
                                  or opts.get("handoff_summary", "").strip()
                                  or opts.get("handoff") is not None or opts.get("compact")):
        return _problem("invalid_input", "Temporary runs cannot resume or bind a task")
    return None


def handoff_problem(opts, existing, session_id, archived=False):
    summary = str(opts.get("handoff_summary") or "").strip()
    handoff = opts.get("handoff")
    compact = bool(opts.get("compact"))
    if handoff is not None and summary:
        return _problem("invalid_input", "Use either handoff or handoff_summary, not both")
    if handoff is not None and not isinstance(handoff, dict):
        return _problem("invalid_input", "handoff must be a JSON object")
    if compact and (summary or handoff is not None):
        return _problem("invalid_input", "compact cannot be combined with handoff or handoff_summary")
    if (summary or handoff is not None) and (not existing or session_id):
        return _problem("invalid_input", "Use handoff or handoff_summary only with an existing task_id and no session_id")
    if compact and not existing:
        return _problem("invalid_input", "compact requires an existing persistent task")
    if compact and archived:
        return _problem("conflict", "Archived tasks cannot be compacted; restore the task first")
    return None


def selection_matrix(opts, policy, *, scoped=False, scope_ok=True):
    """Pure selection-stage preflight: worktree, routing, scope and mixing."""
    for problem in (memory_isolation_problem(policy, opts), worktree_problem(opts, policy),
                    compact_problem(policy, opts), routing_problem(opts),
                    scope_problem(scoped, scope_ok), selection_problem(scoped, opts)):
        if problem:
            return problem
    return None


def execution_matrix(opts, policy, *, plugins=(), native=(), suite="", checks=(), budget=0, limit=0,
                     ceiling="", policy_check=True):
    """Pure execution-stage preflight: plugins, suite, repair and Policy.check."""
    for problem in (memory_isolation_problem(policy, opts), compact_problem(policy, opts),
                    plugin_session_problem(plugins, opts),
                    suite_problem(policy, suite, opts.get("permission_mode", "read-only"),
                                  opts.get("approval_policy", "never")),
                    repair_problem(policy, opts, suite, checks, limit, budget, ceiling, native)):
        if problem:
            return problem
    if not policy_check:
        return None
    try:
        policy.check(opts, suite)
    except Denied as exc:
        return _problem("policy_denied", str(exc))
    return None


def request_problem(opts, policy, *, scoped=False, scope_ok=True, plugins=(), native=(),
                    suite=None, checks=None, budget=None, limit=None, ceiling=None):
    """Single pure preflight for the request option matrix (both stages).

    Explicit kwargs override the matching request fields; otherwise values are read from opts.
    """
    suite = opts.get("verify_suite", "") if suite is None else suite
    checks = (opts.get("verify_files") or ()) if checks is None else checks
    budget = opts.get("token_budget", 0) if budget is None else budget
    limit = opts.get("max_repairs", 0) if limit is None else limit
    ceiling = opts.get("repair_cost_limit", "") if ceiling is None else ceiling
    problem = selection_matrix(opts, policy, scoped=scoped, scope_ok=scope_ok)
    if problem:
        return problem
    return execution_matrix(opts, policy, plugins=plugins, native=native, suite=suite,
                            checks=checks, budget=budget, limit=limit, ceiling=ceiling)

_SECRET = re.compile(r"(?i)(?:api[-_]?key|access[-_]?token|refresh[-_]?token|auth(?:orization)?|password|passwd|secret|cookie|credential|private[-_]?key|token)$")
_CREDENTIAL = re.compile(r"""(?ix)
    (?:\b(?:bearer|basic)\s+[a-z0-9._~+/=-]+)
    |(?:\b(?:sk-|gh[pousr]_|github_pat_|AIza)[\w.-]{8,})
    |(?:\beyJ[\w-]+\.[\w-]+\.[\w-]+)
    |(?:https?://[^/\s@]+@)
    |(?:\b[\w.-]{0,64}(?:api[_-]?key|token|password|passwd|secret|cookie|authorization|credential)[\w.-]*["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+))
""")
MASK = "[REDACTED]"

_SECRET_KIND_PATTERNS = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("provider_token", re.compile(
        r"(?<![A-Za-z0-9_-])(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}"
        r"|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
        r"|AIza[0-9A-Za-z_-]{30,}|xox[baprs]-[A-Za-z0-9-]{20,})")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("url_credential", re.compile(r"(?i)\bhttps?://[^/\s:@]+:[^/\s@]+@")),
    ("authorization", re.compile(
        r"(?i)\bAuthorization\s*[:=]\s*(?:(?:Bearer|Basic|Token)\s+)?[\"']?[A-Za-z0-9._~+/=-]{20,}")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("basic_auth", re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{16,}")),
)
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?i)(?:[\"']?[A-Za-z0-9_.-]{0,64}(?:api[_-]?key|secret|password|passwd|access[_-]?token|refresh[_-]?token)[\"']?)"
    r"\s*[:=]\s*(?:\"([^\"]{20,})\"|'([^']{20,})'|([A-Za-z0-9_/+=-]{24,}))")
_PLACEHOLDER_WORD = re.compile(
    r"(?i)(?:^|_)(?:your|my|example|sample|placeholder|dummy|fake|test|changeme|change_me"
    r"|redacted|replace|todo|env)(?:_|$)")


def find_secret_kind(text):
    """Return the high-confidence secret category found in text, or None."""
    if not isinstance(text, str) or not text:
        return None
    for kind, pattern in _SECRET_KIND_PATTERNS:
        if pattern.search(text):
            return kind
    for match in _CREDENTIAL_ASSIGNMENT.finditer(text):
        value = match.group(1) or match.group(2) or match.group(3) or ""
        if _PLACEHOLDER_WORD.search(value) or re.fullmatch(r"[xX0*_-]+", value):
            continue
        return "credential_assignment"
    return None


def scrub(text):
    if not isinstance(text, str):
        return text
    for key,value in os.environ.items():
        if len(value)>=8 and _SECRET.search(key):
            text=text.replace(value,MASK)
    text=re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",MASK,text,flags=re.S)
    text=re.sub(r"(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]+", MASK, text)
    text=re.sub(r"(?i)([?&](?:key|sig|signature|auth|code)=)[^&\s]+",r"\1"+MASK,text)
    return _CREDENTIAL.sub(MASK,text)


def clean(value):
    if isinstance(value,dict):
        return {k: MASK if _SECRET.search(str(k)) else clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):
        return [clean(v) for v in value]
    return scrub(value)


def validate_patch(value):
    """Reject inline credentials rather than copying them to disk or corrupting their value."""
    if isinstance(value,dict):
        for key,item in value.items():
            if scrub(str(key))!=str(key) or _SECRET.search(str(key)) or str(key).casefold() in {"headers","proxyheaders","auth","cookies"}:
                raise Denied("Inline credential fields are unsupported. Use apiKeyEnv.")
            if str(key).casefold()=="apikeyenv" and (type(item) is not str or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item)):
                raise Denied("apiKeyEnv must name an environment variable")
            validate_patch(item)
    elif isinstance(value,list):
        for item in value:
            validate_patch(item)
    elif isinstance(value,str) and (type(value) is not str or scrub(value)!=value):
        raise Denied("Unsafe inline configuration. Use apiKeyEnv.")


def usage_sample(data):
    data=data if isinstance(data,dict) else {}
    keys=("inputTokens","outputTokens","totalTokens","cacheReadTokens","cacheWriteTokens","reasoningTokens")
    sample={k:data[k] for k in keys if type(data.get(k)) is int and data[k]>=0}
    if "totalTokens" not in sample and "inputTokens" in sample and "outputTokens" in sample:
        sample["totalTokens"]=sample["inputTokens"]+sample["outputTokens"]
    return sample


def budget_tokens(usage):
    """Non-cached token usage for budget checks; raw usage fields stay untouched."""
    if not isinstance(usage, dict):
        return None
    total = usage.get("totalTokens")
    if type(total) is not int or total < 0:
        return None
    cache = usage.get("cacheReadTokens")
    if type(cache) is int and cache > 0 and total >= cache:
        return max(0, total - cache)
    return total


def add_usage(progress, data):
    sample=usage_sample(data)
    progress["steps"]+=1
    if "totalTokens" not in sample:
        progress["unreported_steps"]+=1
    for key,value in sample.items():
        progress["usage"][key]=(progress["usage"].get(key) or 0)+value
    progress["usage_status"]=("unknown" if progress["usage"]["totalTokens"] is None else
                              "partial" if progress["unreported_steps"] else "reported")


def progress():
    return dict(phase="queued",tool_calls=0,tool_errors=0,steps=0,unreported_steps=0,
                usage_status="unknown",usage=dict.fromkeys(
                    ("inputTokens","outputTokens","totalTokens","cacheReadTokens","cacheWriteTokens","reasoningTokens")),
                context=dict(tokens=None,peak_tokens=None,status="unknown",step=0,turn=0,source="none"))
