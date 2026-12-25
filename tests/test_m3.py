from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from ops import release


class Candidate(unittest.TestCase):
    def test_public_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release.stage(release.ROOT,root)
            files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
            self.assertEqual(files,set(release.FILES))
            product_tests={p.relative_to(release.ROOT).as_posix() for p in (release.ROOT/"tests").glob("test_*.py")
                           if p.name!="test_workspace.py"}
            self.assertFalse(product_tests-files)
            self.assertNotIn("docs/state/HANDOFF.md",files)
            self.assertIn(".github/workflows/windows.yml",files)
            self.assertFalse(any(n.startswith((".agents/",".git/","third_party/","docs/archive/")) for n in files))

    def test_reject_private_material(self):
        for payload in ["sk-"+"z"*30, "C:"+"\\Users\\"+"sample", "-----BEGIN "+"PRIVATE KEY-----"]:
            with self.assertRaises(ValueError):
                release.review("sample",payload.encode())

    def test_wheel_rejects_extra(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"bad.whl"
            with ZipFile(path,"w") as z:
                for module in release.MODULES:
                    z.writestr("dsh_mcp/"+module+".py","")
                z.writestr("session.sqlite","")
            with self.assertRaises(ValueError):
                release.check_wheel(path)

