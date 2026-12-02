"""Run with: python3 -m unittest discover -s tests (from the skill directory)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import precheck  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)


class PrecheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        git(self.root, "init", "-q", "-b", "main")
        (self.root / "README.md").write_text("hi\n")
        (self.root / "package.json").write_text("{}\n")
        (self.root / "package-lock.json").write_text("{}\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "base")
        git(self.root, "checkout", "-q", "-b", "feature")

    def tearDown(self):
        self._tmp.cleanup()

    def test_classify(self):
        self.assertEqual(precheck.classify_file("src/app.go"), "source")
        self.assertEqual(precheck.classify_file("src/app_test.go"), "tests")
        self.assertEqual(precheck.classify_file("web/App.spec.tsx"), "tests")
        self.assertEqual(precheck.classify_file("docs/guide.md"), "docs")
        self.assertEqual(precheck.classify_file("ci.yml"), "config")

    def test_source_change_flags_and_dispatch(self):
        (self.root / "src").mkdir()
        (self.root / "src" / "auth.rs").write_text("fn main() {}\n" * 10)
        (self.root / "package.json").write_text('{"a": 1}\n')
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "change")
        result = precheck.examine(self.root, "main")
        flags = {f["id"] for f in result["flags"]}
        self.assertEqual(flags, {"source_without_tests", "manifest_without_lock"})
        agents = {a["name"] for a in result["dispatch"]["agents"]}
        self.assertIn("security-reviewer", agents)
        self.assertEqual(result["dispatch"]["size"], "small")
        json.dumps(result)

    def test_untracked_counts_and_docs_only(self):
        (self.root / "NOTES.md").write_text("a\nb\n")
        result = precheck.examine(self.root, "main")
        self.assertEqual(result["dispatch"]["change_type"], "docs-only")
        self.assertEqual(result["dispatch"]["changed_lines"], 2)
        self.assertEqual([a["name"] for a in result["dispatch"]["agents"]], ["documentation-reviewer"])

    def test_no_changes(self):
        self.assertEqual(precheck.examine(self.root, "main")["dispatch"]["change_type"], "none")

    def test_dash_base_refused(self):
        with self.assertRaises(precheck.PrecheckError):
            precheck.examine(self.root, "--output=x")


if __name__ == "__main__":
    unittest.main()
