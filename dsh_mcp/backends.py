"""M15.5 execution-backend capability matrix, selection and replay safety.

Adapted MIT design from `google-q-dot/dsh-mcp-bridge`
commit `427a3e6a09a44d45fa2dc050119d4a79240129d7`.

MIT License

Copyright (c) 2026 MCP bridge contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Only pure decision helpers live here: no process spawning, no network I/O and no
imports of the existing runtime path. Callers keep ownership of dispatch and state.
"""
import hmac
from urllib.parse import urlsplit


CAPABILITY_FIELDS = (
    "streaming_events",
    "session_resume",
    "session_load_existing",
    "approval_roundtrip",
    "question_roundtrip",
    "verified",
    "enabled_by_default",
)

# M15.1 measured capabilities (docs/reports/m15-feasibility.md): headless is the only
# verified, default-enabled backend; acp and native remain experimental and opt-in.
CAPABILITY_MATRIX = {
    "headless": {
        "streaming_events": True,
        "session_resume": True,
        "session_load_existing": False,
        "approval_roundtrip": False,
        "question_roundtrip": False,
        "verified": True,
        "enabled_by_default": True,
    },
    "acp": {
        "streaming_events": True,
        "session_resume": True,
        "session_load_existing": False,
        "approval_roundtrip": True,
        "question_roundtrip": False,
        "verified": False,
        "enabled_by_default": False,
    },
    "native": {
        "streaming_events": True,
        "session_resume": True,
        "session_load_existing": True,
        "approval_roundtrip": True,
        "question_roundtrip": True,
        "verified": False,
        "enabled_by_default": False,
    },
}

# Safe preference order for automatic selection; verified/default first.
DEFAULT_BACKEND_ORDER = ("headless", "acp", "native")

# MIT no-duplicate-replay policy from dsh-mcp-bridge (dsh-mcp-stdio.mjs).
# Only read-only / idempotent query methods may be repeated; writes, sends and
# approvals are deliberately absent.
REPLAY_SAFE_METHODS = frozenset({
    "ping",
    "tools/list",
    "resources/list",
    "resources/templates/list",
    "resources/read",
    "prompts/list",
    "list_sessions",
    "get_session",
    "read_events",
    "list_pending_interactions",
    "list_models",
    "list_plugins",
    "list_skills",
    "get_task",
    "jobs",
    "doctor",
    "capabilities",
})

# Failure codes that prove the request never reached the endpoint.
NOT_DELIVERED_CODES = frozenset({
    "ECONNREFUSED",
    "ENOTFOUND",
    "EHOSTUNREACH",
    "ENETUNREACH",
    "EAI_AGAIN",
})

# The upstream bridge uses -32002 for "may have run, reply lost". It is ambiguous
# rather than provably undelivered, so it is kept out of NOT_DELIVERED_CODES and a
# side-effecting method is never auto-replayed on it.
AMBIGUOUS_OUTCOME_CODES = frozenset({-32002, "-32002"})

MAX_REPLAY_ATTEMPTS = 2

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _result(requested, *, ok, backend=None, reason="ok", candidate=None, missing=(),
            detail="", experimental=False):
    return {
        "ok": ok,
        "requested": requested,
        "backend": backend,
        "reason": reason,
        "candidate": candidate,
        "missing": list(missing),
        "detail": detail,
        "experimental": bool(experimental),
    }


def _effective_matrix(capabilities=None):
    matrix = {name: dict(caps) for name, caps in CAPABILITY_MATRIX.items()}
    if capabilities:
        for name, caps in dict(capabilities).items():
            if name in matrix and isinstance(caps, dict):
                matrix[name].update(caps)
    return matrix


def _is_available(name, *, acp_available, native_available):
    if name == "headless":
        return True
    if name == "acp":
        return bool(acp_available)
    if name == "native":
        return bool(native_available)
    return False


def _missing_capabilities(caps, *, needs_approval, needs_question, needs_load_existing):
    missing = []
    if needs_approval and not caps.get("approval_roundtrip"):
        missing.append("approval_roundtrip")
    if needs_question and not caps.get("question_roundtrip"):
        missing.append("question_roundtrip")
    if needs_load_existing and not caps.get("session_load_existing"):
        missing.append("session_load_existing")
    return missing


def select_backend(requested="auto", *, capabilities=None, needs_approval=False,
                   needs_question=False, needs_load_existing=False,
                   native_available=False, acp_available=False,
                   allow_unverified=False):
    """Choose an execution backend before dispatch, never downgrading silently.

    Explicit requests for an unavailable, unverified or incapable backend fail with
    a named reason. `auto` only picks from available, capable, verified backends; an
    unverified backend that would satisfy the request yields `needs_opt_in`.
    `allow_unverified=True` only enables an explicitly requested experimental backend
    and marks the result `experimental=True`; it never affects `auto`.
    """
    matrix = _effective_matrix(capabilities)
    needs = dict(needs_approval=needs_approval, needs_question=needs_question,
                 needs_load_existing=needs_load_existing)
    raw = "auto" if requested is None else str(requested).strip().lower()
    if raw == "":
        raw = "auto"

    if raw != "auto":
        if raw not in matrix:
            return _result(requested, ok=False, reason="unknown_backend",
                           detail="unknown backend %r" % (raw,))
        if not _is_available(raw, acp_available=acp_available,
                             native_available=native_available):
            return _result(requested, ok=False, reason="backend_unavailable",
                           detail="backend %s is not available on this host" % raw)
        missing = _missing_capabilities(matrix[raw], **needs)
        if missing:
            return _result(requested, ok=False, reason="capability_missing", missing=missing,
                           detail="backend %s lacks %s" % (raw, ", ".join(missing)))
        if not matrix[raw].get("verified"):
            if not allow_unverified:
                return _result(requested, ok=False, reason="backend_unverified",
                               detail="backend %s is experimental and requires explicit opt-in" % raw)
            return _result(requested, ok=True, backend=raw, experimental=True,
                           detail="explicit unverified backend %s enabled with allow_unverified" % raw)
        return _result(requested, ok=True, backend=raw,
                       detail="explicit backend %s selected" % raw)

    unverified_candidate = None
    for name in DEFAULT_BACKEND_ORDER:
        caps = matrix.get(name)
        if not caps:
            continue
        if not _is_available(name, acp_available=acp_available,
                             native_available=native_available):
            continue
        if _missing_capabilities(caps, **needs):
            continue
        if not caps.get("verified"):
            if unverified_candidate is None:
                unverified_candidate = name
            continue
        return _result(requested, ok=True, backend=name,
                       detail="auto selected verified backend %s" % name)

    if unverified_candidate is not None:
        return _result(requested, ok=False, reason="needs_opt_in",
                       candidate=unverified_candidate,
                       detail="only unverified backend %s can satisfy the request; opt in explicitly"
                       % unverified_candidate)

    missing = _missing_capabilities(matrix["headless"], **needs)
    return _result(requested, ok=False, reason="capability_missing", missing=missing,
                   detail="no available backend satisfies the request")


def is_replay_safe(method):
    """Return whether repeating this method cannot duplicate a side effect."""
    return str(method or "") in REPLAY_SAFE_METHODS


def is_not_delivered(error_code):
    """Return whether an error code proves the request never reached the endpoint."""
    if error_code is None:
        return False
    try:
        code = str(error_code)
    except Exception:
        return False
    if code in AMBIGUOUS_OUTCOME_CODES or code in NOT_DELIVERED_CODES:
        return code in NOT_DELIVERED_CODES
    return False


def classify_replay(method, *, delivered=False, error_code=None, attempt=0):
    """Classify a failed dispatch without ever duplicating a side effect.

    Returns `retry_pre_dispatch` (provably never sent), `retry_read_safe` (read-only
    method), `stop_replay_limit` (attempt budget exhausted) or `pending_reconcile`
    (delivered or ambiguous outcome for a side-effecting method; never auto-replayed).
    """
    try:
        attempts = max(0, int(attempt))
    except (TypeError, ValueError):
        attempts = 0
    code = None if error_code is None else str(error_code)
    ambiguous = code in AMBIGUOUS_OUTCOME_CODES
    pre_dispatch = (not delivered) and (not ambiguous) and code in NOT_DELIVERED_CODES
    if pre_dispatch:
        return "retry_pre_dispatch" if attempts < MAX_REPLAY_ATTEMPTS else "stop_replay_limit"
    if is_replay_safe(method):
        return "retry_read_safe" if attempts < MAX_REPLAY_ATTEMPTS else "stop_replay_limit"
    return "pending_reconcile"


def _split_host_port(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ch in text for ch in "/\\?#@ \t\r\n"):
        return None
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            return None
        host = text[1:end]
        rest = text[end + 1:]
        if rest and not rest.startswith(":"):
            return None
        port = rest[1:] if rest else None
    elif text.count(":") > 1:
        host, port = text, None
    elif ":" in text:
        host, port = text.split(":", 1)
    else:
        host, port = text, None
    if port is not None:
        if not port.isdigit():
            return None
        number = int(port)
        if not 1 <= number <= 65535:
            return None
    return host.lower(), port


_DEFAULT_PORTS = {"http": 80, "https": 443}


def verify_loopback_origin(host, origin=""):
    """Check a Host header (and optional Origin) against the loopback whitelist.

    When an Origin is present its scheme-default-normalized (hostname, port) must
    exactly match the Host header so a different local port or hostname is rejected.
    """
    parsed = _split_host_port(host)
    if parsed is None or parsed[0] not in LOOPBACK_HOSTS:
        return False
    if origin:
        if not isinstance(origin, str):
            return False
        text = origin.strip()
        if not text or text.lower() == "null":
            return False
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return False
        if parts.username or parts.password:
            return False
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return False
        if not parts.netloc:
            return False
        origin_host = _split_host_port(parts.netloc)
        if origin_host is None or origin_host[0] not in LOOPBACK_HOSTS:
            return False
        if origin_host[0] != parsed[0]:
            return False
        origin_port = int(origin_host[1]) if origin_host[1] is not None else _DEFAULT_PORTS[scheme]
        host_port = int(parsed[1]) if parsed[1] is not None else _DEFAULT_PORTS[scheme]
        if host_port != origin_port:
            return False
    return True


def constant_time_token_eq(provided, expected):
    """Compare bridge tokens without leaking timing; empty tokens never match."""
    if not isinstance(provided, str) or not isinstance(expected, str):
        return False
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
