"""Offline-friendly GitHub release checks with an independent local cache.

The cache lives in its own JSON file (never inside mcp-runtime-config.json) so
the runtime configuration validator and policy are never touched.
"""
from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time
from urllib import error as urlerror
from urllib import request as urlrequest

CACHE_FILENAME = "update-check-cache.json"
DEFAULT_REPO = "xfx262866551/dsh-mcp"
DEFAULT_TTL = 6 * 3600
TIMEOUT = 5.0
MAX_CHANGELOG = 600
RELEASE_URL = "https://github.com/xfx262866551/dsh-mcp/releases"
WARNING = (
    "升级前请先结束所有在途任务；Windows 文件锁可能阻止替换正在使用的文件；"
    "升级完成后请重启桥接与客户端。"
)

_VERSION_RE = re.compile(
    r"^[vV]?(\d+)\.(\d+)\.(\d+)"
    r"(?:[-._]?(dev|a|alpha|b|beta|rc|c|pre|preview|post)[-._]?(\d*))?"
    r"(?:\+.*)?$",
    re.IGNORECASE,
)
_PRE_RANK = {
    "dev": 0,
    "a": 1,
    "alpha": 1,
    "b": 2,
    "beta": 2,
    "rc": 3,
    "c": 3,
    "pre": 3,
    "preview": 3,
}


class _RateLimited(Exception):
    pass


class _FetchError(Exception):
    pass


def parse_version(text):
    """Parse a PEP 440 / semver-like version without third-party dependencies.

    Returns a comparable tuple. Pre-releases sort before the matching final
    release; post-releases sort after it.
    """
    if not isinstance(text, str):
        raise ValueError("version must be a string")
    raw = text.strip()
    match = _VERSION_RE.fullmatch(raw)
    if not match:
        raise ValueError("invalid version: " + raw[:40])
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    stage = (match.group(4) or "").lower()
    number = int(match.group(5) or 0)
    if not stage:
        return (major, minor, patch, 1, 0, 0)
    if stage == "post":
        return (major, minor, patch, 2, 0, number)
    return (major, minor, patch, 0, _PRE_RANK[stage], number)


def _normalize_tag(tag):
    value = str(tag or "").strip()
    if len(value) > 1 and value[0] in "vV" and value[1].isdigit():
        return value[1:]
    return value


def default_cache_path(home=None, *, environ=None):
    env = os.environ if environ is None else environ
    base = Path(home) if home is not None else Path(env.get("DSH_HOME") or (Path.home() / ".dsh"))
    return base / "mcp-bridge-dev" / CACHE_FILENAME


def _truncate_changelog(text):
    value = str(text or "").strip()
    if len(value) <= MAX_CHANGELOG:
        return value
    return value[:max(0, MAX_CHANGELOG - 1)].rstrip() + "…"


def _load_cache(cache_path):
    if cache_path is None:
        return None
    path = Path(cache_path)
    try:
        if not path.is_file() or path.stat().st_size > 65536:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, RuntimeError):
        return None
    if not isinstance(data, dict):
        return None
    checked = data.get("checked_at")
    latest = data.get("latest_version")
    if type(checked) not in (int, float) or not isinstance(latest, str):
        return None
    try:
        parse_version(latest)
    except ValueError:
        return None
    return data


def _write_cache(cache_path, data):
    if cache_path is None:
        return
    path = Path(cache_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".update-check-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _version_context():
    try:
        from . import version_info
        info = version_info.collect_version_info()
        if isinstance(info, dict):
            return info
    except Exception:
        pass
    return {
        "install_mode": "source",
        "upgrade_command": "git pull; python -m pip install -U -e .",
        "release_url": RELEASE_URL,
    }


def _base_result(current_version, info):
    return {
        "status": "error",
        "current_version": current_version,
        "latest_version": None,
        "is_prerelease": False,
        "published_at": "",
        "release_url": str(info.get("release_url") or RELEASE_URL),
        "changelog_summary": "",
        "install_mode": str(info.get("install_mode") or "source"),
        "upgrade_command": str(info.get("upgrade_command") or ""),
        "checked_at": 0,
        "cached": False,
        "warning": WARNING,
        "message": "",
    }


def _compare_status(current_version, latest_version):
    try:
        return "update_available" if parse_version(latest_version) > parse_version(current_version) else "up_to_date"
    except ValueError:
        return "error"


def _result_from_cache(cache, current_version, info, *, cached=True, extra_warning=""):
    result = _base_result(current_version, info)
    result.update(
        latest_version=cache.get("latest_version"),
        is_prerelease=bool(cache.get("is_prerelease")),
        published_at=str(cache.get("published_at") or ""),
        release_url=str(cache.get("release_url") or result["release_url"]),
        changelog_summary=_truncate_changelog(cache.get("changelog_summary") or ""),
        checked_at=float(cache.get("checked_at") or 0),
        cached=bool(cached),
    )
    status = _compare_status(current_version, result["latest_version"])
    result["status"] = status
    if status == "error":
        result["message"] = "无法比较当前版本与缓存版本。"
    if extra_warning:
        result["warning"] = WARNING + " " + extra_warning
    return result


def _invoke_fetcher(fetcher, url, timeout):
    try:
        signature = inspect.signature(fetcher)
    except (TypeError, ValueError):
        return fetcher(url)
    parameters = list(signature.parameters.values())
    has_kwargs = any(p.kind == p.VAR_KEYWORD for p in parameters)
    has_timeout = "timeout" in signature.parameters
    positional = [p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    if has_kwargs or has_timeout:
        return fetcher(url, timeout=timeout)
    if len(positional) >= 2:
        return fetcher(url, timeout)
    return fetcher(url)


def _decode_payload(data):
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data).decode("utf-8")
    if isinstance(data, str):
        data = json.loads(data)
    if hasattr(data, "read") and not isinstance(data, (bytes, bytearray, str, list, dict)):
        return _decode_payload(data.read())
    if isinstance(data, tuple) and len(data) == 2 and isinstance(data[0], int):
        status, body = data
        if status in (403, 429):
            raise _RateLimited("GitHub API rate limited")
        if status >= 400:
            raise _FetchError("GitHub API returned HTTP " + str(status))
        return _decode_payload(body)
    if isinstance(data, dict):
        if isinstance(data.get("message"), str) and "rate limit" in data["message"].lower():
            raise _RateLimited(data["message"])
        if isinstance(data.get("releases"), list):
            return data["releases"]
        if "tag_name" in data:
            return [data]
        raise _FetchError("Unexpected GitHub release response")
    if isinstance(data, list):
        return data
    raise _FetchError("Unexpected GitHub release response")


def _network_fetch(url, timeout=TIMEOUT):
    from . import __version__
    req = urlrequest.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "dsh-mcp/" + str(__version__),
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlrequest.urlopen(req, timeout=timeout) as response:
        raw = response.read(1024 * 1024)
    return json.loads(raw.decode("utf-8"))


def _exception_status(exc):
    if isinstance(exc, _RateLimited):
        return "rate_limited", "GitHub API 已限流，请稍后再试；其他本地功能不受影响。"
    if isinstance(exc, urlerror.HTTPError):
        if exc.code in (403, 429):
            return "rate_limited", "GitHub API 已限流（HTTP " + str(exc.code) + "），请稍后再试；其他本地功能不受影响。"
        return "error", "GitHub API 返回 HTTP " + str(exc.code) + "。"
    code = getattr(exc, "code", None) or getattr(exc, "status", None)
    if code in (403, 429):
        return "rate_limited", "GitHub API 已限流，请稍后再试；其他本地功能不受影响。"
    text = str(exc).lower()
    if "rate limit" in text or "too many requests" in text:
        return "rate_limited", "GitHub API 已限流，请稍后再试；其他本地功能不受影响。"
    if isinstance(exc, (urlerror.URLError, TimeoutError, socket.timeout, ConnectionError, OSError)):
        return "offline", "无法连接 GitHub（离线或超时）；其他本地功能不受影响。"
    return "error", "检查更新失败（error），请稍后重试；其他本地功能不受影响。"


def read_update_cache(current_version=None, cache_path=None, repo=DEFAULT_REPO,
                      include_prerelease=True):
    """Read only the local cache; never performs network I/O."""
    if current_version is None:
        from . import __version__
        current_version = __version__
    info = _version_context()
    if cache_path is None:
        cache_path = default_cache_path()
    cache = _load_cache(cache_path)
    if not cache or cache.get("repo") not in (None, repo):
        result = _base_result(current_version, info)
        result["status"] = "offline"
        result["checked_at"] = 0
        result["message"] = "尚未缓存更新检查结果。"
        return result
    if not include_prerelease and cache.get("is_prerelease"):
        result = _base_result(current_version, info)
        result["status"] = "offline"
        result["message"] = "缓存只包含预发布版本，请重新检查更新。"
        return result
    return _result_from_cache(cache, current_version, info, cached=True,
                              extra_warning="当前显示本地缓存结果。")


def check_for_updates(current_version, cache_path=None, repo=DEFAULT_REPO,
                      include_prerelease=True, force=False, fetcher=None, ttl=None):
    """Check GitHub Releases and update the independent cache.

    Network failures, rate limits and timeouts degrade gracefully and return a
    readable status instead of raising. Inject a fetcher(url[, timeout]) for
    zero-network unit tests.
    """
    if current_version is None:
        from . import __version__
        current_version = __version__
    current_version = str(current_version)
    if cache_path is None:
        cache_path = default_cache_path()
    ttl = DEFAULT_TTL if ttl is None else ttl
    info = _version_context()
    now = time.time()
    cache = _load_cache(cache_path)
    same_repo = bool(cache) and cache.get("repo") in (None, repo)
    same_channel = bool(cache) and (include_prerelease or not cache.get("is_prerelease"))
    if not force and same_repo and same_channel:
        age = now - float(cache.get("checked_at") or 0)
        if 0 <= age < ttl:
            return _result_from_cache(cache, current_version, info, cached=True)

    url = "https://api.github.com/repos/" + str(repo) + "/releases?per_page=10"
    try:
        if fetcher is None:
            raw = _network_fetch(url, TIMEOUT)
        else:
            raw = _invoke_fetcher(fetcher, url, TIMEOUT)
        releases = _decode_payload(raw)
        candidates = []
        for release in releases:
            if not isinstance(release, dict) or release.get("draft"):
                continue
            tag = release.get("tag_name") or release.get("name")
            if not isinstance(tag, str) or not tag.strip():
                continue
            normalized = _normalize_tag(tag)
            try:
                parsed = parse_version(normalized)
            except ValueError:
                continue
            prerelease = bool(release.get("prerelease")) or parsed[3] == 0
            if not include_prerelease and prerelease:
                continue
            candidates.append((parsed, release, tag, normalized, prerelease))
        if not candidates:
            raise _FetchError("No comparable GitHub releases found")
        parsed, release, tag, normalized, prerelease = max(candidates, key=lambda item: item[0])
        checked_at = time.time()
        changelog = _truncate_changelog(release.get("body") or "")
        release_url = release.get("html_url")
        if not isinstance(release_url, str) or not release_url.startswith("https://github.com/"):
            release_url = str(info.get("release_url") or RELEASE_URL)
        cache_data = {
            "repo": repo,
            "include_prerelease": bool(include_prerelease),
            "checked_at": checked_at,
            "latest_version": normalized,
            "latest_tag": str(tag),
            "is_prerelease": bool(prerelease),
            "published_at": str(release.get("published_at") or release.get("created_at") or ""),
            "release_url": release_url,
            "changelog_summary": changelog,
        }
        result = _base_result(current_version, info)
        result.update(
            status=_compare_status(current_version, normalized),
            latest_version=normalized,
            is_prerelease=bool(prerelease),
            published_at=cache_data["published_at"],
            release_url=release_url,
            changelog_summary=changelog,
            checked_at=checked_at,
            cached=False,
        )
        try:
            _write_cache(cache_path, cache_data)
        except OSError:
            pass
        return result
    except Exception as exc:
        status, message = _exception_status(exc)
        old = cache if same_repo else None
        if old:
            result = _result_from_cache(
                old, current_version, info, cached=True,
                extra_warning="当前显示上次缓存结果（" + str(int(float(old.get("checked_at") or 0))) + "）。",
            )
            result["status"] = status
            result["message"] = message
            result["warning"] = WARNING + " 显示上次缓存结果（" + str(int(float(old.get("checked_at") or 0))) + "）。"
            return result
        result = _base_result(current_version, info)
        result.update(status=status, checked_at=time.time(), message=message)
        return result
