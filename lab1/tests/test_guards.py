"""Изолированные проверки защитных веток без runtime credentials и MongoDB."""
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class GuardTests(unittest.TestCase):
    def test_denied_accepts_only_numeric_unauthorized(self):
        source = (ROOT / "lab1/mongo.js").read_text()
        functions = "\n".join(
            re.search(rf"function {name}\([^\n]+\n.*?\n}}", source, re.S)[0]
            for name in ("check", "denied")
        )
        checks = r"""
const assert = require('node:assert/strict');
const invoke = runCommand => denied({runCommand}, {}, 'probe');
assert.doesNotThrow(() => invoke(() => ({ok: 0, code: 13})));
assert.doesNotThrow(() => invoke(() => { throw {code: 13}; }));
assert.throws(() => invoke(() => ({ok: 1})), /expected Unauthorized/);
assert.throws(() => invoke(() => ({ok: 0, code: 18})), /expected Unauthorized/);
for (const code of [18, '13', undefined]) {
  const failure = Object.assign(new Error('driver failure'), {code});
  assert.throws(() => invoke(() => { throw failure; }), error => error === failure);
}
"""
        result = subprocess.run(["node", "-e", functions + checks],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dashboard_queries_reject_missing_invalid_and_empty_targets(self):
        source = (ROOT / "lab1/lab.sh").read_text()
        expression = re.search(r"queries=\$\(jq -er '([^']+)'", source)[1]
        valid = (ROOT / "lab1/grafana/dashboard.json").read_text()
        result = subprocess.run(["jq", "-er", expression], input=valid,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 5)
        cases = ["{", "{}", '{"panels": []}',
                 json.dumps({"panels": [{"targets": []}]}),
                 json.dumps({"panels": [{"targets": [{"expr": "up"}]}, {"targets": []}]}),
                 json.dumps({"panels": [{"targets": [{"expr": None}]}]}),
                 json.dumps({"panels": [{"targets": [{"expr": "  "}]}]})]
        for payload in cases:
            with self.subTest(payload=payload):
                result = subprocess.run(["jq", "-er", expression], input=payload,
                                        capture_output=True, text=True, check=False)
                self.assertNotEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
