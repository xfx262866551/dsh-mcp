"""Static, bounded inventory. Nothing here imports or evaluates a plugin."""
from collections import Counter
import hashlib
from itertools import islice
import json
from pathlib import Path
import re
import time

import yaml

from .discovery import local, valid
from .policy import Denied, scrub

LABEL = re.compile(r"(?:@[a-zA-Z0-9_-]+/)?[\w][\w.+-]{0,100}(?:/[\w][\w.+-]{0,80})?")
VERSION = re.compile(r"\d+\.\d+\.\d+[-.a-zA-Z0-9+]*")
INVENTORY_ONLY = {"@deepseek-ai/dsh-mcp-client", "@deepseek-ai/cordis-plugin-include",
                  "@deepseek-ai/cordis-plugin-group"}
BAD = (ValueError, TypeError, OSError, RuntimeError, yaml.YAMLError, AttributeError)
YAML11_BOOL_KEYS = frozenset(("y", "yes", "n", "no", "on", "off", "true", "false"))


def label(value):
    return isinstance(value, str) and LABEL.fullmatch(value) and scrub(value) == value


def read(path, limit=524288):
    if not local(path):
        raise ValueError
    if not path.exists():
        return b""
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError
    return path.read_bytes()


def children(path, count=64):
    if not valid(path, True):
        return []
    return list(islice(path.iterdir(), count))


def mapping(pairs):
    result = {}
    for key,value in pairs:
        if key in result or key == "<<":
            raise ValueError
        result[key] = value
    return result


def yaml_key(loader, node, deep=False):
    """Keep YAML 1.1 boolean-like mapping keys as their original literal strings."""
    if (isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:bool"
            and node.value.lower() in YAML11_BOOL_KEYS):
        return node.value
    return loader.construct_object(node, deep=deep)


class StaticLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return mapping((yaml_key(self, key, True), self.construct_object(value, deep=True))
                       for key, value in node.value)


def entries(raw):
    if not raw:
        return []
    if any(isinstance(t,(yaml.tokens.AliasToken,yaml.tokens.AnchorToken,yaml.tokens.TagToken))
           for t in yaml.scan(raw)):
        raise ValueError
    data = yaml.load(raw,Loader=StaticLoader)
    if data is None:
        return []
    if not isinstance(data,list) or len(data)>512:
        raise ValueError
    flat = []
    for item in data:
        if not isinstance(item,dict):
            raise ValueError
        batch = item.get("insert",[item])
        if not isinstance(batch,list) or not all(isinstance(x,dict) for x in batch):
            raise ValueError
        flat.extend(batch)
    if len(flat)>512:
        raise ValueError
    return flat


def installed(base, name):
    pkg = base/"node_modules"/name
    manifest = read(pkg/"package.json")
    if not manifest:
        return None, None
    data = json.loads(manifest,object_pairs_hook=mapping)
    version = data.get("version")
    if data.get("name") != name or not isinstance(version,str) or not VERSION.fullmatch(version):
        raise ValueError
    main = data.get("main","index.js")
    if not isinstance(main,str) or Path(main).is_absolute() or not (pkg/main).is_relative_to(pkg):
        raise ValueError
    script = read(pkg/main, 8388608)
    if not script:
        return version, None
    return version, hashlib.sha256(manifest+b"\0"+script).hexdigest()


def record(kind,name,source,**extra):
    return dict(dict(kind=kind,name=name,source=source,installed=None,enabled=None,
                     compatible=None,authorized=False,verified=None,reason="inventory_only"),**extra)


def validate_options(value):
    if isinstance(value,dict):
        for k,v in value.items():
            if not isinstance(k,str) or re.search(r"(api[-_]?key|password|secret|token|credential|authorization)$",k,re.I):
                raise ValueError
            validate_options(v)
    elif isinstance(value,list):
        for item in value:
            validate_options(item)
    elif isinstance(value,str) and scrub(value)!=value:
        raise ValueError


def profile_rows(base, policy):
    source = base.name
    rows = []
    raw = read(base/"cordis.patch.yml")
    root = read(base/"cordis.yml")
    parsed = entries(root)+entries(raw)
    manifests = read(base/"package.json")
    dependencies = json.loads(manifests or b"{}",object_pairs_hook=mapping).get("dependencies",{})
    if not isinstance(dependencies,dict):
        raise ValueError
    declarations = {}
    revisions = []
    for item in parsed:
        if source == "headless" and item.get("config"):
            validate_options(item["config"])
        if "insert" in item or "children" in item or "group" in item:
            raise ValueError
        name = item.get("name")
        key = item.get("id")
        cfg = item.get("config") or {}
        if not isinstance(cfg,dict):
            raise ValueError
        if key=="llm-pi-ai":
            for provider, info in (cfg.get("providers") or {}).items():
                if label(provider):
                    rows.append(record("provider",provider,source))
                    for model in (info.get("models") or [])[:128]:
                        if label(model.get("id")):
                            rows.append(record("model",model["id"],source,provider=provider))
        if key=="agent-preset" or name=="@deepseek-ai/dsh-agent-preset":
            alias = cfg.get("name",key)
            if label(alias):
                rows.append(record("agent",alias,source))
        if name=="@deepseek-ai/dsh-mcp-client":
            alias = cfg.get("serverName",key)
            signature = json.dumps([cfg.get("command"),cfg.get("args")]).lower()
            if label(alias) and alias.lower() not in ("dsh","dsh-mcp","dsh_mcp") and not any(
                    token in signature for token in ("dsh_mcp","dsh-mcp","dsh-delegate","serve.py")):
                rows.append(record("mcp",alias,source))
        if name:
            if not label(name) or not label(key) or key in declarations:
                raise ValueError
            declarations[key] = dict(item)
        elif "name" in item:
            raise ValueError
        elif key in declarations:
            declarations[key].update(item)
    for item in declarations.values():
        name = item["name"]
        disabled = item.get("disabled",False)
        if type(disabled) is not bool:
            raise ValueError
        version, fingerprint = installed(base,name)
        headless = source=="headless"
        authorized = bool(headless and name not in INVENTORY_ONLY and version and f"{name}@{version}" in policy.native
                          and policy.maximum=="danger-full-access")
        reason = ("different_profile" if not headless else "disabled" if disabled else
                  "inventory_only" if name in INVENTORY_ONLY else
                  "unresolved_package" if not fingerprint else "policy_denied" if not authorized
                  else "requires_runtime_evidence")
        rows.append(record("plugin",name,source,version=version,installed=True if fingerprint else None,
                           enabled=not disabled,authorized=authorized,reason=reason))
        revisions.append((name,fingerprint))
    known = {item["name"] for item in declarations.values()}
    for name in list(dependencies)[:256]:
        if label(name) and name not in known:
            rows.append(record("plugin",name,source,reason="dependency_only"))
    digest = hashlib.sha256(raw+b"\0"+json.dumps(entries(root),sort_keys=True).encode()
                            +json.dumps(dependencies,sort_keys=True).encode()+json.dumps(revisions).encode()).hexdigest()
    return rows, digest if parsed or dependencies else ""


def inventory(home, policy, cwd=None, *, user=None, evidence=None, tag=''):
    rows, issues = [], []
    seen = set()
    profiles = home/"profiles"
    def skills(base,source):
        for child in children(base):
            if label(child.name) and valid(child/"SKILL.md"):
                rows.append(record("skill",child.name,source,installed=True))
    try:
        for base in [profiles/"headless", profiles/"desktop", *children(profiles,32)]:
            if not label(base.name) or not valid(base,True):
                continue
            if base.name in seen:
                continue
            seen.add(base.name)
            try:
                found,revision = profile_rows(base,policy)
                for item in found:
                    if (base.name=="headless" and item["kind"]=="plugin" and item["enabled"]
                            and item["authorized"] and evidence and (revision,item["name"]) in evidence):
                        item.update(verified=True,compatible=True,reason="plugin_startup_receipt",
                                    verified_at=evidence[revision,item["name"]])
                rows.extend(found)
                skills(base/"skills",base.name)
            except BAD:
                issues.append(base.name)
        skills(home/"skills","user")
        if user:
            skills(user/".agents/skills","user.agents")
        if cwd and policy.contains(cwd, tag) and valid(Path(cwd),True):
            for sub in (".agents",".dsh"):
                skills(Path(cwd)/sub/"skills","project"+sub)
    except BAD:
        issues.append("directory")
    unique = {}
    for row in rows:
        key = (row["source"],row["kind"],row["name"],row.get("provider"))
        if key in unique and row["kind"]=="plugin":
            row.update(reason="conflict",authorized=False)
        unique[key] = row
    counts = Counter((r["kind"],r["name"]) for r in unique.values())
    for row in unique.values():
        row["multiple_sources"] = counts[row["kind"],row["name"]]>1
    return dict(schema_version=1,backend="headless", checked_at=int(time.time()),issues=issues,
                items=list(unique.values())[:1024],truncated=len(unique)>1024)


def plan(home,policy,mode,required,optional):
    requested = list(required)+list(optional)
    if len(requested)>32 or not all(label(n) for n in requested) or len(set(requested))!=len(requested):
        raise Denied("Use distinct plugin package names")
    try:
        items, digest = profile_rows(home/"profiles/headless",policy)
    except BAD:
        raise Denied("Headless profile unreadable or unsupported. Check local configuration.") from None
    active = [x for x in items if x["kind"]=="plugin" and x["enabled"]]
    names = sorted(x["name"] for x in active)
    if set(required)-set(names):
        raise Denied("Required plugin absent or disabled in headless. Check dsh_list_plugins.")
    if active:
        if len(names)!=len(set(names)) or set(names)-set(requested):
            raise Denied("Conflicting or undeclared active headless plugins. Review the profile.")
        if mode!="danger-full-access" or any(not x["authorized"] or not x["installed"] for x in active):
            raise Denied("Native plugin requires trusted package, pinned version and full local authorization.")
    return dict(plugins=names,skipped=sorted(set(optional)-set(names)),
                revision=digest,backend="headless")
