"""Tests of the producer command and the fast gate (revision 07/12/2026 (2) and (3)): preflight, OCR record state,
final-report result parsing and verify --quick. They build nothing and need no PDF tools."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pipeline  # noqa: E402
import vault_eval as ve  # noqa: E402
import vault_produce as vp  # noqa: E402


class ProducerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="principles-vault-produce-"))
        (self.tmp / "config" / "volumes").mkdir(parents=True)
        (self.tmp / "pyproject.toml").write_text('[project]\ndependencies = ["pyyaml==0.0.0", "jsonschema>=1"]\n', encoding="utf-8")
        (self.tmp / "Input" / "V-1").mkdir(parents=True)
        (self.tmp / "Input" / "V-1" / "a.pdf").write_bytes(b"%PDF-1.4 sample")
        self.project = pipeline.Project(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _config(self, sha: str) -> None:
        (self.tmp / "config" / "volumes" / "Admin-principles-1442.yaml").write_text(
            f'volume_id: "Admin-principles-1442"\nsource_files:\n  - original_name: "a.pdf"\n    path: "V-1/a.pdf"\n    sha256: "{sha}"\n',
            encoding="utf-8")

    def test_pins_read_only_exact_versions(self) -> None:
        self.assertEqual(vp.pinned_packages(self.tmp), {"pyyaml": "0.0.0"})

    def test_preflight_reports_wrong_pin_and_changed_input(self) -> None:
        self._config("0" * 64)
        problems, facts = vp.preflight(self.project, ["Admin-principles-1442"])
        self.assertTrue(any("package pyyaml" in p for p in problems))
        self.assertTrue(any("has SHA-256" in p for p in problems))
        self.assertEqual(facts["inputs"][0]["file"], "a.pdf")

    def test_preflight_accepts_the_configured_input_hash(self) -> None:
        self._config(pipeline.sha256_file(self.tmp / "Input" / "V-1" / "a.pdf"))
        problems, _facts = vp.preflight(self.project, ["Admin-principles-1442"])
        self.assertFalse(any("SHA-256" in p or "input missing" in p for p in problems))

    def test_ocr_state(self) -> None:
        vid = "Admin-principles-1442"
        self.assertEqual(vp.ocr_state(self.project, vid), "missing")
        record = self.project.work / "review" / f"ocr-{vid}.yaml"
        pipeline.write_yaml(record, {"volume_id": vid, "items": []})
        self.assertEqual(vp.ocr_state(self.project, vid), "untied")
        pipeline.write_yaml(record, {"volume_id": vid, "quoted_text_sha256": pipeline.digests_sha256({}), "items": []})
        self.assertEqual(vp.ocr_state(self.project, vid), "stale")  # nothing published: the record cannot be current

    def test_result_line_and_latest_run(self) -> None:
        reports = self.project.work / "reports"
        for run, result in ((2, "FAIL"), (10, "PASS")):
            pipeline.write_text(reports / f"V-crosscheck-r{run}.md", f"# x\n\nRESULT: {result}\n")
        latest = vp._latest(self.project, "V", "crosscheck")
        self.assertEqual(latest.name if latest else None, "V-crosscheck-r10.md")
        self.assertEqual(vp._result(latest), "PASS")
        self.assertEqual(vp._result(None), "no report")



class EvaluationScoreTest(unittest.TestCase):
    """Revision 07/12/2026 (23): an AI's lookup answers are scored against the expected ids and citations."""

    def test_recall_wrong_ids_and_exact_citations(self) -> None:
        qs = [{"id": "a", "kind": "number", "expected_principle_ids": ["V:p001"], "expected_citation_ar": "c — V:p001"},
              {"id": "b", "kind": "missing_number", "expected_principle_ids": []},
              {"id": "c", "kind": "keyword", "expected_principle_ids": ["V:p001", "V:p002"]}]
        answers = [{"id": "a", "principle_ids": ["V:p001"], "citation": "c — V:p001"},
                   {"id": "b", "principle_ids": ["V:p009"]},  # an invented principle for a number with no file
                   {"id": "c", "principle_ids": ["V:p002"]}]
        result = ve.score(qs, answers)
        self.assertEqual(result["questions"], 3)
        self.assertEqual(result["mean_recall"], round((1 + 0 + 0.5) / 3, 4))
        self.assertEqual(result["answers_with_wrong_ids"], 1)
        self.assertEqual(result["citations_exact"], 3)
        self.assertEqual(ve.score(qs, [])["mean_recall"], round(1 / 3, 4))  # no answer: only the empty expectation holds


if __name__ == "__main__":
    unittest.main()
