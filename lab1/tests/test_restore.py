"""Проверки до удаления: настоящие embedded Python и shell-ветка с безопасными заглушками IO."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = (ROOT / "lab1/lab.sh").read_text()
PROVISION = (ROOT / "lab1/provision.sh").read_text()


def embedded(source, argument):
    return re.search(r'python3 - "\$' + argument + r'" <<\'PY\'\n(.*?)\nPY', source, re.S)[1]


def fixture(root):
    directory = root / "backups/backup.test"
    directory.joinpath("dump/lab_catalog").mkdir(parents=True)
    directory.joinpath("dump/lab_catalog/books.bson").write_bytes(b"synthetic BSON fixture")
    directory.joinpath("books.json").write_text(json.dumps({"count": 1, "sha256": "a" * 64}))
    manifest = {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in directory.rglob("*") if p.is_file()}
    directory.joinpath("complete.json").write_text(json.dumps(manifest))
    return directory


class RestoreTests(unittest.TestCase):
    def run_python(self, source, directory):
        return subprocess.run([sys.executable, "-O", "-c", source, str(directory)],
                              capture_output=True, text=True, check=False)

    def test_optimized_python_keeps_backup_and_restore_guards(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            directory = fixture(root)
            guard = embedded(CLI, "source_path")
            self.assertEqual(self.run_python(guard, directory).returncode, 0)
            directory.joinpath("dump/lab_catalog/books.bson").write_bytes(b"changed")
            self.assertNotEqual(self.run_python(guard, directory).returncode, 0,
                                "Corrupt copy accepted with Python -O")
            directory.joinpath("dump/lab_catalog/books.bson").unlink()
            self.assertNotEqual(self.run_python(embedded(CLI, "directory"), directory).returncode, 0,
                                "Incomplete backup accepted with Python -O")

    def test_optimized_python_rejects_unsafe_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            path = root / "credentials.json"
            path.write_text(json.dumps({name: "a" * 64 for name in
                                       ("admin", "reader", "writer", "temporary", "monitor", "grafana")}))
            path.chmod(0o644)
            result = self.run_python(embedded(PROVISION, "RUNTIME"), root)
            self.assertNotEqual(result.returncode, 0, "Unsafe permissions accepted with Python -O")
            self.assertFalse(root.joinpath("exporter.conf").exists())
            path.write_text(json.dumps({name: "invalid" for name in
                                       ("admin", "reader", "writer", "temporary", "monitor", "grafana")}))
            source = embedded(PROVISION, "RUNTIME")
            format_guard = "from pathlib import Path\nimport json, sys\nroot = Path(sys.argv[1])\npath = root / 'credentials.json'\n"
            format_guard += source[source.index("data = json.loads(path.read_text())"):]
            self.assertNotEqual(self.run_python(format_guard, root).returncode, 0,
                                "Unsafe credential format accepted with Python -O")
            self.assertFalse(root.joinpath("exporter.conf").exists())

    def test_restore_rejects_stale_existing_books_before_drop(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            directory = fixture(root)
            body = CLI.split("  restore-demo)\n")[2].split("\n  verify)")[0]
            script = r'''
set -euo pipefail
RUNTIME=$1
STATE=$2
set -- "$RUNTIME/backups/backup.test"
fail() { printf '%s\n' "$*" >&2; exit 1; }
mongo() {
  case $1 in
    restore-state) printf '%s\n' "$STATE" ;;
    snapshot) cat "$RUNTIME/backups/backup.test/books.json" ;;
    drop-books) touch "$RUNTIME/drop-attempted" ;;
  esac
}
bsondump() { :; }
tool_config() { config=unused; }
mongorestore() { :; }
''' + body.rsplit(" ;;", 1)[0]
            states = [(' {"count":2,"sha256":"bbbb"}', False),
                      (directory.joinpath("books.json").read_text(), True), ("null", True)]
            for state, allowed in states:
                with self.subTest(state=state):
                    root.joinpath("drop-attempted").unlink(missing_ok=True)
                    result = subprocess.run(["bash", "-c", script, "restore-test", str(root), state],
                                            capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode == 0, allowed, result.stdout + result.stderr)
                    self.assertEqual(root.joinpath("drop-attempted").exists(), allowed)

    def test_drop_books_is_safe_when_collection_already_absent(self):
        source = (ROOT / "lab1/mongo.js").read_text()
        check = re.search(r"function check\([^\n]+\n.*?\n}", source, re.S)[0]
        action = source.split("case 'drop-books': {")[1].split("case 'load':")[0]
        script = check + r'''
const assert = require('node:assert/strict');
let drops = 0;
const admin = {getSiblingDB() {return {
  getCollectionNames() {return [];},
  books: {drop() {drops++; return false;}}
};}};
const print = () => {};
switch ('drop-books') {case 'drop-books': {
''' + action + "}\nassert.equal(drops, 0);\n"
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
