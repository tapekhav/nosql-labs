import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "lab1" / "lab.sh"
OPERATIONS = (
    "help", "status", "start", "stop", "restart", "seed", "roles",
    "backup", "restore-demo", "load", "verify",
)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(CLI.is_file(), f"CLI ещё не реализован: {CLI}")

    def run_cli(self, *arguments):
        return subprocess.run(
            ["bash", str(CLI), *arguments],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
            check=False,
        )

    def test_help_lists_all_operations(self):
        result = self.run_cli("help")
        self.assertEqual(result.returncode, 0, result.stdout)
        for operation in OPERATIONS:
            with self.subTest(operation=operation):
                self.assertRegex(result.stdout, rf"\b{operation}\b")

    def test_unknown_operation_is_rejected(self):
        result = self.run_cli("unknown-operation")
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_extra_arguments_are_rejected(self):
        cases = [(operation, "unexpected") for operation in OPERATIONS
                 if operation not in ("backup", "restore-demo", "load")]
        with tempfile.TemporaryDirectory(prefix="lab1-cli-") as directory:
            cases += [
                ("backup", "one", "unexpected"),
                ("backup", "all", "unexpected"),
                ("restore-demo", directory, "unexpected"),
                ("load", "1", "unexpected"),
            ]
            for arguments in cases:
                with self.subTest(arguments=arguments):
                    result = self.run_cli(*arguments)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertRegex(result.stdout.lower(), r"usage|arguments?|аргумент")

    def test_invalid_backup_target_explains_allowed_targets(self):
        result = self.run_cli("backup", "invalid")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout, r"\bone\b")
        self.assertRegex(result.stdout, r"\ball\b")

    def test_invalid_load_duration_explains_valid_range(self):
        for seconds in ("0", "-1", "nope", "3601"):
            with self.subTest(seconds=seconds):
                result = self.run_cli("load", seconds)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertRegex(result.stdout, r"\b1\b")
                self.assertRegex(result.stdout, r"\b3600\b")

    def test_nonexistent_restore_source_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="lab1-cli-") as directory:
            missing = Path(directory) / "missing-backup"
            result = self.run_cli("restore-demo", str(missing))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(str(missing), result.stdout)
        self.assertRegex(
            result.stdout.lower(),
            r"not found|does not exist|missing|nonexistent|не найден|не существ|отсутств",
        )


if __name__ == "__main__":
    unittest.main()
