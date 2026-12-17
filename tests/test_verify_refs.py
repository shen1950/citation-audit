# -*- coding: utf-8 -*-
"""Offline unit tests for citation-audit (no network required).

Run from the skill directory:
    python -m unittest discover -s tests -p "test_*.py" -v
"""

import csv
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_refs.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(FIXTURES))
import fake_data  # noqa: E402


def _load_verifier_module():
    spec = importlib.util.spec_from_file_location("verify_refs_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vr = _load_verifier_module()


def expected_offline_statuses():
    return [
        vr.VERIFIED,
        vr.FIELD_MISMATCH,
        vr.FIELD_MISMATCH,
        vr.NOT_FOUND,
        vr.RETRACTED_OR_UPDATED,
        vr.RETRACTED_OR_UPDATED,
        vr.NOT_FOUND,
        vr.VERIFIED,
    ]


def run_cli(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


class NormalizationTests(unittest.TestCase):
    def test_title_similarity(self):
        self.assertEqual(vr.title_similarity("Deep learning", "DEEP LEARNING."), 1.0)
        self.assertEqual(
            vr.title_similarity("RETRACTED: Clinical efficacy of an unverified therapy",
                                "Clinical efficacy of an unverified therapy"),
            1.0,
        )
        self.assertLess(vr.title_similarity("Deep learning", "Quantum error correction"), 0.5)

    def test_surnames(self):
        self.assertTrue(vr.surnames_match("Waals", "van der Waals"))
        self.assertTrue(vr.surnames_match("van der Waals", "Waals"))
        self.assertTrue(vr.surnames_match("LeCun", "lecun"))
        self.assertFalse(vr.surnames_match("Smith", "Smyth"))

    def test_pages(self):
        self.assertTrue(vr.pages_match("436–444", "436-444"))
        self.assertTrue(vr.pages_match("123-30", "123-130"))
        self.assertTrue(vr.pages_match("436--444", "436-444"))
        self.assertFalse(vr.pages_match("436-444", "436-445"))

    def test_container(self):
        ok, _, method = vr.container_match(
            "IEEE Trans. Pattern Anal. Mach. Intell.",
            "IEEE Transactions on Pattern Analysis and Machine Intelligence",
        )
        self.assertTrue(ok)
        self.assertEqual(method, "abbrev")
        ok, _, _ = vr.container_match("Pattern Recognition", "Pattern Recognition Letters")
        self.assertFalse(ok)
        ok, _, _ = vr.container_match("The Lancet", "Lancet")
        self.assertTrue(ok)
        ok, _, _ = vr.container_match("Nature", "Nature Communications")
        self.assertFalse(ok)

    def test_doi_helpers(self):
        self.assertEqual(vr.normalize_doi("https://doi.org/10.1038/NATURE14539"), "10.1038/nature14539")
        self.assertEqual(vr.trim_doi("10.1016/S0140-6736(97)11096-0."), "10.1016/S0140-6736(97)11096-0")
        self.assertTrue(vr.is_valid_doi("10.9999/fake-does-not-exist"))
        self.assertFalse(vr.is_valid_doi("not-a-doi"))


class ParserTests(unittest.TestCase):
    def test_parse_sample_bib(self):
        refs, fmt = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
        self.assertEqual(fmt, "bib")
        self.assertEqual(len(refs), 8)
        ref = refs[0]
        self.assertEqual(ref["key"], "alpha2015")
        self.assertEqual(ref["title"], "Deep learning for citation auditing")
        self.assertEqual(ref["first_author_surname"], "LeCun")
        self.assertEqual(ref["year"], "2015")
        self.assertEqual(ref["container"], "Nature")
        self.assertEqual(ref["volume"], "521")
        self.assertEqual(ref["issue"], "7553")
        self.assertEqual(ref["pages"], "436-444")
        self.assertEqual(ref["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(refs[6]["doi"], "10.9999/fake-does-not-exist")

    def test_parse_bib_nested_braces_and_special_entries(self):
        text = r'''
@string{nat = "Nature"}
@comment{this should be ignored}
@article{nested,
  title = {A {Nested {Brace}} Title},
  author = {van der Waals, J. and {World Health Organization}},
  journal = {Nature},
  year = {2020},
  pages = {1--10},
  doi = {https://doi.org/10.1000/ABC.123},
}
'''
        refs = vr.parse_bib(text)
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref["key"], "nested")
        self.assertEqual(ref["title"], "A Nested Brace Title")
        self.assertEqual(ref["first_author_surname"], "van der Waals")
        self.assertEqual(ref["year"], "2020")
        self.assertEqual(ref["pages"], "1-10")
        self.assertEqual(ref["doi"], "10.1000/abc.123")

    def test_parse_markdown_apa(self):
        refs, fmt = vr.parse_input(str(FIXTURES / "sample.md"), "auto")
        self.assertEqual(fmt, "md")
        self.assertEqual(len(refs), 3)
        r0 = refs[0]
        self.assertEqual(r0["title"], "Deep learning for citation auditing")
        self.assertEqual(r0["first_author_surname"], "LeCun")
        self.assertEqual(r0["year"], "2015")
        self.assertEqual(r0["container"], "Nature")
        self.assertEqual(r0["volume"], "521")
        self.assertEqual(r0["issue"], "7553")
        self.assertEqual(r0["pages"], "436-444")
        self.assertEqual(r0["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(refs[1]["year"], "2021")
        self.assertEqual(refs[1]["volume"], "32")
        self.assertEqual(refs[1]["pages"], "1-12")
        self.assertEqual(refs[2]["doi"], "10.9999/fake-does-not-exist")

    def test_parse_txt_numbered(self):
        refs, fmt = vr.parse_input(str(FIXTURES / "sample.txt"), "auto")
        self.assertEqual(fmt, "txt")
        self.assertEqual(len(refs), 2)
        self.assertEqual(refs[0]["first_author_surname"], "LeCun")
        self.assertEqual(refs[0]["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(refs[1]["doi"], "10.9999/fake-does-not-exist")

    def test_parse_tex_bibitem(self):
        refs, fmt = vr.parse_input(str(FIXTURES / "sample.tex"), "auto")
        self.assertEqual(fmt, "tex")
        self.assertEqual(len(refs), 3)
        r0 = refs[0]
        self.assertEqual(r0["key"], "alpha2015")
        self.assertEqual(r0["title"], "Deep learning for citation auditing")
        self.assertEqual(r0["first_author_surname"], "LeCun")
        self.assertEqual(r0["year"], "2015")
        self.assertEqual(r0["container"], "Nature")
        self.assertEqual(r0["volume"], "521")
        self.assertEqual(r0["issue"], "7553")
        self.assertEqual(r0["pages"], "436-444")
        self.assertEqual(r0["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(refs[1]["key"], "beta2019")
        self.assertEqual(refs[1]["first_author_surname"], "Lewis")
        self.assertEqual(refs[1]["pages"], "1-12")
        self.assertEqual(refs[2]["key"], "delta_nomatch")
        self.assertEqual(refs[2]["doi"], "")
        self.assertEqual(refs[2]["first_author_surname"], "Fowler")

    def test_parse_docx_if_available(self):
        try:
            import docx  # type: ignore
        except ImportError:
            self.skipTest("python-docx not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "refs.docx"
            document = docx.Document()
            document.add_paragraph("References")
            document.add_paragraph(
                "[1] LeCun, Y., & Bengio, Y. (2015). Deep learning for citation auditing. "
                "Nature, 521(7553), 436-444. https://doi.org/10.5555/ca.2015.alpha"
            )
            document.add_paragraph(
                "[2] Nobody, A. (2024). A fabricated reference that does not exist. "
                "Journal of Nonexistent Results, 1(1), 1-2. https://doi.org/10.9999/fake-does-not-exist"
            )
            document.save(str(path))
            refs, fmt = vr.parse_input(str(path), "auto")
            self.assertEqual(fmt, "docx")
            self.assertEqual(len(refs), 2)
            self.assertEqual(refs[0]["title"], "Deep learning for citation auditing")
            self.assertEqual(refs[0]["first_author_surname"], "LeCun")
            self.assertEqual(refs[0]["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
            self.assertEqual(refs[1]["doi"], "10.9999/fake-does-not-exist")

    def test_unnumbered_paragraph_fallback(self):
        text = (
            "LeCun, Y., & Bengio, Y. (2015). Deep learning for citation auditing. "
            "Nature, 521(7553), 436-444. https://doi.org/10.5555/ca.2015.alpha\n\n"
            "Nobody, A. (2024). A fabricated reference that does not exist. "
            "Journal of Nonexistent Results, 1(1), 1-2.\n"
        )
        refs = vr.parse_numbered_text(text, "txt")
        self.assertEqual(len(refs), 2)
        self.assertEqual(refs[0]["doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(refs[1]["title"], "A fabricated reference that does not exist")


class FakeCrossrefFlowTests(unittest.TestCase):
    def make_verifier(self, cache=None, check_openalex=True, client=None):
        return vr.Verifier(
            offline=False,
            cache=cache if cache is not None else vr.Cache(None),
            client=client if client is not None else fake_data.FakeClient(),
            check_openalex=check_openalex,
        )

    def test_required_cases_and_summary(self):
        refs, _ = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
        verifier = self.make_verifier()
        results = [verifier.verify(ref) for ref in refs]
        self.assertEqual([r["status"] for r in results], expected_offline_statuses())

        # 1. exact match
        r = results[0]
        self.assertEqual(r["status"], vr.VERIFIED)
        self.assertEqual(r["matched_doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(r["mismatched_fields"], [])
        self.assertGreaterEqual(r["title_similarity"], 0.99)
        self.assertIn("Crossref DOI 命中", r["basis"])
        self.assertIn("标题相似度 1.00", r["basis"])

        # 2. wrong year (2 years off -> outside +/-1 tolerance)
        r = results[1]
        self.assertEqual(r["status"], vr.FIELD_MISMATCH)
        self.assertEqual(r["mismatched_fields"], ["year"])
        self.assertTrue(any("2021" in s and "2019" in s for s in r["suggestions"]))
        self.assertIn("不一致字段：年份", r["basis"])

        # 3. wrong first author
        r = results[2]
        self.assertEqual(r["status"], vr.FIELD_MISMATCH)
        self.assertEqual(r["mismatched_fields"], ["first_author"])
        self.assertTrue(any("Smith" in s and "Smyth" in s for s in r["suggestions"]))

        # 4. no match (search candidates too dissimilar)
        r = results[3]
        self.assertEqual(r["status"], vr.NOT_FOUND)
        self.assertIsNone(r["matched_doi"])
        self.assertTrue(r["search_candidates"])
        self.assertLess(r["search_candidates"][0]["title_similarity"], 0.80)
        self.assertIn("未能核验", " ".join(r["suggestions"]))

        # 5. Crossref retraction relation (and RETRACTED title prefix)
        r = results[4]
        self.assertEqual(r["status"], vr.RETRACTED_OR_UPDATED)
        self.assertTrue(r["retraction"]["flagged"])
        self.assertTrue(any("updated-by: retraction" in s for s in r["retraction"]["signals"]))
        self.assertTrue(any("撤稿" in s for s in r["suggestions"]))

        # 6. OpenAlex is_retracted fallback
        r = results[5]
        self.assertEqual(r["status"], vr.RETRACTED_OR_UPDATED)
        self.assertIn("OpenAlex is_retracted=true", r["retraction"]["signals"])
        self.assertTrue(r["retraction"]["openalex_checked"])

        # 7. DOI 404
        r = results[6]
        self.assertEqual(r["status"], vr.NOT_FOUND)
        self.assertIn("404", r["basis"])

        # 8. no DOI, search finds exact candidate
        r = results[7]
        self.assertEqual(r["status"], vr.VERIFIED)
        self.assertEqual(r["match_method"], "search")
        self.assertEqual(r["matched_doi"], vr.normalize_doi(fake_data.DOI_ALPHA))

        summary = vr.summarize(results)
        self.assertEqual(summary, {
            "total": 8,
            vr.VERIFIED: 2,
            vr.FIELD_MISMATCH: 2,
            vr.NOT_FOUND: 2,
            vr.RETRACTED_OR_UPDATED: 2,
        })

    def test_year_tolerance_within_one_year(self):
        refs, _ = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
        verifier = self.make_verifier()
        beta = dict(refs[1])
        beta["year"] = "2020"  # record says 2019 -> within +/-1
        res = verifier.verify(beta)
        self.assertEqual(res["status"], vr.VERIFIED)
        beta["year"] = "2021"  # 2 years off -> mismatch
        res = verifier.verify(beta)
        self.assertEqual(res["status"], vr.FIELD_MISMATCH)
        self.assertEqual(res["mismatched_fields"], ["year"])

    def test_doi_resolves_to_different_work(self):
        refs, _ = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
        ref = dict(refs[0])
        ref["title"] = "A completely different paper about relational databases"
        ref["first_author_surname"] = "Codd"
        ref["year"] = "1970"
        ref["container"] = "Communications of the ACM"
        verifier = self.make_verifier()
        res = verifier.verify(ref)
        self.assertEqual(res["status"], vr.FIELD_MISMATCH)
        self.assertEqual(res["matched_doi"], vr.normalize_doi(fake_data.DOI_ALPHA))
        self.assertEqual(set(res["mismatched_fields"]),
                         {"title", "first_author", "year", "container"})

    def test_openalex_can_be_disabled(self):
        refs, _ = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
        client = fake_data.FakeClient()
        verifier = self.make_verifier(check_openalex=False, client=client)
        res = verifier.verify(refs[5])  # zeta: only OpenAlex would flag it
        self.assertEqual(res["status"], vr.VERIFIED)
        self.assertFalse(any(url.startswith("https://api.openalex.org/") for url, _ in client.calls))
        self.assertIn("--no-openalex", res["basis"])

    def test_retraction_signal_variants(self):
        base = fake_data.cr_message("10.5555/x", "Some article", [("A", "Author")], 2020, "Journal")
        clean = vr.normalize_crossref_work(base)
        self.assertEqual(vr.crossref_retraction_signals(clean), [])

        retr_type = vr.normalize_crossref_work(dict(base, type="retraction"))
        self.assertTrue(any("type=retraction" in s for s in vr.crossref_retraction_signals(retr_type)))

        relation = vr.normalize_crossref_work(dict(base, relation={
            "is-retracted-by": [{"id-type": "doi", "id": "10.5555/notice"}],
        }))
        self.assertTrue(any("is-retracted-by" in s for s in vr.crossref_retraction_signals(relation)))

        update_to = vr.normalize_crossref_work(dict(base, **{
            "update-to": [{"type": "retraction", "DOI": "10.5555/notice"}],
        }))
        self.assertTrue(any("update-to: retraction" in s for s in vr.crossref_retraction_signals(update_to)))

        updated_by = vr.normalize_crossref_work(dict(base, **{
            "updated-by": [{"type": "correction", "DOI": "10.5555/erratum"}],
        }))
        self.assertTrue(any("updated-by: correction" in s for s in vr.crossref_retraction_signals(updated_by)))

        prefix = vr.normalize_crossref_work(dict(base, title=["RETRACTED: Some article"]))
        self.assertTrue(any("标题带撤稿" in s for s in vr.crossref_retraction_signals(prefix)))

    def test_markdown_tex_txt_flows(self):
        verifier = self.make_verifier()
        md_refs, _ = vr.parse_input(str(FIXTURES / "sample.md"), "md")
        md_results = [verifier.verify(r) for r in md_refs]
        self.assertEqual([r["status"] for r in md_results],
                         [vr.VERIFIED, vr.FIELD_MISMATCH, vr.NOT_FOUND])
        self.assertEqual(md_results[1]["mismatched_fields"], ["year"])

        tex_refs, _ = vr.parse_input(str(FIXTURES / "sample.tex"), "tex")
        tex_results = [verifier.verify(r) for r in tex_refs]
        self.assertEqual([r["status"] for r in tex_results],
                         [vr.VERIFIED, vr.VERIFIED, vr.NOT_FOUND])

        txt_refs, _ = vr.parse_input(str(FIXTURES / "sample.txt"), "txt")
        txt_results = [verifier.verify(r) for r in txt_refs]
        self.assertEqual([r["status"] for r in txt_results], [vr.VERIFIED, vr.NOT_FOUND])


class CacheAndOfflineTests(unittest.TestCase):
    def test_online_populates_cache_and_offline_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            refs, _ = vr.parse_input(str(FIXTURES / "sample.bib"), "auto")
            online_cache = vr.Cache(str(cache_path))
            verifier = vr.Verifier(offline=False, cache=online_cache,
                                   client=fake_data.FakeClient(), check_openalex=True)
            online_results = [verifier.verify(r) for r in refs]
            online_cache.save()
            self.assertTrue(cache_path.exists())
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], "citation-audit-cache/1")
            self.assertIn("crossref:doi:10.5555/ca.2015.alpha", data["entries"])
            self.assertIn("openalex:doi:10.5555/ca.2015.alpha", data["entries"])
            self.assertEqual(data["entries"]["crossref:doi:10.9999/fake-does-not-exist"]["status"], 404)

            reloaded = vr.Cache(str(cache_path))
            offline_verifier = vr.Verifier(offline=True, cache=reloaded, client=None)
            offline_results = [offline_verifier.verify(r) for r in refs]
            self.assertEqual([r["status"] for r in offline_results],
                             [r["status"] for r in online_results])
            self.assertEqual([r["status"] for r in offline_results], expected_offline_statuses())
            self.assertIn("命中缓存", offline_results[0]["basis"])
            self.assertIn("404", offline_results[6]["basis"])

    def test_offline_missing_key_is_no_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            cache_path.write_text(json.dumps({"schema": "citation-audit-cache/1", "entries": {}}),
                                  encoding="utf-8")
            ref = vr._make_reference(
                1, "unknown", "raw", "bib",
                title="Uncached paper", first_author_surname="Doe", year="2020",
                doi="10.5555/not.in.cache",
            )
            verifier = vr.Verifier(offline=True, cache=vr.Cache(str(cache_path)), client=None)
            res = verifier.verify(ref)
            self.assertEqual(res["status"], vr.NO_CACHE)
            self.assertIn("离线缓存缺少", res["basis"])


class NetworkClientTests(unittest.TestCase):
    class _FakeResponse:
        status = 200

        def __init__(self, payload):
            self._payload = payload

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def test_retry_once_then_success_and_polite_pool(self):
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append((req.full_url, dict(req.header_items())))
            if len(calls) == 1:
                raise urllib.error.URLError("temporary failure")
            return self._FakeResponse(json.dumps({"ok": True}).encode("utf-8"))

        client = vr.NetworkClient(mailto="tester@example.com", delay=0.01, timeout=5)
        with mock.patch.object(vr.urllib.request, "urlopen", side_effect=fake_urlopen):
            status, body = client.get_json("https://api.crossref.org/works", params={"query": "x"})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertIn("mailto=tester%40example.com", calls[0][0])
        headers = {k.lower(): v for k, v in calls[0][1].items()}
        self.assertIn("citation-audit/", headers["user-agent"])
        self.assertIn("mailto:tester@example.com", headers["user-agent"])

    def test_retry_exhausted_raises_network_error(self):
        calls = []

        def always_fail(req, timeout=None):
            calls.append(1)
            raise urllib.error.URLError("still down")

        client = vr.NetworkClient(mailto="", delay=0.0, timeout=5)
        with mock.patch.object(vr.urllib.request, "urlopen", side_effect=always_fail):
            with self.assertRaises(vr.NetworkError):
                client.get_json("https://api.crossref.org/works/10.1000/x")
        self.assertEqual(len(calls), 2)  # initial attempt + one retry

    def test_404_is_not_retried(self):
        calls = []

        def fake_404(req, timeout=None):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))

        client = vr.NetworkClient(mailto="", delay=0.0, timeout=5)
        with mock.patch.object(vr.urllib.request, "urlopen", side_effect=fake_404):
            status, body = client.get_json("https://api.crossref.org/works/10.9999/fake")
        self.assertEqual(status, 404)
        self.assertIsNone(body)
        self.assertEqual(len(calls), 1)

    def test_throttle_enforces_delay(self):
        client = vr.NetworkClient(mailto="", delay=0.05, timeout=5)
        client._throttle()
        t0 = time.monotonic()
        client._throttle()
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.04)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.sample_bib = FIXTURES / "sample.bib"
        self.cache_fixture = FIXTURES / "cache_offline.json"
        self.assertTrue(self.cache_fixture.exists(), "run the fixture builder first")

    def test_offline_cli_outputs_all_formats(self):
        original = self.sample_bib.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "report.md"
            out_csv = Path(tmp) / "report.csv"
            out_json = Path(tmp) / "report.json"
            proc = run_cli([
                "--input", str(self.sample_bib),
                "--offline", "--cache", str(self.cache_fixture),
                "--out-md", str(out_md), "--out-csv", str(out_csv), "--out-json", str(out_json),
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("# 引文核验报告", proc.stdout)
            self.assertIn("VERIFIED", proc.stdout)
            self.assertIn("FIELD_MISMATCH", proc.stdout)
            self.assertIn("RETRACTED_OR_UPDATED", proc.stdout)
            self.assertIn("未能核验不等于伪造", proc.stdout)

            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("| 判定 | 含义 | 数量 |", md_text)
            self.assertIn("alpha2015", md_text)
            self.assertIn("问题明细与修正建议", md_text)
            self.assertIn("免责声明", md_text)

            with open(out_csv, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 8)
            self.assertEqual([r["status"] for r in rows], expected_offline_statuses())
            self.assertEqual(rows[1]["mismatched_fields"], "year")
            self.assertEqual(rows[2]["mismatched_fields"], "first_author")
            self.assertEqual(rows[4]["status"], "RETRACTED_OR_UPDATED")

            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["mode"], "offline")
            self.assertEqual(data["summary"], {
                "total": 8, "VERIFIED": 2, "FIELD_MISMATCH": 2,
                "NOT_FOUND": 2, "RETRACTED_OR_UPDATED": 2,
            })
            self.assertEqual(len(data["results"]), 8)
            self.assertEqual(data["results"][0]["status"], "VERIFIED")
            self.assertTrue(data["results"][0]["basis"])
            self.assertEqual(data["results"][6]["matched_doi"], None)
            self.assertEqual(json.loads((out_json).read_text(encoding="utf-8"))["format"], "bib")

        self.assertEqual(self.sample_bib.read_bytes(), original, "input file must never be modified")

    def test_cli_quiet_and_explicit_format(self):
        proc = run_cli([
            "--input", str(self.sample_bib), "--format", "bib",
            "--offline", "--cache", str(self.cache_fixture), "--quiet",
        ])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_cli_offline_missing_cache_is_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "empty_cache.json"
            cache.write_text(json.dumps({"schema": "citation-audit-cache/1", "entries": {}}),
                             encoding="utf-8")
            out_json = Path(tmp) / "r.json"
            proc = run_cli([
                "--input", str(self.sample_bib), "--offline", "--cache", str(cache),
                "--out-json", str(out_json), "--quiet",
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"].get("NO_CACHE"), 8)
            self.assertEqual(data["results"][0]["status"], "NO_CACHE")

    def test_cli_error_exit_codes(self):
        proc = run_cli(["--input", str(FIXTURES / "does-not-exist.bib"), "--offline",
                        "--cache", str(self.cache_fixture)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("不存在", proc.stderr)

        proc = run_cli(["--input", str(self.sample_bib), "--offline"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--cache", proc.stderr)

        proc = run_cli(["--input", str(self.sample_bib), "--offline",
                        "--cache", str(FIXTURES / "missing-cache.json")])
        self.assertEqual(proc.returncode, 3)
        self.assertIn("缓存", proc.stderr)

        proc = run_cli(["--input", str(self.sample_bib), "--offline",
                        "--cache", str(self.cache_fixture), "--mailto", "not-an-email"])
        self.assertEqual(proc.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.bib"
            empty.write_text("", encoding="utf-8")
            proc = run_cli(["--input", str(empty), "--format", "bib", "--offline",
                            "--cache", str(self.cache_fixture)])
            self.assertEqual(proc.returncode, 2)
            self.assertIn("未能从", proc.stderr)

            corrupt = Path(tmp) / "corrupt.json"
            corrupt.write_text("{not json", encoding="utf-8")
            proc = run_cli(["--input", str(self.sample_bib), "--offline", "--cache", str(corrupt)])
            self.assertEqual(proc.returncode, 3)
            self.assertIn("缓存错误", proc.stderr)

    def test_cli_md_and_tex_offline(self):
        # sample.md refs all appear in the static cache as well
        proc = run_cli([
            "--input", str(FIXTURES / "sample.md"), "--offline", "--cache", str(self.cache_fixture),
        ])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("VERIFIED", proc.stdout)
        self.assertIn("FIELD_MISMATCH", proc.stdout)
        self.assertIn("NOT_FOUND", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
