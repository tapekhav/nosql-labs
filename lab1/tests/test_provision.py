"""Проверка установки пакетов без сети, root и изменений системы."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "lab1" / "install-packages.sh"


class ProvisionTests(unittest.TestCase):
    def run_helper(self, grafana_installed):
        with tempfile.TemporaryDirectory(prefix="lab1-packages-") as temporary:
            root = Path(temporary)
            calls = root / "forbidden-calls"
            query = root / "dpkg-query"
            query.write_text(
                '#!/bin/bash\n'
                'package=${!#}\n'
                'case "$package" in\n'
                '  grafana) [[ "$TEST_GRAFANA_INSTALLED" == 1 ]] || exit 1 ;;\n'
                '  ca-certificates|curl|gnupg|jq|python3|mongodb-org|prometheus) ;;\n'
                '  *) exit 1 ;;\n'
                'esac\n'
                "printf 'install ok installed\\n'\n"
            )
            query.chmod(0o755)
            for command in ("apt-get", "curl", "gpg", "install"):
                stub = root / command
                stub.write_text(
                    '#!/bin/bash\n'
                    'printf "%s\\n" "$0 $*" >> "$TEST_FORBIDDEN_CALLS"\n'
                    'exit 97\n'
                )
                stub.chmod(0o755)
            environment = os.environ.copy()
            environment.pop("BASH_ENV", None)
            environment.pop("ENV", None)
            environment.update(
                PATH=f"{root}:{os.defpath}",
                TEST_GRAFANA_INSTALLED="1" if grafana_installed else "0",
                TEST_FORBIDDEN_CALLS=str(calls),
            )
            result = subprocess.run(
                ["/bin/bash", str(HELPER)],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertFalse(
                calls.exists(),
                calls.read_text() if calls.exists() else "",
            )
            return result

    def test_missing_grafana_requires_manual_install_before_apt_or_network(self):
        result = self.run_helper(grafana_installed=False)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("grafana", output.lower())
        self.assertIn("readme", output.lower())

    def test_installed_packages_skip_apt_and_network(self):
        result = self.run_helper(grafana_installed=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
