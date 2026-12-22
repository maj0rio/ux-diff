import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from ux import plan
from uxdiff import pack


class ExportTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name in pack.SOURCE:
            (self.root / name).write_text("")
        (self.root / "ui").mkdir()
        (self.root / "ui/catalog.html").write_text("{{reports}}")
        (self.root / ".env").write_text("PRIVATE=1")
        self.enterContext(patch.object(pack, "ROOT", self.root))

    def test_source_only_without_runs(self):
        with ZipFile(pack.build([])) as archive:
            self.assertNotIn("UX-Diff/.env", archive.namelist())
            self.assertNotIn("UX-Diff/START.html", archive.namelist())
            self.assertIn("UX-Diff/ux.py", archive.namelist())

    def test_only_selected_reports_and_escaped_goal(self):
        cfg = json.loads(
            (Path(__file__).parents[1] / "scenarios/tracker.json").read_text()
        )
        cfg["goal"] = "<script>test</script>"
        for name in ["chosen", "other"]:
            root = self.root / "runs" / name
            plan(root, cfg, ["A"], ["compact"], 1)
            (root / "index.html").write_text("report")
        with ZipFile(pack.build(["chosen"])) as archive:
            html = archive.read("UX-Diff/START.html").decode()
            self.assertIn("&lt;script&gt;", html)
            self.assertIn("runs/chosen/index.html", html)
            self.assertFalse(any("runs/other/" in f for f in archive.namelist()))

    def test_invalid_export_path(self):
        with self.assertRaises(ValueError):
            pack.build(["../outside"])
