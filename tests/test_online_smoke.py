# -*- coding: utf-8 -*-
"""Optional real-network smoke tests (skipped unless CITATION_AUDIT_ONLINE=1).

    CITATION_AUDIT_ONLINE=1 python -m unittest tests.test_online_smoke -v

These tests touch api.crossref.org and api.openalex.org. They exist to prove the
live path distinguishes VERIFIED from NOT_FOUND (and the other two verdicts).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_refs.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

ONLINE = os.environ.get("CITATION_AUDIT_ONLINE") == "1"


def run_cli(args, timeout=180):
    return subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


@unittest.skipUnless(ONLINE, "set CITATION_AUDIT_ONLINE=1 to run real-network smoke tests")
class OnlineSmokeTests(unittest.TestCase):
    def _run(self, fixture_name, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache.json"
            out_json = Path(tmp) / "report.json"
            out_md = Path(tmp) / "report.md"
            args = [
                "--input", str(FIXTURES / fixture_name),
                "--cache", str(cache),
                "--out-md", str(out_md), "--out-json", str(out_json),
                "--delay", "0.7", "--quiet",
            ]
            mailto = os.environ.get("CITATION_AUDIT_MAILTO")
            if mailto:
                args += ["--mailto", mailto]
            args += list(extra)
            proc = run_cli(args)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(out_md.read_text(encoding="utf-8").strip())
            return data

    def test_real_oa_paper_vs_fake_doi(self):
        data = self._run("smoke_online.bib")
        statuses = {r["key"]: r["status"] for r in data["results"]}
        self.assertEqual(statuses["jumper2021_alphafold"], "VERIFIED")
        self.assertEqual(statuses["fake2024_nonexistent"], "NOT_FOUND")
        self.assertEqual(data["results"][0]["matched_doi"], "10.1038/s41586-021-03819-2")
        self.assertEqual(data["results"][1]["matched_doi"], None)
        self.assertEqual(data["summary"]["VERIFIED"], 1)
        self.assertEqual(data["summary"]["NOT_FOUND"], 1)

    def test_real_field_mismatch_and_retraction(self):
        data = self._run("smoke_online_extra.bib")
        statuses = {r["key"]: r["status"] for r in data["results"]}
        self.assertEqual(statuses["jumper2021_alphafold_wrongyear"], "FIELD_MISMATCH")
        self.assertEqual(statuses["wakefield1998retracted"], "RETRACTED_OR_UPDATED")
        wrong_year = next(r for r in data["results"] if r["key"] == "jumper2021_alphafold_wrongyear")
        self.assertEqual(wrong_year["mismatched_fields"], ["year"])
        wakefield = next(r for r in data["results"] if r["key"] == "wakefield1998retracted")
        self.assertTrue(wakefield["retraction"]["flagged"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
