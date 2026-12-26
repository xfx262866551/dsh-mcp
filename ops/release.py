"""Build a reviewable Windows candidate from explicitly approved paths only."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
MODULES = """__init__ __main__ acp backends capabilities codex_worker context dashboard dashboard_ui delegation events history
interactions panel panel_ui discovery execution policy pricing runtime_config scheduler
scope server sessions transport verification worktrees repair version_info updates ui_shared job_helpers""".split()
FILES = """README.md README.en.md CHANGELOG.md LICENSE CONTRIBUTING.md SECURITY.md pyproject.toml .gitignore
.github/workflows/windows.yml examples/mcp-bridge-policy.json examples/mcp-prices.json
examples/stdio.json docs/reports/m21.md docs/reports/m22.md docs/reports/m3.md docs/reports/m4.md docs/reports/m5.md examples/worktree-policy.json examples/repair-policy.json docs/reports/m6.md examples/context-policy.json docs/reports/m7.md docs/reports/m8.md docs/reports/m9.md docs/reports/m95.md docs/reports/m10.md docs/reports/m15-feasibility.md docs/reports/m15-acceptance.md
plugins/antigravity/serve.py plugins/antigravity/context.py plugins/antigravity/hooks.json
plugins/antigravity/plugin.json plugins/antigravity/skills/dsh-delegate/SKILL.md""".split()
FILES += [f"dsh_mcp/{name}.py" for name in MODULES]
FILES += [f"ops/{name}.py" for name in
          "m0_package m0_probe m0_local m1_local m21_trial m22_trial m4_compare m5_trial m6_trial m7_trial m10_trial release installed_smoke".split()]
FILES += ["ops/install.ps1", "ops/upgrade.ps1"]
FILES += [f"tests/test_{name}.py" for name in "bridge discovery m0 m1 m2 m22 m22_ux m3 m4 m5 m6 m65 m7 m8 m9 m10 m11 m14 m15_budget m15_events m15_interactions m15_backends m15_recovery m16_core m16_ui m16_wiring history m18 m19 m20_codex_config m21 m23_refactor m24_cross m26_codex_parity".split()]
PRIVATE = re.compile(r"(?i)(?:[a-z]:[\\/]+users[\\/]+(?!public)|-----BEGIN [A-Z ]*PRIVATE KEY|"
                     r"(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{20,}|"
                     r"(?:api[_-]?key|password|token)[\"']?\s*[:=]\s*[\"'][a-z0-9_\-./+]{24,})")


def review(name, data):
    if PRIVATE.search(data.decode("utf-8-sig")):
        raise ValueError("Review sensitive content in "+name)


def stage(root, destination):
    for name in FILES:
        path = root/name
        if path.resolve(strict=True) != path.absolute() or path.is_symlink():
            raise ValueError("Linked input: "+name)
        data = path.read_bytes()
        review(name,data)
        target = destination/name
        target.parent.mkdir(exist_ok=True,parents=True)
        target.write_bytes(data)


def check_wheel(wheel):
    with ZipFile(wheel) as z:
        names = z.namelist()
        packages = {f"dsh_mcp/{name}.py" for name in MODULES}
        if len(set(names))!=len(names) or not packages.issubset(names):
            raise ValueError("Incomplete or duplicate wheel contents")
        for name in names:
            if name not in packages and not re.fullmatch(
                r"dsh_mcp-[\w.]+\.dist-info/(METADATA|WHEEL|entry_points.txt|top_level.txt|RECORD|licenses/LICENSE)",name):
                raise ValueError("Unexpected wheel member "+name)
            review(name,z.read(name))


def build(out):
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/"source"
        source.mkdir()
        stage(ROOT,source)
        archive = Path(tmp)/"dsh-mcp-source.zip"
        with ZipFile(archive,"w",ZIP_DEFLATED) as z:
            for name in sorted(FILES):
                z.write(source/name,name)
        base = [sys.executable,"-m","pip","wheel","--no-deps"]
        try:
            subprocess.run(base+["--no-build-isolation","--no-index","--no-cache-dir","-w",tmp,"."],
                           cwd=source,check=True)
        except subprocess.CalledProcessError:
            # Fall back to an isolated build so unrelated global packages cannot block packaging.
            subprocess.run(base+["--no-cache-dir","-w",tmp,"."],cwd=source,check=True)
        wheel, = Path(tmp).glob("*.whl")
        check_wheel(wheel)
        out.mkdir(parents=True,exist_ok=False)
        lines = []
        for file in (wheel,archive):
            shutil.copyfile(file,out/file.name)
            lines.append(sha256(file.read_bytes()).hexdigest()+"  "+file.name)
        (out/"SHA256SUMS.txt").write_text("\n".join(lines)+"\n",encoding="ascii")
        print("Candidate checked",len(FILES),"source files",wheel.name)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination",type=Path)
    build(parser.parse_args().destination.resolve())
