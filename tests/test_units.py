"""Unit tests of the reader heuristics, the parser rules, the model and the verifier's negative paths.

Run through uv:
  uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import hashlib
import io
import itertools
import json
import re
import shutil
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pymupdf  # noqa: E402

import ocr_sheet  # noqa: E402
import pdf_source as ps  # noqa: E402
import pipeline  # noqa: E402
import vault_emit as em  # noqa: E402
import vault_index as vi  # noqa: E402
import vault_model as vm  # noqa: E402
import vault_verify as vv  # noqa: E402


def glyph(text: str, x0: float, width: float, seq: int, gid: int = 1, font: str = "AXtManal", status: str = "cmap", oy: float = 100.0, size: float = 14.0,
          raw: int | None = None) -> ps.Glyph:
    return ps.Glyph(1, seq, font, gid, raw if raw is not None else (ord(text[0]) if text else 0), text, x0, oy - 10, x0 + width, oy + 3, x0, oy, size, 1, status)


def facet(number: str, title: str, hierarchy: list[dict], block_index: int, page_label: str = "1") -> vm.Facet:
    return vm.Facet(1, block_index, "entry", title, "bullet_title", hierarchy, page_label, [], [], None, [], [], [], [], ["نص"], "", None, None, None, [], 1, "f.pdf")


class ReaderUnitTest(unittest.TestCase):
    def test_parse_tounicode_bfchar_and_bfrange(self):
        cmap = "1 begincodespacerange <0000> <FFFF> endcodespacerange\n2 beginbfchar <0003> <0020> <00B4> <06440645> endbfchar\n" \
               "1 beginbfrange <0013> <001C> <0030> endbfrange\n1 beginbfrange <0100> <0101> [<0623> <0625>] endbfrange\n"
        m = ps.parse_tounicode(cmap)
        self.assertEqual(m[3], " ")
        self.assertEqual(m[0xB4], "لم")
        self.assertEqual([m[0x13 + i] for i in range(10)], list("0123456789"))
        self.assertEqual((m[0x100], m[0x101]), ("أ", "إ"))

    def test_hamza_composes_with_alef_and_lam_alef_and_waw(self):
        glyphs = [glyph("ب", 10, 5, 1), glyph("أ", 16, 0, 2, gid=38), glyph("ا", 16, 2.5, 3, gid=42, status="repair:alef_body")]
        ps._compose_hamza(glyphs, ps.ReaderSettings())
        self.assertEqual([g.text for g in glyphs if not g.dropped], ["ب", "أ"])
        glyphs = [glyph("إ", 20, 0, 1, gid=40), glyph("لا", 20, 6, 2, gid=176, status="repair:lam_alef")]
        ps._compose_hamza(glyphs, ps.ReaderSettings())
        self.assertEqual([g.text for g in glyphs if not g.dropped], ["لإ"])
        glyphs = [glyph("ؤ", 30, 0, 1, gid=39), glyph("و", 30, 4, 2, gid=161)]
        ps._compose_hamza(glyphs, ps.ReaderSettings())
        self.assertEqual([g.text for g in glyphs if not g.dropped], ["ؤ"])
        lone = [glyph("أ", 40, 0, 1, gid=38), glyph("ب", 44, 5, 2)]
        ps._compose_hamza(lone, ps.ReaderSettings())
        self.assertEqual(lone[0].status, "unresolved:hamza_without_body")

    def test_tail_dropped_only_when_a_head_touches_it(self):
        head = glyph("ص", 50, 6, 1, gid=56, status="repair:head")
        tail = glyph("", 44, 6, 2, gid=127, status="repair:tail")
        ps._drop_tails([head, tail], ps.ReaderSettings())
        self.assertEqual(tail.status, "drop:tail")
        lone_tail = glyph("", 80, 6, 3, gid=127, status="repair:tail")
        ps._drop_tails([lone_tail], ps.ReaderSettings())
        self.assertEqual(lone_tail.status, "unresolved:tail_without_head")

    def test_line_tokens_restore_digit_runs_and_separate_numbers(self):
        # the page prints (ب/1752/1443): visual left to right: ) 1443 / 1752 / ب (
        seq = [(")", 0), ("1", 6), ("4", 10), ("4", 14), ("3", 18), ("/", 22), ("1", 26), ("7", 30), ("5", 34), ("2", 38), ("/", 42), ("ب", 46), ("(", 50)]
        glyphs = [glyph(t, x, 4, i + 1) for i, (t, x) in enumerate(seq)]
        text = "".join(t.text for t in ps._line_tokens(glyphs, ps.ReaderSettings()) if t is not None)
        self.assertEqual(text, "(ب/1752/1443)")
        seq = [("9", 0), ("7", 4), ("8", 8), ("-", 12), ("6", 16), ("0", 20), ("3", 24)]
        glyphs = [glyph(t, x, 4, i + 1) for i, (t, x) in enumerate(seq)]
        joined = "".join(t.text for t in ps._line_tokens(glyphs, ps.ReaderSettings(digit_run_joiners=("-",))) if t is not None)
        self.assertEqual(joined, "978-603")
        separate = "".join(t.text for t in ps._line_tokens(glyphs, ps.ReaderSettings()) if t is not None)
        self.assertEqual(separate, "603-978")
        # a Latin run is restored like a digit run
        latin = [glyph(t, x, 4, i + 1) for i, (t, x) in enumerate([("F", 0), ("D", 4), ("P", 8)])]
        self.assertEqual("".join(t.text for t in ps._line_tokens(latin, ps.ReaderSettings()) if t), "FDP")

    def test_geometry_space_rules(self):
        a = glyph("ب", 20, 5, 1)
        b = glyph("ت", 10, 5, 2)  # gap of 5 pt at size 14 > 0.3 * 14
        self.assertIn(None, ps._line_tokens([a, b], ps.ReaderSettings()))
        colon = glyph(":", 10, 3, 3)
        self.assertNotIn(None, ps._line_tokens([a, colon], ps.ReaderSettings()))  # no space before a colon
        colon_right = glyph(":", 20, 3, 4)
        digit = glyph("9", 10, 4, 5)
        self.assertIn(None, ps._line_tokens([colon_right, digit], ps.ReaderSettings()))  # a space after a colon

    def test_a_word_gap_after_a_straight_quote_is_a_space_only_when_the_quote_closes(self):
        # «قال "نص" ثم» drawn right to left with side-bearing around both quotes
        def text(gs):
            return "".join("·" if t is None else t.text for t in ps._line_tokens(gs, ps.ReaderSettings()))
        qaf, sp, opening, nun, closing, tha = (glyph("ق", 100, 6, 1), glyph(" ", 96, 3, 2, gid=3, status="space"), glyph('"', 90, 3, 3),
                                               glyph("ن", 78, 6, 4), glyph('"', 72, 3, 5), glyph("ث", 60, 6, 6))
        self.assertEqual(text([qaf, sp, opening, nun, closing, tha]), 'ق "ن"·ث')  # no space inside the opening quote
        self.assertEqual(text([glyph('"', 90, 3, 1), glyph("ن", 78, 6, 2)]), '"ن')  # a quote opening the line opens
        self.assertEqual(text([glyph("ق", 100, 6, 1), glyph('"', 88, 3, 2), glyph("ن", 76, 6, 3)]), 'ق"ن')  # set after a word gap: opens

    def test_overlapping_space_glyphs_are_one_space(self):
        s1 = glyph(" ", 10.0, 2.1, 1, gid=3, status="space")
        s2 = glyph(" ", 11.4, 2.1, 2, gid=3, status="space")  # starts inside s1
        s3 = glyph(" ", 20.0, 2.1, 3, gid=3, status="space")
        ps._drop_overlapping_spaces([s1, s2, s3])
        self.assertEqual([g.status for g in (s1, s2, s3)], ["space", "drop:duplicate_space", "space"])

    def test_spaces_of_a_neighbouring_baseline_are_not_duplicates(self):
        # two header cells side by side whose baselines differ by half a point: a space of the right cell (x 253.6)
        # must not swallow the spaces of the left cell drawn further left (x 73.0 and 148.3)
        right = glyph(" ", 253.63, 2.1, 34, gid=3, status="space", oy=134.58)
        left1 = glyph(" ", 73.0, 2.1, 77, gid=3, status="space", oy=135.08)
        left2 = glyph(" ", 148.27, 2.1, 65, gid=3, status="space", oy=135.08)
        ps._drop_overlapping_spaces([right, left1, left2])
        self.assertEqual([g.status for g in (right, left1, left2)], ["space", "space", "space"])
        over = glyph(" ", 149.0, 2.1, 66, gid=3, status="space", oy=135.08)  # starts inside left2: still one space
        ps._drop_overlapping_spaces([left2, over])
        self.assertEqual(over.status, "drop:duplicate_space")

    def test_space_covered_by_a_letter_beside_an_open_space_is_dropped(self):
        # «ذلك لا»: the space glyph after «ك» lies inside the box of «ك» (set back over it); the open space beside
        # it makes the one printed gap
        kaf = glyph("ك", 318.23, 7.62, 1130, gid=147)
        covered = glyph(" ", 318.23, 2.1, 1129, gid=3, status="space")
        open_space = glyph(" ", 316.13, 2.1, 1128, gid=3, status="space")
        lam_alef = glyph("لا", 311.40, 5.32, 1127, gid=176, status="repair:lam_alef")
        ps._drop_covered_spaces([kaf, covered, open_space, lam_alef])
        self.assertEqual((covered.status, open_space.status), ("drop:covered_space", "space"))
        line = ps.form_lines([kaf, covered, open_space, lam_alef])[0]
        self.assertEqual(line.text, "ك لا")
        # two spaces drawn side by side in the open stay two spaces
        dash = glyph("-", 329.59, 5.19, 372, gid=16)
        s1 = glyph(" ", 327.49, 2.1, 371, gid=3, status="space")
        s2 = glyph(" ", 324.63, 2.1, 370, gid=3, status="space")
        ta = glyph("ت", 320.81, 3.07, 369, gid=45)
        ps._drop_covered_spaces([dash, s1, s2, ta])
        self.assertEqual((s1.status, s2.status), ("space", "space"))
        # a covered space with no open space beside it is the only gap: kept
        lone = glyph(" ", 318.23, 2.1, 2, gid=3, status="space")
        ps._drop_covered_spaces([glyph("ك", 318.23, 7.62, 3, gid=147), lone, glyph("لا", 311.40, 5.32, 1, gid=176)])
        self.assertEqual(lone.status, "space")

    def test_tatweel_rule(self):
        self.assertEqual(ps.strip_decorative_tatweel("يقــرر"), ("يقرر", 1))
        self.assertEqual(ps.strip_decorative_tatweel("1447 هـ"), ("1447 هـ", 0))
        self.assertEqual(ps.strip_decorative_tatweel("(هـ/2280/1442)"), ("(هـ/2280/1442)", 0))
        self.assertEqual(ps.strip_decorative_tatweel("الـعــدل"), ("العدل", 2))

    def test_persian_forms(self):
        self.assertEqual(ps.normalize_text("کی"), "كي")


class ParserRulesTest(unittest.TestCase):
    def test_wrap_rule(self):
        self.assertTrue(vi._is_wrap("نص بلا نهاية", "تتمة"))
        self.assertTrue(vi._is_wrap("نص ينتهي بفاصلة منقوطة؛", "تتمة"))
        self.assertFalse(vi._is_wrap("جملة تامة.", "جملة جديدة"))
        self.assertFalse(vi._is_wrap("عنوان:", "نص"))
        self.assertFalse(vi._is_wrap("نص", "• عنوان"))
        self.assertFalse(vi._is_wrap("نص", "ثانياً/ فرع"))
        self.assertFalse(vi._is_wrap("نص", "راجع: (حرف أ)"))
        self.assertFalse(vi._is_wrap("نص", "1- بند"))

    def test_reference_pattern(self):
        for ref in ("(ب/1752/1443)", "(هـ/2280/1442)", "(أ/2771-2893/1442)"):
            self.assertIsNotNone(vi.RE_REF.fullmatch(ref), ref)
        self.assertIsNone(vi.RE_REF.search("(19)"))


class ModelTest(unittest.TestCase):
    H = [{"level": "letter", "label_ar": "حرف (ع)", "title_ar": "ع"}, {"level": "topic", "title_ar": "عقار"}]  # noqa: RUF012 - read only

    def test_see_also_matching_requires_a_unique_facet(self):
        f1 = facet("1", "عنوان أول", self.H + [{"level": "subtopic", "label_ar": "أولاً/", "title_ar": "ملكية"}], 0)
        f2 = facet("2", "عنوان ثان", self.H, 1)
        index = [("1", f1), ("2", f2)]
        self.assertEqual(vm._match_see_also("حرف ع/ عقار - ملكية - عنوان أول", index)[0], "1")
        self.assertEqual(vm._match_see_also("حرف ع/ عقار - عنوان ثان", index)[0], "2")
        self.assertIsNone(vm._match_see_also("حرف ع/ عقار", index))  # two candidates
        self.assertIsNone(vm._match_see_also("حرف ص/ صحة - عنوان", index))

    def test_keys_ids_and_filenames(self):
        self.assertEqual(vm.principle_id("Admin-principles-1443-v6", "101"), "Admin-principles-1443-v6:p101")
        self.assertEqual(vm.principle_id("Admin-principles-1443-v6", "101-dup2"), "Admin-principles-1443-v6:p101-dup2")
        self.assertEqual(vm.principle_filename("9"), "p009.md")
        self.assertEqual(vm.principle_filename("9-dup3"), "p009-dup3.md")
        self.assertEqual(sorted(["101-dup2", "9", "101"], key=vm.key_sort), ["9", "101", "101-dup2"])
        self.assertIsNone(vm.letter_slug("ء"))
        self.assertTrue(vm.RE_RULING_REF_ID.match("Admin-principles-1443-v6:r-b-1752-1443"))
        self.assertTrue(vm.RE_RULING_REF_ID.match("Admin-principles-1443-v6:r-a-2771-2893-1442"))

    def test_split_decision(self):
        ref_a = vi.RulingRef("(أ/100/1442)", "أ", "100", "1442", "page[1]:r1:c0:L1")
        ref_b = vi.RulingRef("(أ/200/1442)", "أ", "200", "1442", "page[1]:r2:c0:L1")
        p = vm.Principle("7")
        fa = facet("7", "أ", self.H, 0)
        fa.references = [ref_a]
        fb = facet("7", "ب", self.H, 1)
        fb.references = [ref_b]
        fb.facet = 2
        p.facets = [fa, fb]
        issue = {"issue_type": "identity", "location": "page[1]:r1:c0:L1, page[1]:r2:c0:L1", "note": "x"}
        p.open_issues = [issue]
        principles = {"7": p}
        created = vm.apply_split_decisions(principles, {"abc": {"resolution": "split"}}, "Admin-principles-1443-v6", lambda loc, t: "abc")
        self.assertEqual(created, ["7-dup2"])
        self.assertEqual([f.title_ar for f in principles["7"].facets], ["أ"])
        self.assertEqual([f.title_ar for f in principles["7-dup2"].facets], ["ب"])
        self.assertEqual(principles["7-dup2"].facets[0].facet, 1)
        self.assertEqual(principles["7"].open_issues, [])


class VerifierNegativePathTest(unittest.TestCase):
    """The verifier must reject corrupted copies of the sample vault; held and multi-file paths."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="principles-vault-neg-"))
        sample = em.load_yaml((ROOT / "tests" / "fixtures" / "samples" / "samples.yaml").read_text(encoding="utf-8"))["samples"][0]
        vid = sample["volume_id"]
        (cls.tmp / "config" / "volumes").mkdir(parents=True)
        shutil.copy(ROOT / sample["config"], cls.tmp / "config" / "volumes" / f"{vid}.yaml")
        shutil.copytree(ROOT / "config" / "vault_guide", cls.tmp / "config" / "vault_guide")
        (cls.tmp / "Input" / vid).mkdir(parents=True)
        shutil.copy(ROOT / sample["source"], cls.tmp / "Input" / vid / sample["stored_name"])
        cls.sample = sample
        cls.project = pipeline.Project(cls.tmp)
        cls.vid = vid
        pipeline.cmd_build(cls.project, [vid])
        cls.vb, _ = pipeline.build_volume_files(cls.project, vid)
        cls.files = vv.published_files(cls.project.vault / vid)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _fails(self, files: dict[str, str]) -> list[str]:
        return vv.content_checks(self.vb, files, self.project.vault, self.vid).failures()

    def _first(self):
        key = sorted(self.vb.principles, key=vm.key_sort)[0]
        rel = f"Principles/{vm.principle_filename(key)}"
        front, body = vv.split_front(self.files[rel])
        return key, rel, front, body

    def test_baseline_passes(self):
        self.assertEqual(self._fails(self.files), [])

    def test_wording_change_is_rejected(self):
        key, rel, front, body = self._first()
        para = em.md_escape(self.vb.principles[key].facets[0].wording_paragraphs[0])
        mutated = dict(self.files)
        mutated[rel] = "---\n" + front + "---\n" + body.replace(para, para + "x", 1)
        self.assertTrue(any(f.startswith("normalized source text") for f in self._fails(mutated)))

    def test_frontmatter_change_is_rejected(self):
        _key, rel, front, body = self._first()
        mutated = dict(self.files)
        mutated[rel] = "---\n" + front.replace('page_id: "', 'page_id: "G9', 1) + "---\n" + body
        self.assertTrue(any(f.startswith("frontmatter equals the records") for f in self._fails(mutated)))

    def test_duplicate_key_is_rejected(self):
        _key, rel, front, body = self._first()
        mutated = dict(self.files)
        mutated[rel] = "---\n" + front + 'principle_id: "x"\n' + "---\n" + body
        self.assertTrue(any(f.startswith("YAML parses") for f in self._fails(mutated)))

    def test_heading_change_is_rejected(self):
        key, rel, front, body = self._first()
        h1 = "# " + em.md_escape(self.vb.principles[key].title_ar or "")
        mutated = dict(self.files)
        mutated[rel] = "---\n" + front + "---\n" + body.replace(h1, h1 + "9", 1)
        self.assertTrue(any(f.startswith("body heading equals principle_title_ar") for f in self._fails(mutated)))

    def _topic_with_rows(self):
        """The first topic file holding a table row of the index, and that row."""
        for rel in sorted(k for k in self.files if k.startswith("topics/")):
            rows = [l for l in self.files[rel].split("\n") if l.startswith("| ") and "| GI" in l]
            if rows:
                return rel, rows[0]
        self.fail("no topic file with an index row")

    def test_topic_files_are_published(self):
        topics = [k for k in self.files if k.startswith("topics/")]
        self.assertTrue(topics)
        self.assertTrue(all(len(self.files[k].encode("utf-8")) <= em.NAV_MAX_BYTES for k in topics))

    def test_a_changed_topic_row_is_rejected(self):
        rel, row = self._topic_with_rows()
        mutated = dict(self.files)
        mutated[rel] = self.files[rel].replace(row, row.replace("| GI", "| GI9", 1), 1)
        self.assertTrue(any(f.startswith("each topic file holds exactly the index rows of its topic") for f in self._fails(mutated)))

    def test_a_missing_topic_file_is_rejected(self):
        rel, _row = self._topic_with_rows()
        mutated = {k: v for k, v in self.files.items() if k != rel}
        self.assertTrue(any(f.startswith("each topic file holds exactly the index rows of its topic") for f in self._fails(mutated)))

    def test_a_navigation_file_above_the_cap_is_rejected(self):
        rel, _row = self._topic_with_rows()
        mutated = dict(self.files)
        padding = "ن" * (em.NAV_MAX_BYTES // 2 + 1)  # two bytes each in UTF-8
        mutated[rel] = self.files[rel].replace("\n\n</div>\n", "\n\n" + padding + "\n\n</div>\n")
        self.assertTrue(any(f.startswith("every navigation file is at most") for f in self._fails(mutated)))

    def test_the_built_vault_is_clean(self):
        """Revision 28/11/2026-b (6): after a build the vault holds only the files its generated lists name."""
        rep = vv.Report()
        vv.check_clean_vault(self.project.vault, pipeline.published_lists(self.project), self.project.volume_ids(), rep)
        self.assertTrue(rep.ok, rep.failures())
        self.assertIn(f"{self.vid}/index.md", pipeline.published_lists(self.project))
        self.assertIn("principles.sqlite", pipeline.published_lists(self.project))
        for name in ("principles.jsonl", "principles.schema.json", "manifest.json"):  # revision 02/12/2026
            self.assertIn(name, pipeline.published_lists(self.project))
            self.assertTrue((self.project.vault / name).is_file())

    def test_build_and_verify_fail_on_a_stray_file_and_nothing_is_replaced(self):
        stray = self.project.vault / "desktop.ini"
        stray.write_text("[.ShellClassInfo]\n", encoding="utf-8")
        index = self.project.vault / self.vid / "index.md"
        before = index.stat().st_mtime_ns
        try:
            with self.assertRaises(SystemExit) as ctx:
                pipeline.cmd_build(self.project, [self.vid])
            self.assertIn("desktop.ini", str(ctx.exception))
            self.assertEqual(index.stat().st_mtime_ns, before)  # nothing published
            self.assertTrue(stray.exists())  # the build never deletes what it did not write
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertEqual(vv.cmd_verify(self.project, [self.vid], pipeline.build_volume_files), 1)
            self.assertIn("desktop.ini", out.getvalue())
        finally:
            stray.unlink()

    def test_the_build_puts_an_interrupted_swap_right_before_its_clean_vault_check(self):
        """A leftover swap folder of a configured volume is the pipeline's own: the build recovers it first (section 14);
        verify, which changes nothing, fails on it."""
        incoming, _replaced = pipeline.swap_names(self.project.vault / self.vid)
        (incoming / "Principles").mkdir(parents=True)
        (incoming / "Principles" / "p001.md").write_text("x\n", encoding="utf-8")
        try:
            rep = vv.Report()
            vv.check_clean_vault(self.project.vault, pipeline.published_lists(self.project), self.project.volume_ids(), rep)
            self.assertFalse(rep.ok)
            self.assertIn(incoming.name, "; ".join(rep.failures()))
            self.assertEqual(pipeline.cmd_build(self.project, [self.vid]), 0)
            self.assertFalse(incoming.exists())
        finally:
            shutil.rmtree(incoming, ignore_errors=True)

    def test_the_build_publishes_the_guide_and_pointer_files_at_the_vault_root(self):
        for name in GUIDE_NAMES:
            self.assertIn("AGENTS.md", (self.project.vault / name).read_text(encoding="utf-8"), name)
        self.assertIn("](AGENTS.md)", (self.project.vault / "README.md").read_text(encoding="utf-8"))

    def test_principle_files_carry_citations_and_shared_with(self):
        fronts = {rel: em.load_yaml(vv.split_front(t)[0]) for rel, t in self.files.items() if rel.startswith("Principles/")}
        self.assertTrue(all("citation_ar" in f and "citation_en" in f for f in fronts.values()))
        self.assertTrue(any(f.get("shared_with") for f in fronts.values()))

    def test_a_changed_citation_is_rejected(self):
        _key, rel, front, body = self._first()
        mutated = dict(self.files)
        mutated[rel] = "---\n" + front.replace('citation_ar: "', 'citation_ar: "x', 1) + "---\n" + body
        self.assertIn('citation_ar: "x', mutated[rel])
        self.assertTrue(any(f.startswith("citation strings equal their recomputation") for f in self._fails(mutated)))

    def test_a_changed_shared_with_is_rejected(self):
        rel = next(r for r in sorted(self.files) if r.startswith("Principles/") and "\nshared_with:\n" in self.files[r])
        front, body = vv.split_front(self.files[rel])
        mutated = dict(self.files)
        mutated[rel] = "---\n" + re.sub(r'(shared_with:\n- "[^"]*:)p', r"\1d", front, count=1) + "---\n" + body
        self.assertNotEqual(mutated[rel], self.files[rel])
        self.assertTrue(any(f.startswith("shared_with names the principles of the shared index rows") for f in self._fails(mutated)))

    def test_missing_repair_holds_the_principle(self):
        cfg = em.load_yaml((self.tmp / "config" / "volumes" / f"{self.vid}.yaml").read_text(encoding="utf-8"))
        for font in cfg["fonts"]:
            (font.get("glyph_repairs") or {}).pop(56, None)  # the head glyph of sad
        held_root = Path(tempfile.mkdtemp(prefix="principles-vault-held-"))
        try:
            (held_root / "config" / "volumes").mkdir(parents=True)
            (held_root / "config" / "volumes" / f"{self.vid}.yaml").write_text(em.dump_yaml(cfg), encoding="utf-8")
            (held_root / "Input" / self.vid).mkdir(parents=True)
            shutil.copy(self.tmp / "Input" / self.vid / self.sample["stored_name"], held_root / "Input" / self.vid / self.sample["stored_name"])
            project = pipeline.Project(held_root)
            vb, files = pipeline.build_volume_files(project, self.vid)
            self.assertTrue(vb.held)
            for n in vb.held:
                self.assertNotIn(f"Principles/{vm.principle_filename(n)}", files)
            self.assertIn("محجوز للمراجعة", files["index.md"])
            self.assertTrue(any(i["issue_type"] == "glyph" for i in vb.review))
            rep = vv.Report()
            vv.check_vault_files(files, rep, None, self.vid)
            self.assertTrue(any("U+FFFD" in f for f in rep.failures()))  # the verifier refuses the unrepaired copy
        finally:
            shutil.rmtree(held_root, ignore_errors=True)

    def test_second_identical_index_file_joins_sources(self):
        cfg = em.load_yaml((self.tmp / "config" / "volumes" / f"{self.vid}.yaml").read_text(encoding="utf-8"))
        first = next(e for e in cfg["source_files"] if e["kind"] == "index")
        second = dict(first)
        second.update({"stored_name": "Indexes-copy.pdf", "original_name": "Indexes-copy.pdf", "rank": 2})
        cfg["source_files"].append(second)
        root = Path(tempfile.mkdtemp(prefix="principles-vault-two-"))
        try:
            (root / "config" / "volumes").mkdir(parents=True)
            (root / "config" / "volumes" / f"{self.vid}.yaml").write_text(em.dump_yaml(cfg), encoding="utf-8")
            (root / "Input" / self.vid).mkdir(parents=True)
            src = self.tmp / "Input" / self.vid / self.sample["stored_name"]
            shutil.copy(src, root / "Input" / self.vid / self.sample["stored_name"])
            shutil.copy(src, root / "Input" / self.vid / "Indexes-copy.pdf")
            project = pipeline.Project(root)
            vb, files = pipeline.build_volume_files(project, self.vid)
            key = sorted(vb.principles, key=vm.key_sort)[0]
            self.assertEqual(vb.principles[key].extra_source_files, ["Indexes-copy.pdf"])
            self.assertNotIn("صيغة أخرى", files[f"Principles/{vm.principle_filename(key)}"])
            self.assertFalse(any(i["issue_type"] == "wording" for i in vb.review))
        finally:
            shutil.rmtree(root, ignore_errors=True)


class OcrHarnessTest(unittest.TestCase):
    def test_digit_whitelist_admits_the_printed_arabic_indic_digits(self):
        # the sample prints the number and page cells in Arabic-Indic digits (e.g. ١٧٧٧)
        for d in "0123456789٠١٢٣٤٥٦٧٨٩":
            self.assertIn(d, vv.OCR_DIGIT_WHITELIST)

    def test_ocr_command_carries_the_whitelist(self):
        cmd = vv.ocr_command("tesseract", Path("x.png"), 7, vv.OCR_DIGIT_WHITELIST)
        self.assertIn("tessedit_char_whitelist=" + vv.OCR_DIGIT_WHITELIST, cmd)
        self.assertEqual(cmd[cmd.index("--psm") + 1], "7")

    def test_ocr_text_drops_bidi_marks(self):
        # Tesseract wraps Arabic runs in U+200E/U+200F; they must never reach the YAML review records
        got = vv.ocr_text("‏(ب/‎١٧٥٢‏/1443)\n")
        self.assertEqual(got, "(ب/1752/1443)")
        em.dump_yaml({"ocr": got})

    def test_line_crop_stays_inside_the_cell(self):
        from types import SimpleNamespace as NS
        cell = NS(x0=100.0, y0=50.0, x1=300.0, y1=80.0)
        line = NS(x0=101.0, y0=51.0, x1=299.5, y1=60.0)
        self.assertEqual(vv.line_crop_rect(line, cell), (101.5, 51.5, 298.5, 63.0))


def _facet(block_index, file="a.pdf", title="t", paragraphs=("w.",), page=8, kind="entry"):
    return vm.Facet(facet=1, block_index=block_index, entry_kind=kind, title_ar=title, title_basis="bullet_title", hierarchy=[],
                    page_label="1", references=[], shared_with=[], pairing_basis=None, heading_locations=[], text_locations=[],
                    reference_locations=[], number_locations=[], wording_paragraphs=list(paragraphs), reference_line="",
                    see_also_text=None, see_also_target=None, see_also_path_ar=None, wrap_joins=[], page=page, file=file)


class CodeReviewFixesTest(unittest.TestCase):
    def test_key_helpers_on_a_non_matching_key(self):
        self.assertEqual(vm.key_suffix("12-dup2"), "-dup2")
        self.assertEqual(vm.key_suffix("abc"), "")
        with self.assertRaises(ValueError):
            vm.key_sort("abc")

    def test_cell_starting_with_a_pipe_is_escaped_once(self):
        self.assertEqual(em._cell("|x|y"), r"\|x\|y")

    def test_untitled_principle_heading_equals_its_frontmatter_title(self):
        cfg = {"volume_id": "Admin-principles-1443-v6", "collection_name_ar": "م", "collection_name_en": "C", "year_hijri": "1443", "volume_number": "6",
               "publisher_ar": "ن", "publisher_en": "P"}
        p = vm.Principle("57", [_facet(0, title=None, paragraphs=("القواعد المنظمة تعد من النظام العام؛ وللمحكمة أن تتصدى لها.",))])
        front = em.principle_front(cfg, p)
        body = em.principle_body(cfg, p)
        self.assertEqual(front["principle_title_ar"], "القواعد المنظمة تعد من النظام العام")
        self.assertEqual(body[0], "# " + front["principle_title_ar"])

    def test_relations_use_each_facet_own_file(self):
        from types import SimpleNamespace as NS
        primary = NS(file="a.pdf", blocks=[NS(continues_block=None, loc="page[8]:r1")])
        second = NS(file="b.pdf", blocks=[NS(continues_block=None, loc="page[8]:r1"), NS(continues_block=0, loc="page[8]:r2"),
                                          NS(continues_block=None, loc="page[8]:r3")])
        principles = {"1": vm.Principle("1", [_facet(0, "a.pdf")]),
                      "2": vm.Principle("2", [_facet(0, "b.pdf")]),
                      "3": vm.Principle("3", [_facet(1, "b.pdf")]),
                      "4": vm.Principle("4", [_facet(2, "b.pdf")])}
        vm.resolve_relations(principles, {"a.pdf": primary, "b.pdf": second}, "Admin-principles-1443-v6")
        rel = {k: sorted((r.relation, r.principle_key) for r in p.relations) for k, p in principles.items()}
        self.assertEqual(rel["1"], [])  # block 0 of a.pdf is not block 0 of b.pdf
        self.assertEqual(rel["2"], [("sibling_under_title", "3")])
        self.assertEqual(rel["3"], [("sibling_under_title", "2")])
        self.assertEqual(rel["4"], [])  # b.pdf block 2 exists only in the second file: no IndexError

    def test_continuation_only_from_the_page_just_before(self):
        from types import SimpleNamespace as NS
        blocks = [NS(page=10)]
        self.assertIs(vi.last_block_of_page(blocks, 10), blocks[0])
        self.assertIsNone(vi.last_block_of_page(blocks, 11))  # page 11 had no entry block

    def test_relations_check_reads_the_model(self):
        principles = {"1": vm.Principle("1", [_facet(0)], relations=[vm.Relation("2", "shared_index_entry")]),
                      "2": vm.Principle("2", [_facet(0)])}
        from types import SimpleNamespace as NS
        rep = vv.Report()
        vv.check_relations(NS(principles=principles, held=set(), vid="Admin-principles-1443-v6"), rep)
        self.assertFalse(rep.ok)
        principles["2"].relations.append(vm.Relation("1", "shared_index_entry"))
        rep = vv.Report()
        vv.check_relations(NS(principles=principles, held=set(), vid="Admin-principles-1443-v6"), rep)
        self.assertTrue(rep.ok, rep.failures())

    def test_mutation_test_without_a_published_wording(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        vb = NS(principles={"1": vm.Principle("1", [_facet(0, paragraphs=())])}, held=set())
        ok = vv.Report()
        with mock.patch.object(vv, "content_checks", return_value=ok):
            rep = vv.Report()
            vv.mutation_test(vb, {}, None, "v", rep)
        self.assertFalse(rep.ok)
        self.assertIn("no published principle with wording", rep.failures()[0])

class SecondReaderConfirmationTest(unittest.TestCase):
    """An OCR disagreement is settled automatically only when the second reader positively confirms the line."""

    PAGE = "1777 383 الإدارية حماماة بأتعاب كان النزاع متعلق إذا ،ةاماحم 1443/1752 ب"

    def test_digits_and_words_found_on_the_page_confirm_the_line(self):
        self.assertTrue(vv.second_reader_confirms("1777", self.PAGE))
        self.assertTrue(vv.second_reader_confirms("(ب/1752/1443)", self.PAGE))
        # the second reader joins a ruling reference into one token with its digits: "1443/1752ب"
        self.assertTrue(vv.second_reader_confirms("(ب/1752/1443)", "النزاع 1443/1752ب)"))
        # the second reader splits a word at a glyph it cannot decode: "قصوراً" arrives as "ق�صور ًا"
        self.assertTrue(vv.second_reader_confirms("قصوراً في التسبيب.", vv._norm_second_reader("التسبيب.  في  ق�صور ًا")))
        self.assertFalse(vv.second_reader_confirms("قصوراً", vv._norm_second_reader("ق�صور  التسبيب")))
        # «محاماة» rendered «حماماة» by the second reader: same letters in another order still confirms
        self.assertTrue(vv.second_reader_confirms("إذا كان النزاع متعلق بأتعاب محاماة", self.PAGE))

    def test_words_the_second_reader_ran_together(self):
        page = vv._norm_second_reader("الحكم تقديرهللبينات المقدمة النزاعيكون متعلقاً")
        self.assertTrue(vv.second_reader_confirms("الحكم تقديره للبينات المقدمة", page))
        self.assertTrue(vv.second_reader_confirms("النزاع يكون متعلقاً", page))
        # a short word is never confirmed from inside a longer token
        self.assertFalse(vv.second_reader_confirms("حمل", vv._norm_second_reader("تحمله الأعباء")))

    def test_a_missing_number_or_word_leaves_the_line_open(self):
        self.assertFalse(vv.second_reader_confirms("1778", self.PAGE))
        self.assertFalse(vv.second_reader_confirms("(ب/1752/1444)", self.PAGE))
        self.assertFalse(vv.second_reader_confirms("إذا كان الخلاف متعلق", self.PAGE))
        self.assertFalse(vv.second_reader_confirms("", self.PAGE))
        self.assertFalse(vv.second_reader_confirms("1777", ""))


class LayoutVariantsTest(unittest.TestCase):
    def test_ruling_references_with_a_two_letter_prefix(self):
        for ref, prefix, num, year in (("(ب/1752/1443)", "ب", "1752", "1443"), ("(د/س 710/1436)", "د/س", "710", "1436"),
                                       ("(أ/س2272/1437)", "أ/س", "2272", "1437"), ("(أ/2771-2893/1442)", "أ", "2771-2893", "1442")):
            m = vi.RE_REF.search(f"نص {ref}")
            self.assertIsNotNone(m, ref)
            self.assertEqual((m.group("prefix").replace(" ", ""), m.group("num"), m.group("year")), (prefix, num, year))
        self.assertEqual(vm.letter_slug_of_prefix("د/س"), "ds")
        self.assertEqual(vm.letter_slug_of_prefix("هـ"), "h2")
        self.assertEqual(vm.letter_slug_of_prefix("ه"), "h2")

    def test_a_truncated_trace_font_name_is_the_page_font_it_begins(self):
        fm = ps.FontMaps({}, {4: {"GESSTextUltraLight-UltraLight": [9], "AXtManal": [3]}})
        self.assertEqual(ps.page_font_name(fm, 4, "GESSTextUltraLight-Ultra"), "GESSTextUltraLight-UltraLight")
        self.assertEqual(ps.page_font_name(fm, 4, "AXtManal"), "AXtManal")
        self.assertEqual(ps.page_font_name(fm, 4, "Other"), "Other")


class LigatureContinuationTest(unittest.TestCase):
    def test_every_continuation_of_a_three_letter_ligature_is_dropped(self):
        def g(seq, gid, uni, text, x0, x1, status="cmap"):
            return ps.Glyph(139, seq, "AXtManal", gid, uni, text, x0, 0, x1, 10, x0, 8, 12, 1, status)
        glyphs = [g(1, 209, ord("ل"), "لله", 182.1, 190.2), g(2, -1, ord("ل"), "�", 182.1, 182.1, "unresolved:no_cmap_entry"),
                  g(3, -1, ord("ه"), "�", 182.1, 182.1, "unresolved:no_cmap_entry")]
        ps._drop_continuations(glyphs)
        self.assertEqual([x.status for x in glyphs[1:]], ["drop:ligature_continuation"] * 2)

    def test_continuations_of_a_repaired_glyph_are_absorbed_by_its_rule(self):
        def g(seq, gid, uni, text, x0, x1, status="cmap"):
            return ps.Glyph(100, seq, "AXtManalBold", gid, uni, text, x0, 0, x1, 10, x0, 8, 12, 1, status)
        glyphs = [g(1, 85, 0x651, "ِّ", 336.2, 336.2, "repair:mark"),
                  g(2, -1, 0x650, "�", 336.2, 336.2, "unresolved:no_cmap_entry"), g(3, -1, 0x631, "�", 336.2, 336.2, "unresolved:no_cmap_entry")]
        ps._drop_continuations(glyphs)
        self.assertEqual([x.status for x in glyphs[1:]], ["drop:ligature_continuation"] * 2)

    def test_a_mark_between_a_ligature_and_its_continuation(self):
        def g(seq, gid, uni, text, x0, x1, status="cmap"):
            return ps.Glyph(100, seq, "AXtManalBold", gid, uni, text, x0, 0, x1, 10, x0, 8, 12, 1, status)
        glyphs = [g(1, 85, 0x651, "ِّ", 336.2, 336.2, "repair:mark"), g(2, 204, ord("ي"), "ير", 331.1, 339.9),
                  g(3, 79, 0x64F, "ُ", 343.6, 343.6, "mark"), g(4, -1, ord("ر"), "�", 339.9, 339.9, "unresolved:no_cmap_entry")]
        glyphs = [glyphs[1], glyphs[0], glyphs[3]]  # ligature, its mark, then the continuation
        ps._drop_continuations(glyphs)
        self.assertEqual(glyphs[2].status, "drop:ligature_continuation")


class MarkPlacementTest(unittest.TestCase):
    """A zero-width mark is drawn away from its origin, which the text trace puts at the pen position between two
    letters: the mark belongs to the letter under its outline, and inside a ligature glyph to the letter whose part
    of the glyph holds it (pages 110, 125 and 173 of the 1443 index: «المُستند», «يتعيَّن», «تسلُّم»)."""

    @staticmethod
    def g(seq, gid, text, x0, x1, status="cmap", oy=479.93):
        return ps.Glyph(110, seq, "AXtManal", gid, ord(text[0]) if text else 0, text, x0, oy - 10, x1, oy + 3, x0, oy, 14.0, 1, status)

    def mark(self, seq, gid, text, ox, ink, oy=478.56):
        m = self.g(seq, gid, text, ox, ox, oy=oy)
        m.ink_x0, m.ink_x1 = ink
        return m

    def test_a_mark_whose_origin_touches_the_letter_on_its_left_goes_to_the_letter_under_its_outline(self):
        # «المُستند»: the damma's origin (248.06) lies inside the seen, its outline over the meem of «لم»
        glyphs = [self.g(1, 155, "ن", 235.34, 238.75), self.g(2, 103, "ت", 238.75, 241.61), self.g(3, 122, "س", 244.49, 248.10, "repair:head"),
                  self.mark(4, 79, "ُ", 248.06, (247.32, 250.83)), self.g(5, 180, "لم", 248.10, 252.09), self.g(6, 42, "ا", 252.09, 254.81)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, "المُستن")
        # «تسلُّم»: two separate glyphs; the damma+shadda's origin (220.74) lies inside the meem, its outline over the lam
        glyphs = [self.g(1, 153, "م", 215.54, 220.93), self.mark(2, 84, "ُّ", 220.74, (220.76, 223.51)), self.g(3, 149, "ل", 220.95, 223.34),
                  self.g(4, 122, "س", 226.22, 229.84, "repair:head"), self.g(5, 103, "ت", 229.84, 232.70)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, unicodedata.normalize("NFC", "تسلُّم"))

    def test_a_mark_inside_a_ligature_follows_the_letter_whose_part_holds_it(self):
        # «يتعيَّن»: the shadda+fatha stands over the right half of «ين», i.e. on the yaa
        glyphs = [self.g(1, 205, "ين", 332.62, 340.57), self.mark(2, 83, "َّ", 337.53, (337.52, 339.63)), self.g(3, 134, "ع", 340.57, 344.39),
                  self.g(4, 103, "ت", 344.39, 347.25), self.g(5, 74, "ي", 347.25, 350.38)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, unicodedata.normalize("NFC", "يتعيَّن"))
        # the same ligature with the mark over its left half: the mark follows the nun
        glyphs[1].ink_x0, glyphs[1].ink_x1 = 333.0, 335.0
        self.assertEqual(ps.form_lines(glyphs)[0].text, unicodedata.normalize("NFC", "يتعينَّ"))
        # a mark over the right arm of «لا» is the lam's
        glyphs = [self.g(1, 201, "لا", 365.69, 373.71), self.mark(2, 78, "َ", 370.15, (370.70, 372.71)), self.g(3, 58, "ط", 373.71, 380.79)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, "طلَا")

    def test_a_mark_over_the_first_quarter_of_a_tooth_ligature_is_the_tooth_letters(self):
        # the producer centres a mark on its letter's equal share of a ligature (every mark inside a ligature glyph
        # of the four indexes stands at 1/4 or 3/4 of its width). 1444 index page 27 draws the damma over the baa
        # of «بم» (crop: right of the meem loop, above the baa's dot): «بُمضي» as printed, not the usual «بمُضي»
        glyphs = [self.g(1, 164, "ي", 227.67, 233.32, oy=392.81), self.g(2, 166, "ض", 236.21, 241.85, "repair:head", oy=392.81),
                  self.g(3, 167, "بم", 241.85, 249.37, oy=392.81), self.mark(4, 79, "ُ", 246.44, (245.70, 249.21), oy=393.63)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, "بُمضي")
        # 1439-1441 index page 13: the shadda stands over the yaa's tooth of «ين» in «وبيّن»
        glyphs = [self.g(1, 205, "ين", 361.15, 369.10, oy=312.87), self.mark(2, 81, "ّ", 366.02, (366.06, 368.18), oy=313.17),
                  self.g(3, 43, "ب", 369.10, 372.25, oy=312.87), self.g(4, 72, "و", 372.25, 375.85, oy=312.87)]
        self.assertEqual(ps.form_lines(glyphs)[0].text, "وبيّن")

    def test_the_outline_of_a_zero_width_mark_is_read_from_the_embedded_font(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen

        def box(x0, y0, x1, y1):
            pen = TTGlyphPen(None)
            pen.moveTo((x0, y0)); pen.lineTo((x0, y1)); pen.lineTo((x1, y1)); pen.lineTo((x1, y0)); pen.closePath()
            return pen.glyph()
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder([".notdef", "beh", "damma"])
        fb.setupCharacterMap({0x0628: "beh", 0x064F: "damma"})
        fb.setupGlyf({".notdef": box(0, 0, 500, 700), "beh": box(20, 0, 480, 300), "damma": box(100, 700, 400, 900)})
        fb.setupHorizontalMetrics({".notdef": (500, 0), "beh": (500, 20), "damma": (0, 100)})
        fb.setupHorizontalHeader(ascent=900, descent=-200)
        fb.setupNameTable({"familyName": "MarkProbe", "styleName": "Regular"})
        fb.setupOS2()
        fb.setupPost()
        buf = io.BytesIO()
        fb.save(buf)
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_font(fontname="probe", fontbuffer=buf.getvalue())
        page.insert_text((100, 100), "\u0628\u064F\u0628", fontname="probe", fontsize=20)  # visual order: beh, damma at the pen, beh
        doc = pymupdf.open("pdf", doc.tobytes())
        glyphs = ps.page_glyphs(doc, 1, ps.load_font_maps(doc), {})
        mark = next(x for x in glyphs if x.text == "\u064F")
        self.assertEqual((mark.ox, round(mark.ink_x0, 2), round(mark.ink_x1, 2)), (110.0, 112.0, 118.0))
        # the damma is drawn over the right-hand beh (110-120), the first letter in reading order
        self.assertEqual(ps.form_lines(glyphs)[0].text, "بُب")


class LabelledNumberTest(unittest.TestCase):
    def test_a_decision_listed_in_the_principles_index_gets_its_own_identifier(self):
        self.assertEqual(vm.number_key("364"), "364")
        self.assertEqual(vm.number_key("قرار (1)"), "d1")
        self.assertIsNone(vm.number_key("مبدأ غير معروف (1)"))
        vid = "Admin-principles-1439-1441"
        self.assertEqual(vm.principle_id(vid, "d1"), "Admin-principles-1439-1441:d001")
        self.assertEqual(vm.principle_filename("d1"), "d001.md")
        self.assertEqual(vm.printed_number("d1"), "قرار (1)")
        self.assertEqual(em.p_id("d1"), "D0001")
        self.assertTrue(vm.RE_PRINCIPLE_ID.match("Admin-principles-1439-1441:d001"))
        self.assertLess(vm.key_sort("383"), vm.key_sort("d1"))  # principles first, then decisions


class EvidencePairingTest(unittest.TestCase):
    def test_other_listings_decide_which_reference_a_number_takes(self):
        refs = [("422", "1442"), ("4196", "1442")]
        evidence = {"327": {("4196", "1442")}, "370": {("422", "1442")}}
        self.assertEqual(vm._pair_by_evidence(["327", "370"], refs, evidence), [1, 0])
        # no or ambiguous evidence: positional, as printed
        self.assertEqual(vm._pair_by_evidence(["327", "370"], refs, {}), [0, 1])
        self.assertEqual(vm._pair_by_evidence(["327", "370"], refs, {"327": {("422", "1442"), ("4196", "1442")}}), [0, 1])
        self.assertEqual(vm._pair_by_evidence(["327", "370"], refs[:1], evidence), [0, 1])


class OrdinalTest(unittest.TestCase):
    def test_simple_compound_and_tens_ordinals_with_slash_or_colon(self):
        for line in ("أولاً/ عقد المحاماة:", "عاشراً/ التعويض:", "حادي عشر/ التعويض عن وضع اليد على أملاك الغير:",
                     "ثاني عشر/ التعويض عن حجز سيارة:", "تاسع عشر/ عقد الصيانة:", "ثانياً: تحديد الخبير:",
                     "العشرون/ عقود التوريد:", "الحادي والعشرون/ الضمان:", "حادي وعشرين/ عقد الاستثمار:",
                     "رابع وعشرين/ اللجنة المنصوص عليها في نظام المنافسات والمشتريات"):
            self.assertIsNotNone(vi.RE_ORDINAL_LINE.match(line), line)
        for line in ("ثانية الأحكام", "أول الأمر أن", "• تقدير التعويض:"):
            self.assertIsNone(vi.RE_ORDINAL_LINE.match(line), line)


class TableFrameTest(unittest.TestCase):
    def test_a_narrow_column_beyond_the_horizontal_rules_is_inside_the_table(self):
        # the rightmost column (x 394.7-412.8) has horizontal pieces shorter than the minimum ruling length:
        # the outermost vertical rules bound the table
        R = ps.Ruling
        rulings = [R(89, "h", 200.5, 60.5, 394.7, False, 1.5, (0, 0, 0)), R(89, "h", 226.6, 60.5, 394.7, False, 1.5, (0, 0, 0)),
                   R(89, "v", 61.3, 200.5, 226.6, False, 1.5, (0, 0, 0)), R(89, "v", 394.7, 200.5, 226.6, False, 1.5, (0, 0, 0)),
                   R(89, "v", 412.8, 200.5, 226.6, False, 1.5, (0, 0, 0))]
        glyph = ps.Glyph(89, 1, "AXtManal", 20, ord("1"), "1", 402.0, 208.0, 406.0, 220.0, 402.0, 218.0, 12.0, 0, "cmap")
        table = ps.segment_table(89, rulings, [glyph])
        self.assertEqual(table.outside, [])
        self.assertEqual(next(c.text_lines for c in table.rows[0].cells), ["1"])  # column 0 is the rightmost

    def test_the_rule_pieces_beside_a_one_line_row_keep_its_cells(self):
        # a three-column table drawn cell by cell: the vertical pieces beside the 16 pt row are shorter than the
        # minimum ruling length but continue the rules above and below, so that row keeps its three cells;
        # a short stroke on no rule (a 10 pt tick at x 300) is not a ruling
        doc = pymupdf.open()
        page = doc.new_page(width=480, height=400)
        xs, ys = (60, 170, 390, 415), (100, 126, 142, 172)
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y), color=(0, 0, 0), width=1.5)
        for top, bottom in itertools.pairwise(ys):
            for x in xs:
                page.draw_line((x, top + 0.75), (x, bottom - 0.75), color=(0, 0, 0), width=1.5)
        page.draw_line((300, 300), (300, 310), color=(0, 0, 0), width=1.0)
        rulings = ps.merge_rulings(ps.page_rulings(page))
        self.assertEqual(sorted(round(r.pos) for r in rulings if r.orientation == "v"), [60, 170, 390, 415])
        table = ps.segment_table(1, rulings, [])
        self.assertEqual([len(r.cells) for r in table.rows], [3, 3, 3])
        self.assertFalse(table.rows[1].full_width)
        self.assertEqual([(c.x0, c.x1) for c in table.rows[1].cells], [(390, 415), (170, 390), (60, 170)])


class DashWrapTest(unittest.TestCase):
    """§4 WRAP JOINING: a dash that the line break pushed to the start of a line continues the line above it."""

    CELL = ps.Cell(1, 3, 0, 100.0, 100.0, 300.0, 160.0)  # the «المبدأ» cell, x 100-300

    def cell_lines(self, last_x0: int) -> list[vi.SourceLine]:
        # line 1 runs right to left from x 296 to `last_x0`; line 2 opens with «- » under it
        first = [glyph("ب", x, 10, i, oy=120) for i, x in enumerate(range(286, last_x0 - 1, -12))]
        second = [glyph("-", 290, 6, 100, oy=140), glyph(" ", 286, 3, 101, gid=3, status="space", oy=140)]
        second += [glyph("ت", x, 10, 102 + i, oy=140) for i, x in enumerate(range(274, 200, -12))]
        out = []
        for k, l in enumerate(ps.form_lines(first + second)):
            sl = vi.SourceLine(1, 3, 0, k, l.text, 0.0, 0, 0)
            sl.room, sl.lead = vi._line_room(l, self.CELL.x0), vi._lead_width(l, ps.ReaderSettings().space_gap_ratio)
            out.append(sl)
        return out

    def test_a_full_line_forces_the_break_before_the_dash(self):
        full, nxt = self.cell_lines(102)  # line 1 ends 6 pt from the left rule: no room for «-» and a space
        self.assertTrue(nxt.text.startswith("- "))
        self.assertTrue(vi._break_forced(full, nxt))
        short, nxt = self.cell_lines(200)  # line 1 ends 102 pt from the left rule: the break was chosen
        self.assertFalse(vi._break_forced(short, nxt))
        nxt.k += 1  # not the printed line just below
        self.assertFalse(vi._break_forced(full, nxt))
        self.assertFalse(vi._break_forced(None, nxt))

    def test_a_forced_break_before_a_dash_is_a_wrap(self):
        # without geometric evidence a dash still opens a unit
        self.assertFalse(vi._is_wrap("نص بلا نهاية", "- تتمة"))
        self.assertFalse(vi._is_wrap("نص بلا نهاية", "– تتمة"))
        # the in-sentence separator and a step of a «راجع» path pushed to the next line by a full line
        self.assertTrue(vi._is_wrap("ليست عائدة لملكية المدعي", "– تقرير المحكمة الإدارية العليا", forced=True))
        self.assertTrue(vi._is_wrap("راجع: (حرف أ/ اختصاص - مخالفة المصلحة العامة", "- الحكم بعدم الاختصاص)", forced=True))
        # closing punctuation and the other unit markers still end the paragraph
        self.assertFalse(vi._is_wrap("جملة تامة.", "- بند", forced=True))
        self.assertFalse(vi._is_wrap("عنوان:", "- بند", forced=True))
        self.assertFalse(vi._is_wrap("نص", "• عنوان", forced=True))
        self.assertFalse(vi._is_wrap("نص", "1- بند", forced=True))
        self.assertFalse(vi._is_wrap("نص", "راجع: (حرف أ)", forced=True))


class LetterLabelTest(unittest.TestCase):
    def test_letter_label_with_or_without_a_colon(self):
        for t in ("حرف (أ)", "حرف (أ):", "حرف ( ت ) :", "حرف (هـ)"):
            self.assertIsNotNone(vi.RE_LETTER.match(t), t)
        self.assertIsNone(vi.RE_LETTER.match("حرف (أ) أتعاب"))


class PageClassTest(unittest.TestCase):
    def test_a_ruled_frame_without_text_is_a_drawing_not_a_table(self):
        from types import SimpleNamespace as NS
        empty = NS(rows=[NS(cells=[NS(lines=[], text_lines=[]), NS(lines=[], text_lines=[])])])
        self.assertEqual(vi.classify_page(empty, [], "basmala", has_images=False, has_drawings=True), "basmala")
        self.assertEqual(vi.classify_page(empty, [], None, has_images=False, has_drawings=True), "other")


class SummaryDifferencesTest(unittest.TestCase):
    def test_every_difference_of_a_row_is_listed(self):
        out = vi.summary_differences(["أجانب", "إجراءات إدارية", "إجراءات نظامية", "عقد"],
                                     ["أجانب", "الإجراءات الإدارية", "الإجراءات النظامية", "تعويض"])
        self.assertEqual(out, ["differ only by the article «ال»: «إجراءات إدارية» (summary) / «الإجراءات الإدارية» (detailed)، "
                               "«إجراءات نظامية» (summary) / «الإجراءات النظامية» (detailed)",
                               "only in the summary index: «عقد»", "only in the detailed index: «تعويض»"])
        self.assertEqual(vi.summary_differences(["أ", "ب"], ["أ", "ب"]), [])


class OcrSheetTest(unittest.TestCase):
    def item(self, loc, pub, ocr):
        return {"item_id": "x", "location": loc, "published": pub, "ocr": ocr}

    def test_causes(self):
        c = ocr_sheet.classify
        self.assertEqual(c(self.item("page[8]:r2:c2:L0", "1777", "11")), "digits")
        self.assertEqual(c(self.item("page[8]:r2:c0:L4", "(ب/1752/1443)", "(ب/ 5/1715)")), "reference_line")
        self.assertEqual(c(self.item("page[8]:r3:c0:L3", "المحاماة في حال كسب", "المحاماة # حال كسب")), "fi_ligature")
        self.assertEqual(c(self.item("page[9]:r4:c0:L1", "تعد من النظام العام. (أ/2054/1442)", "تعد من النظام العام. )15447/5104/1(")), "reference_digits")
        self.assertEqual(c(self.item("page[9]:r3:c0:L2", "دون طلب أو دفعٍ من قبل", "دون طلب أو دضع من قبل")), "other_letters")
        self.assertEqual(c(self.item("page[9]:r5:c0:L1", "القواعد المتعلقة", "")), "other_letters")

    def test_apply_into_empty_decisions(self):
        cfg = 'volume_id: "v"\nfonts: []\n\ndecisions: {}\n'
        out, added, skipped = ocr_sheet.merge_decisions(cfg, {"aa11": {"resolution": "keep", "decided_on": "06/11/2026", "note": "n"}})
        data = em.load_yaml(out)
        self.assertEqual(data["decisions"]["aa11"]["resolution"], "keep")
        self.assertEqual((added, skipped), (["aa11"], []))
        self.assertTrue(out.startswith('volume_id: "v"\nfonts: []\n'))  # the rest of the file is untouched

    def test_apply_keeps_existing_decisions(self):
        cfg = 'volume_id: "v"\ndecisions:\n  aa11:\n    resolution: "split"\n    decided_on: "01/11/2026"\nreader: {}\n'
        out, added, skipped = ocr_sheet.merge_decisions(cfg, {"aa11": {"resolution": "keep", "decided_on": "06/11/2026"},
                                                             "bb22": {"resolution": "keep", "decided_on": "06/11/2026"}})
        data = em.load_yaml(out)
        self.assertEqual(data["decisions"]["aa11"]["resolution"], "split")
        self.assertEqual(data["decisions"]["bb22"]["resolution"], "keep")
        self.assertEqual(data["reader"], {})
        self.assertEqual((added, skipped), (["bb22"], ["aa11"]))

    def test_apply_rejects_unknown_resolution(self):
        with self.assertRaises(ValueError):
            ocr_sheet.merge_decisions("decisions: {}\n", {"aa11": {"resolution": "ocr", "decided_on": "06/11/2026"}})

class ReferenceFontTest(unittest.TestCase):
    """A re-printed PDF ("Microsoft: Print To PDF") renames its fonts and drops most of their ToUnicode
    entries; a configured reference font with byte-identical outlines supplies the text."""

    PDFS = ROOT / "tests" / "fixtures" / "samples" / "pdfs"
    S1443 = PDFS / "Indexes-1443-v6.pdf"

    def test_font_base_strips_only_a_subset_tag(self):
        self.assertEqual(ps.font_base("UJLMPZ+AXtManal"), "AXtManal")
        self.assertEqual(ps.font_base("AXtManal"), "AXtManal")
        self.assertEqual(ps.font_base("CIDFont+F4"), "CIDFont+F4")  # "CIDFont" is not a six-capital subset tag

    def test_two_objects_of_one_font_on_a_page_resolve_when_they_agree(self):
        a = ps.FontObject(1, "MinionPro-Regular", "AAAAAA+MinionPro-Regular", "Identity-H", {3: " ", 5: "1"}, "identity", [64])
        b = ps.FontObject(2, "MinionPro-Regular", "BBBBBB+MinionPro-Regular", "Identity-H", {3: " ", 5: "7"}, "identity", [64])
        fm = ps.FontMaps({1: a, 2: b}, {64: {"MinionPro-Regular": [1, 2]}})
        self.assertEqual(ps.resolve_glyph_text(fm, 64, "MinionPro-Regular", 3), (" ", "cmap"))
        self.assertEqual(ps.resolve_glyph_text(fm, 64, "MinionPro-Regular", 5)[1], "unresolved:ambiguous_font_object")

    def test_reference_text_is_used_only_after_the_own_cmap(self):
        own = ps.FontObject(1, "CIDFont+F4", "CIDFont+F4", "Identity-H", {5: "ب"}, "identity", [7])
        fm = ps.FontMaps({1: own}, {7: {"CIDFont+F4": [1]}}, reference={"CIDFont+F4": {5: "x", 6: "ت"}})
        self.assertEqual(ps.resolve_glyph_text(fm, 7, "CIDFont+F4", 5), ("ب", "cmap"))
        self.assertEqual(ps.resolve_glyph_text(fm, 7, "CIDFont+F4", 6), ("ت", "cmap_reference"))
        self.assertEqual(ps.resolve_glyph_text(fm, 7, "CIDFont+F4", 9)[1], "unresolved:no_cmap_entry")

    def test_discovery_matches_fonts_by_identical_outlines_only(self):
        import pymupdf
        doc = pymupdf.open(str(self.S1443))
        cand = ps.ReferenceCandidate("self", str(self.S1443), {("AXtManal", 42): ps.RepairRule("ا", "alef_body")})
        refs, inherited, summary = ps.discover_references(doc, [cand])
        # every font is found in itself, and only in itself: a different typeface never qualifies
        for row in summary:
            self.assertEqual([s.split(" (")[0] for s in row["same_font_in"]], [f"self:{row['font']}"])
        self.assertGreater(len(refs["AXtManal"]), 100)
        self.assertEqual(inherited[("AXtManal", 42)].role, "alef_body")
        self.assertNotIn(42, refs["AXtManal"])  # a repaired glyph is inherited as a repair, never as plain text
        self.assertEqual(ps.discover_references(doc, []), ({}, {}, []))

    def test_text_drawn_outside_the_page_is_not_read(self):
        import pymupdf
        doc = pymupdf.open(str(self.PDFS / "pr year 1444 orginal export.pdf"))
        # page 3 (the basmala) carries a copy of the cataloging text placed beyond the right edge of the page
        self.assertEqual(ps.page_glyphs(doc, 3, ps.load_font_maps(doc), {}, ps.ReaderSettings()), [])
        self.assertGreater(ps.off_page_glyphs(doc[2]), 100)
        self.assertEqual(ps.off_page_glyphs(doc[1]), 0)

    def test_vector_drawn_bullet_is_read_as_a_bullet(self):
        import pymupdf
        reprint = self.PDFS / "reprint-1444-print-to-pdf.pdf"
        doc = pymupdf.open(str(reprint))
        original = pymupdf.open(str(self.PDFS / "pr year 1444 orginal export.pdf"))
        for pno in range(7, 14):
            glyphs = ps.page_glyphs(doc, pno, ps.load_font_maps(doc), {}, ps.ReaderSettings())
            bullets = [g for g in glyphs if g.status == "vector_bullet"]
            self.assertTrue(all(g.text == "•" for g in bullets))
            # the original export of the same pages draws each bullet as a glyph: the counts agree page by page
            in_original = [g for g in ps.page_glyphs(original, pno, ps.load_font_maps(original), {}, ps.ReaderSettings()) if g.text == "•"]
            self.assertEqual(len(bullets), len(in_original), f"page {pno}")
        # a PDF that draws its bullets as glyphs gets no second, vector bullet
        orig = pymupdf.open(str(self.S1443))
        g1443 = ps.page_glyphs(orig, 8, ps.load_font_maps(orig), {}, ps.ReaderSettings())
        self.assertEqual([g for g in g1443 if g.status == "vector_bullet"], [])


class SimpleFontUnitTest(unittest.TestCase):
    """A simple (single-byte) font's ToUnicode CMap is keyed by character code, while the text trace reports the
    glyph id of the embedded program; the reader re-keys it through the font's encoding and its program's glyph names."""

    @staticmethod
    def _simple_cff_font_pdf(code: int = 0x22, uni: str = "0022", glyph_names=(".notdef", "quotedbl"), encoding: str = "/WinAnsiEncoding"):
        import pymupdf
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.t2CharStringPen import T2CharStringPen

        fb = FontBuilder(1000, isTTF=False)
        fb.setupGlyphOrder(list(glyph_names))
        strings = {}
        for n in glyph_names:
            pen = T2CharStringPen(300, None)
            if n != ".notdef":
                pen.moveTo((50, 500)); pen.lineTo((100, 500)); pen.lineTo((100, 700)); pen.lineTo((50, 700)); pen.closePath()
            strings[n] = pen.getCharString()
        fb.setupCFF("TestFont", {"FullName": "TestFont"}, strings, {})
        fb.setupHorizontalMetrics({n: (300, 0) for n in glyph_names})
        cff = fb.font["CFF "].compile(fb.font)
        doc = pymupdf.open()
        page = doc.new_page()

        def obj(src: str, stream: bytes | None = None) -> int:
            x = doc.get_new_xref()
            doc.update_object(x, src)
            if stream is not None:
                doc.update_stream(x, stream)
            return x

        prog = obj("<</Subtype/Type1C>>", cff)
        tu = obj("<<>>", (f"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
                          f"1 begincodespacerange <00> <FF> endcodespacerange\n1 beginbfchar <{code:02X}> <{uni}> endbfchar\n"
                          f"endcmap CMapName currentdict /CMap defineresource pop end end").encode())
        fd = obj(f"<</Type/FontDescriptor/FontName/ABCDEF+TestFont/Flags 32/FontBBox[0 -200 1000 800]/ItalicAngle 0/Ascent 800"
                 f"/Descent -200/CapHeight 700/StemV 80/FontFile3 {prog} 0 R>>")
        font = obj(f"<</Type/Font/Subtype/Type1/BaseFont/ABCDEF+TestFont{'/Encoding' + encoding if encoding else ''}/FirstChar {code}/LastChar {code}"
                   f"/Widths[300]/FontDescriptor {fd} 0 R/ToUnicode {tu} 0 R>>")
        contents = obj("<<>>", f"BT /F1 14 Tf 100 100 Td <{code:02X}> Tj ET".encode())
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {font} 0 R>>>>")
        return pymupdf.open("pdf", doc.tobytes())

    def test_simple_font_text_is_keyed_by_glyph_id(self):
        doc = self._simple_cff_font_pdf()
        fm = ps.load_font_maps(doc)
        (font,) = fm.fonts.values()
        self.assertEqual((font.kind, font.cmap), ("simple", {1: '"'}))  # code 0x22 -> /quotedbl -> glyph id 1
        glyphs = ps.page_glyphs(doc, 1, fm, {}, ps.ReaderSettings())
        self.assertEqual([(g.gid, g.text, g.status) for g in glyphs], [(1, '"', "cmap")])

    def test_inline_encoding_differences_rename_a_code(self):
        # an encoding dictionary written inline in the font: /Differences give code 0x41 the glyph /quotedbl
        doc = self._simple_cff_font_pdf(code=0x41, encoding="<</Type/Encoding/BaseEncoding/WinAnsiEncoding/Differences[65/quotedbl]>>")
        fm = ps.load_font_maps(doc)
        (font,) = fm.fonts.values()
        self.assertEqual(font.cmap, {1: '"'})

    def test_two_font_objects_that_disagree_take_the_drawing_objects_text(self):
        # one font name, two objects on a page: a CID subset (gid 1 = space) and a simple subset (gid 1 = quotedbl)
        cid = ps.FontObject(1, "MinionPro-Regular", "BMYXJL+MinionPro-Regular", "Identity-H", {1: " ", 116: "•"}, "identity", [105])
        simple = ps.FontObject(2, "MinionPro-Regular", "BMYXJL+MinionPro-Regular", "WinAnsiEncoding", {1: '"'}, "simple", [105])
        fm = ps.FontMaps({1: cid, 2: simple}, {105: {"MinionPro-Regular": [1, 2]}})
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, '"'), ('"', "cmap_drawing_object"))
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, " ")[0], " ")
        # a decoded text that neither object gives never becomes the reading
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, "x")[1], "unresolved:ambiguous_font_object")
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1)[1], "unresolved:ambiguous_font_object")

    def test_a_ligature_glyph_whose_engine_text_is_its_first_character_resolves(self):
        # two subsets of one Arabic font; only one maps the lam-alef ligature glyph, and the engine reports «ل» for it
        a = ps.FontObject(1, "AXtManal", "AAAAAA+AXtManal", "Identity-H", {176: "لا"}, "identity", [8])
        b = ps.FontObject(2, "AXtManal", "BBBBBB+AXtManal", "Identity-H", {3: "ب"}, "identity", [8])
        fm = ps.FontMaps({1: a, 2: b}, {8: {"AXtManal": [1, 2]}})
        self.assertEqual(ps.resolve_glyph_text(fm, 8, "AXtManal", 176, "ل"), ("لا", "cmap"))
        self.assertEqual(ps.resolve_glyph_text(fm, 8, "AXtManal", 176, "x")[1], "unresolved:ambiguous_font_object")

    def test_a_simple_font_without_an_encoding_stays_keyed_by_code(self):
        # no /Encoding: the program's built-in encoding applies, not StandardEncoding, so no glyph id is proven
        doc = self._simple_cff_font_pdf(code=0x41, encoding="")
        fm = ps.load_font_maps(doc)
        (font,) = fm.fonts.values()
        self.assertEqual(font.cmap, {0x41: '"'})

    def test_type3_font_without_a_glyph_program_keeps_its_code_keyed_text(self):
        # a Type3 font draws each code with a content-stream procedure: there is no embedded program whose glyph
        # names would prove a glyph id, and the text trace reports the character code itself (0x41 = 65)
        import pymupdf

        doc = pymupdf.open()
        page = doc.new_page()

        def obj(src: str, stream: bytes | None = None) -> int:
            x = doc.get_new_xref()
            doc.update_object(x, src)
            if stream is not None:
                doc.update_stream(x, stream)
            return x

        proc = obj("<<>>", b"500 0 0 0 400 600 d1 0 0 400 600 re f")
        tu = obj("<<>>", (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Adobe-Identity-UCS def "
                          b"/CMapType 2 def\n1 begincodespacerange <00> <FF> endcodespacerange\n1 beginbfchar <41> <0628> endbfchar\n"
                          b"endcmap CMapName currentdict /CMap defineresource pop end end"))
        font = obj(f"<</Type/Font/Subtype/Type3/Name/T3Test/BaseFont/T3Test/FontBBox[0 0 1000 1000]/FontMatrix[0.001 0 0 0.001 0 0]"
                   f"/CharProcs<</box {proc} 0 R>>/Encoding<</Type/Encoding/Differences[65/box]>>/FirstChar 65/LastChar 65"
                   f"/Widths[500]/ToUnicode {tu} 0 R/Resources<<>>>>")
        contents = obj("<<>>", b"BT /F1 14 Tf 100 100 Td <41> Tj ET")
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {font} 0 R>>>>")
        doc = pymupdf.open("pdf", doc.tobytes())
        fm = ps.load_font_maps(doc)
        (obj3,) = fm.fonts.values()
        self.assertEqual((obj3.kind, obj3.cmap), ("simple", {65: "ب"}))
        glyphs = ps.page_glyphs(doc, 1, fm, {}, ps.ReaderSettings())
        self.assertEqual([(g.gid, g.text, g.status) for g in glyphs], [(65, "ب", "cmap")])

    def test_simple_font_glyph_texts_fall_back_to_codes_only_without_a_readable_program(self):
        # no embedded program: no glyph id is proven, the code-keyed map is kept as it is
        doc = self._simple_cff_font_pdf()
        (xref,) = [x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, "Subtype") == ("name", "/Type1")]
        doc.xref_set_key(int(doc.xref_get_key(xref, "FontDescriptor")[1].split()[0]), "FontFile3", "null")
        self.assertEqual(ps.simple_font_glyph_texts(doc, xref, {0x22: '"', 0x20: " "}), {0x22: '"', 0x20: " "})
        # a readable program: only the proven glyph ids, never a code-keyed entry mixed in
        doc = self._simple_cff_font_pdf()
        self.assertEqual(ps.simple_font_glyph_texts(doc, xref, {0x22: '"', 0x20: " "}), {1: '"'})

    def test_an_object_without_the_glyph_does_not_let_the_other_objects_text_win_over_the_traced_text(self):
        # the simple object's map has no entry for gid 1 (its glyph ids could not all be proven), the CID object's
        # gid 1 is a space; the engine decoded '"' for the glyph, so the space object did not draw it
        cid = ps.FontObject(1, "MinionPro-Regular", "BMYXJL+MinionPro-Regular", "Identity-H", {1: " "}, "identity", [105])
        simple = ps.FontObject(2, "MinionPro-Regular", "BMYXJL+MinionPro-Regular", "WinAnsiEncoding", {}, "simple", [105])
        fm = ps.FontMaps({1: cid, 2: simple}, {105: {"MinionPro-Regular": [1, 2]}})
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, '"'), (None, "unresolved:ambiguous_font_object"))
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, ps.REPLACEMENT)[1], "unresolved:ambiguous_font_object")
        # the traced text is the one object's text: that object drew it
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1, " "), (" ", "cmap"))
        # without a traced text the only text found is still taken; objects that all map the glyph alike always agree
        self.assertEqual(ps.resolve_glyph_text(fm, 105, "MinionPro-Regular", 1), (" ", "cmap"))
        both = ps.FontMaps({1: cid, 2: ps.FontObject(2, "MinionPro-Regular", "X", "WinAnsiEncoding", {1: " "}, "simple", [105])},
                           {105: {"MinionPro-Regular": [1, 2]}})
        self.assertEqual(ps.resolve_glyph_text(both, 105, "MinionPro-Regular", 1, '"'), (" ", "cmap"))

    def test_word_gap_after_a_closing_quotation_mark_is_a_space(self):
        # right to left: «ر» «"» then, a word gap to the left, the page number «464»
        line = ps.form_lines([glyph("ر", 204.0, 4.0, 1), glyph('"', 200.0, 3.8, 2, font="MinionPro-Regular"),
                              glyph("4", 160.0, 5.0, 3), glyph("6", 155.0, 5.0, 4), glyph("4", 150.0, 5.0, 5)])
        self.assertEqual([l.text for l in line], ['ر" 464'])
        # a quotation mark touching the punctuation after it gets no space (no space glyph is drawn)
        line = ps.form_lines([glyph("ب", 307.8, 7.2, 1), glyph('"', 303.35, 4.45, 2, font="MinionPro-Regular"), glyph("؛", 300.3, 3.05, 3)])
        self.assertEqual([l.text for l in line], ['ب"؛'])


class IndexStructureTest(unittest.TestCase):
    """Rows and cells whose printed structure the parser must keep: a wrapped outline item, an opener printed as a
    closed sentence above its own bullet title, rows without a title of their own under a title printed above, and
    a shared row of one sentence per number."""

    H = vi.Hierarchy(letter="ت", letter_label="حرف (ت)", topic="تعويض", subtopic_label="خامساً/", subtopic_title="المسؤولية التقصيرية")

    @staticmethod
    def line(text: str, k: int = 0, bold: float = 0.0) -> vi.SourceLine:
        return vi.SourceLine(20, 1, 0, k, text, bold, 0, 0)

    def block(self, title=None, title_lines=(), wording=(), hierarchy=None) -> vi.EntryBlock:
        b = vi.EntryBlock(20, 1, "entry", hierarchy or self.H, title_ar=title, title_basis="bullet_title" if title else "none")
        b.title_lines = [self.line(t, k, 1.0) for k, t in enumerate(title_lines)]
        b.wording_lines = [self.line(t, k + len(title_lines)) for k, t in enumerate(wording)]
        return b

    def test_a_wrapped_outline_item_is_one_item(self):
        item = "رابعاً/ خروج الدعاوى المتعلقة بالأوقاف التي تقوم بنظارتها الهيئة العامة للأوقاف عن اختصاص"
        self.assertTrue(vi.outline_wraps(item, 0.0, "المحاكم الإدارية.", 0.0))
        self.assertFalse(vi.outline_wraps(item, 0.0, "أوقاف", 1.0))  # a topic title is set in the title font
        self.assertFalse(vi.outline_wraps("ثانياً/ النظام الحاكم للأوقاف.", 0.0, "المحاكم الإدارية.", 0.0))  # the item closed
        self.assertFalse(vi.outline_wraps(item, 0.0, "خامساً/ أثر ذلك.", 0.0))  # the next item

    def test_an_opener_printed_as_a_sentence_ends_before_its_bullet_title(self):
        texts = ["سابعاً/ مدة العقد.", "• أثر انتهاء مدة العقد على انتهاء العلاقة العقدية:", "انتهاء مدة العقد لا يعني بالضرورة انتهاء العلاقة العقدية."]
        self.assertEqual(vi.opener_end(texts, 0), 0)
        self.assertEqual(vi.opener_end(["أولاً/ المختص بالفصل في منازعاتها:", "الفصل في النزاع."], 0), 0)
        self.assertEqual(vi.opener_end(["ثاني عشر/ التعويض عن حجز", "سيارة:", "نص."], 0), 1)  # a wrapped opener
        self.assertIsNone(vi.opener_end(["أولاً/ المختص بالفصل", "نص بلا نقطتين"], 0))
        # a dash item that is not a title (its run closes with «.», not «:») does not end an opener printed as a sentence
        self.assertIsNone(vi.opener_end(["ثالثاً/ يعد القرار نهائياً.", "- أول البنود.", "- ثاني البنود."], 0))
        self.assertEqual(vi.opener_end(["سابعاً/ مدة العقد.", "- أثر انتهاء مدة", "العقد:", "نص."], 0), 0)  # a wrapped dash title

    def test_a_row_without_a_title_takes_the_nearest_heading_printed_above_it(self):
        # 1442 index p.20: «• ركن الضرر:», then «- الأصل فيه:» (31) with the untitled row 169 below it, then
        # «- ثبوته:» (18) with the untitled «راجع» row 141 below it
        bullet = self.block("ركن الضرر", ["• ركن الضرر:"], ["الضرر العام هو الذي يصيب أشخاصاً غير محددين."])
        dash_title = self.block("الخطأ في تطبيق المسؤولية", ["- الخطأ في تطبيق المسؤولية:"],
                                ["- الخطأ في تطبيق أركان المسؤولية التقصيرية يعتبر من قبيل الخطأ في", "تطبيق النظام. (ج/1625/1440)"])
        dash_row = self.block(wording=["- الخطأ في تطبيق أركان المسؤولية التقصيرية وتقدير التعويض فيها يعتبر"])
        see_also = self.block(wording=["راجع: (حرف د/ دعوى - الحكم في الدعوى - إغفال مستند تحقق ركن", "الضرر في المسؤولية) (ب/1266/1440)"])
        plain = self.block(wording=["الأصل في التعويض أن يكون عن الضرر المباشر للفعل الضار."])
        # one rule for every kind of row: the nearest heading above it in the same block chain, the dash sub-heading
        # when there is one, else the bullet title
        self.assertEqual(vi.title_source([bullet, dash_title], dash_row), 1)
        self.assertEqual(vi.title_source([bullet, dash_title], see_also), 1)
        self.assertEqual(vi.title_source([bullet, dash_title], plain), 1)
        self.assertEqual(vi.title_source([bullet], dash_row), 0)
        self.assertEqual(vi.title_source([bullet], see_also), 0)
        self.assertEqual(vi.title_source([bullet], plain), 0)
        # a row that took a heading passes it on: the next untitled row takes the same heading
        inherited = self.block(wording=["نص."])
        inherited.title_ar, inherited.title_basis, inherited.continues_block = "الخطأ في تطبيق المسؤولية", "bullet_title", 1
        self.assertEqual(vi.title_source([bullet, dash_title, inherited], plain), 2)
        # else the sub-topic: a block titled by its sub-topic line
        sub = self.block(wording=["نص."])
        sub.title_ar, sub.title_basis = self.H.subtopic_title, "subtopic_line"
        self.assertEqual(vi.title_source([sub], plain), 0)
        # untitled rows above are passed over to the nearest heading
        self.assertEqual(vi.title_source([bullet, self.block(wording=["نص."])], plain), 0)
        # never across a sub-topic; nothing above in the chain leaves the heading to the wording
        other = vi.Hierarchy(**{**vars(self.H), "subtopic_label": "سادساً/", "subtopic_title": "التعويض عن القرارات"})
        self.assertIsNone(vi.title_source([bullet, dash_title], self.block(wording=["- الخطأ في تطبيق القواعد يعتبر"], hierarchy=other)))
        self.assertIsNone(vi.title_source([bullet], self.block(wording=["راجع: (حرف د/ دعوى)"], hierarchy=other)))
        self.assertIsNone(vi.title_source([bullet], self.block(wording=["نص."], hierarchy=other)))
        self.assertIsNone(vi.title_source([self.block(wording=["نص."])], plain))
        # a row with its own title or opener takes none
        self.assertIsNone(vi.title_source([bullet], dash_title))

    def test_each_number_of_a_shared_row_takes_the_sentence_its_reference_closes(self):
        from types import SimpleNamespace as NS
        H = vi.Hierarchy(letter="أ", letter_label="حرف (أ)", topic="أتعاب محاماة", subtopic_label="أولاً/", subtopic_title="المختص بالفصل في منازعاتها")

        def ref(prefix, number, year, loc):
            return vi.RulingRef(f"({prefix}/{number}/{year})", prefix, number, year, loc)

        first = "الفصل في النزاع بين المحامي وموكله حول أتعاب المحاماة ينعقد للجهة القضائية التي فصلت في المنازعة محل الأتعاب."
        second = "الفصل في النزاع حول أتعاب المحاماة ينعقد للمحكمة التي نظرت القضية محل الأتعاب."
        shared = vi.EntryBlock(4, 2, "entry", H, title_ar=H.subtopic_title, title_basis="subtopic_line", wording_paragraphs=[first, second],
                               paragraph_references=[[0], [1]], paragraph_locs=[["page[4]:r2:c0:L1", "page[4]:r2:c0:L2"], ["page[4]:r2:c0:L3", "page[4]:r2:c0:L4"]],
                               references=[ref("ب", "2664", "1441", "page[4]:r2:c0:L2"), ref("ج", "1431", "1442", "page[4]:r2:c0:L4")],
                               numbers=["150", "240"], labels=["807", "1264"])
        alone_150 = vi.EntryBlock(4, 3, "entry", H, title_ar="t", title_basis="bullet_title", wording_paragraphs=["نص."], paragraph_references=[[0]],
                                  references=[ref("ج", "2664", "1441", "page[4]:r3:c0:L1")], numbers=["150"], labels=["807"])
        alone_240 = vi.EntryBlock(4, 4, "entry", H, title_ar="t", title_basis="bullet_title", wording_paragraphs=["نص آخر."], paragraph_references=[[0]],
                                  references=[ref("د", "1431", "1442", "page[4]:r4:c0:L1")], numbers=["240"], labels=["1264"])
        principles, _ = vm.build_principles(NS(file="a.pdf", blocks=[shared, alone_150, alone_240]), "Admin-principles-1442")
        f150, f240 = principles["150"].facets[0], principles["240"].facets[0]
        self.assertEqual((f150.wording_paragraphs, f150.reference_line), ([first], "(ب/2664/1441)"))
        self.assertEqual((f240.wording_paragraphs, f240.reference_line), ([second], "(ج/1431/1442)"))
        self.assertEqual(f240.text_locations, ["page[4]:r2:c0:L3", "page[4]:r2:c0:L4"])
        # numbers listed in the other order than their sentences: the other listings still decide
        swapped = vi.EntryBlock(4, 2, "entry", H, title_ar=H.subtopic_title, title_basis="subtopic_line", wording_paragraphs=[first, second],
                                paragraph_references=[[0], [1]], paragraph_locs=[["a"], ["b"]], references=list(shared.references),
                                numbers=["240", "150"], labels=["1264", "807"])
        principles, _ = vm.build_principles(NS(file="a.pdf", blocks=[swapped, alone_150, alone_240]), "Admin-principles-1442")
        self.assertEqual(principles["150"].facets[0].wording_paragraphs, [first])
        self.assertEqual(principles["240"].facets[0].wording_paragraphs, [second])
        # no other listing confirms the pairing: every number keeps the whole row, as printed
        principles, _ = vm.build_principles(NS(file="a.pdf", blocks=[shared]), "Admin-principles-1442")
        self.assertEqual(principles["150"].facets[0].wording_paragraphs, [first, second])
        self.assertEqual(principles["240"].facets[0].reference_line, "(ب/2664/1441) (ج/1431/1442)")


class RulingReferenceFormsTest(unittest.TestCase):
    """Ruling references as the indexes print them (vault check of 28/11/2026): every printed form is collected,
    separated from its wording line, kept verbatim, and paired by the volume's rulings index."""

    def test_a_tail_glyph_inside_a_table_cell_does_not_open_a_space(self):
        # page 78 of the 1439-1441 index prints «(ي/س٧١٠/١٤٣٦)»: the س head (389.27-393.16) and its silent tail
        # (384.16-389.27) touch the digit run (379.30-384.16)
        R = ps.Ruling
        rulings = [R(78, "h", 160.0, 300.0, 420.0, False, 1.0, (0, 0, 0)), R(78, "h", 190.0, 300.0, 420.0, False, 1.0, (0, 0, 0)),
                   R(78, "v", 300.0, 160.0, 190.0, False, 1.0, (0, 0, 0)), R(78, "v", 420.0, 160.0, 190.0, False, 1.0, (0, 0, 0))]
        spec = [("(", 404.64, 409.65, "cmap"), ("ي", 398.41, 404.64, "cmap"), ("/", 393.16, 398.41, "cmap"), ("س", 389.27, 393.16, "repair:head"),
                ("", 384.16, 389.27, "repair:tail"), ("0", 379.30, 384.16, "cmap"), ("1", 374.44, 379.30, "cmap"), ("7", 369.58, 374.44, "cmap"),
                ("/", 364.33, 369.58, "cmap"), ("6", 359.48, 364.33, "cmap"), ("3", 354.62, 359.48, "cmap"), ("4", 349.76, 354.62, "cmap"),
                ("1", 344.90, 349.76, "cmap"), (")", 339.89, 344.90, "cmap")]
        glyphs = [ps.Glyph(78, i + 1, "AXtManal", 1, 0, t, x0, 167.0, x1, 181.0, x0, 177.33, 14.0, 0, st) for i, (t, x0, x1, st) in enumerate(spec)]
        ps._drop_tails(glyphs, ps.ReaderSettings())
        table = ps.segment_table(78, rulings, glyphs)
        self.assertEqual(table.rows[0].cells[0].text_lines, ["(ي/س710/1436)"])
        self.assertEqual(ps.form_lines(glyphs)[0].text, "(ي/س710/1436)")  # the same reading as without a table
        # a silent tail is not a drawn letter: it does not count among the fonts of the line
        tail_font = [ps.Glyph(1, 1, "AXtManal", 56, 0, "ص", 50, 90, 56, 103, 50, 100, 14.0, 0, "repair:head"),
                     ps.Glyph(1, 2, "OtherFont", 127, 0, "", 44, 90, 50, 103, 44, 100, 14.0, 0, "drop:tail")]
        self.assertEqual(ps.form_lines(tail_font)[0].fonts, {"AXtManal": 1})
        # a tail still ends its letter: a word gap after it is a space
        head, tail, nxt = glyph("ص", 50, 6, 1, gid=56, status="repair:head"), glyph("", 44, 6, 2, gid=127, status="drop:tail"), glyph("ب", 30, 8, 3)
        self.assertEqual(["·" if t is None else t.text for t in ps._line_tokens([head, tail, nxt], ps.ReaderSettings())], ["ص", "·", "ب"])

    def test_the_kashida_of_the_hijri_abbreviation_is_one_tatweel(self):
        # page 24 of the 1443 index draws the «هـ» of «(هـ/4914/1442)» with two abutting tatweel glyphs
        self.assertEqual(ps.strip_decorative_tatweel("(هــ/4914/1442)"), ("(هـ/4914/1442)", 1))
        self.assertEqual(ps.strip_decorative_tatweel("7811 لعام 1440هــ"), ("7811 لعام 1440هـ", 1))
        self.assertEqual(ps.strip_decorative_tatweel("(هـ/4657/1442)"), ("(هـ/4657/1442)", 0))
        self.assertEqual(ps.strip_decorative_tatweel("وجهــه"), ("وجهه", 1))  # a decorative run inside a word is still removed
        # revision 07/12/2026 (6): a run after a mark, and «هـ» opening a word after a space, are decorative
        self.assertEqual(ps.strip_decorative_tatweel("ومن ثَـم فإن"), ("ومن ثَم فإن", 1))
        self.assertEqual(ps.strip_decorative_tatweel("ما هـو الأصل"), ("ما هو الأصل", 1))
        self.assertEqual(ps.strip_decorative_tatweel("1441هـوقد"), ("1441هـوقد", 0))

    def test_every_printed_reference_form_is_a_reference(self):
        for ref, num, year in (("(444/1439)", "444", "1439"), ("(أ/3147، 2554/1441)", "3147، 2554", "1441"), ("(ب/183/1441هـ)", "183", "1441"),
                               ("(ي/س710/1436)", "710", "1436"), ("(ب/س223/2/1433)", "223/2", "1433"), ("(ج/هـ37/ت/4/1422)", "37/ت/4", "1422"),
                               ("(أ/ط101/158/1439)", "101/158", "1439"), ("(ب/ط/ت/2/1440)", "ت/2", "1440"), ("(ب/452/ 1439)", "452", "1439")):
            m = vi.RE_REF.fullmatch(ref)
            self.assertIsNotNone(m, ref)
            self.assertEqual((m.group("num") or m.group("plain"), m.group("year")), (num, year), ref)
        for text in ("(13/أ)", "(19)", "(1/1/1440)", "(حرف ق/ قرار إداري)"):
            self.assertIsNone(vi.RE_REF.search(text), text)

    def test_a_reference_wrapped_over_two_lines_is_one_reference_of_the_line_that_opens_it(self):
        lines = ["(أ/3913/1442) (ج/4176/1441) (ج/4434/1442) (أ/3712،", "3271/1442) (ج/3849/1442)", "يعد قصوراً في التسبيب. (ب/4559،", "4644/1442)",
                 "وأقامت قضاءها على أسباب تكفي لحمله.(444/1439)", "راجع: (حرف ق/ قرار إداري - الخصومة", "- استمرارها) (373/1439)"]
        out = vi.split_references(lines)
        self.assertEqual(out[0], ("", ["(أ/3913/1442)", "(ج/4176/1441)", "(ج/4434/1442)", "(أ/3712، 3271/1442)"],
                                  ["(أ/3913/1442)", "(ج/4176/1441)", "(ج/4434/1442)", "(أ/3712،"]))
        self.assertEqual(out[1], ("", ["(ج/3849/1442)"], ["3271/1442)", "(ج/3849/1442)"]))
        self.assertEqual(out[2], ("يعد قصوراً في التسبيب.", ["(ب/4559، 4644/1442)"], ["(ب/4559،"]))
        self.assertEqual(out[3], ("", [], ["4644/1442)"]))
        self.assertEqual(out[4], ("وأقامت قضاءها على أسباب تكفي لحمله.", ["(444/1439)"], ["(444/1439)"]))
        self.assertEqual(out[5], ("راجع: (حرف ق/ قرار إداري - الخصومة", [], []))  # a see-also path is not a reference
        self.assertEqual(out[6], ("- استمرارها)", ["(373/1439)"], ["(373/1439)"]))

    def test_the_rulings_index_decides_which_reference_each_number_takes(self):
        # 1439-1441 page 52: numbers 59, 70, 73, 78 print their references in the order 643, 59, 123, 674; the rulings
        # index places ruling 674/1439 on page 419 (number 73) and 123/1440 on page 442 (number 78)
        def ref(text, num, year):
            return vi.RulingRef(text, "ب", num, year, "page[52]:r1:c0:L6")
        refs = [ref("(ب/643/1439)", "643", "1439"), ref("(ب/59/1440)", "59", "1440"), ref("(ب/123/1440)", "123", "1440"), ref("(ب/674/1439)", "674", "1439")]
        block = vi.EntryBlock(52, 1, "entry", vi.Hierarchy(), title_ar="ما يجوز الاعتراض عليه", title_basis="bullet_title",
                              wording_paragraphs=["نص"], references=refs, numbers=["59", "70", "73", "78"], labels=["365", "405", "419", "442"])
        rulings = {"page": 90, "headings": [], "header": ["م", "رقم الاعتراض", "رقم القضية في محكمة الاستئناف الإدارية", "رقم الحكم في المجموعة", "رقم الصفحة"],
                   "rows": [["1", "643 لعام 1439هـ", "1/ق لعام 1439هـ", "59", "365"], ["2", "59 لعام 1440هـ", "2/ق لعام 1439هـ", "70", "405"],
                            ["3", "674 لعام 1439هـ", "3/ق لعام 1439هـ", "73", "419"], ["4", "_ _ _", "710/ق لعام 1436هـ", "74", "430"],
                            ["5", "123 لعام 1440هـ", "4/ق لعام 1439هـ", "78", "442"]], "row_locs": []}
        parse = vi.IndexParse("f.pdf", {}, [], [], [block], [], {}, {}, {}, [], table_pages=[rulings])
        principles, _review = vm.build_principles(parse, "Admin-principles-1439-1441")
        self.assertEqual({n: [r.ref_ar for r in principles[n].references] for n in ("59", "70", "73", "78")},
                         {"59": ["(ب/643/1439)"], "70": ["(ب/59/1440)"], "73": ["(ب/674/1439)"], "78": ["(ب/123/1440)"]})
        self.assertEqual(principles["73"].facets[0].pairing_basis, "confirmed_by_rulings_index")
        # a row without a ruling number still ends the ruling before it; a page of two rulings is settled by elimination
        starts = vm.rulings_index_starts(parse)
        self.assertEqual(vm.rulings_on_page(starts, "435"), set())
        self.assertEqual(vm.rulings_on_page(starts, "442"), {("123", "1440")})
        self.assertEqual(vm._evidence_order(["425", "426"], [{("4657", "1442")}, {("4914", "1442")}],
                                            {"425": {("3766", "1442"), ("4657", "1442")}, "426": {("4657", "1442"), ("4914", "1442")}}, eliminate=True), [0, 1])

    def test_references_the_rulings_index_leaves_unpaired_claim_no_confirmed_pairing(self):
        # the other listings pair 1 with B and 2 with A, but the rulings index places B on the page of number 2 too
        def ref(text, num):
            return vi.RulingRef(text, "ب", num, "1440", "page[5]:r1:c0:L2")
        a, b = ref("(ب/11/1440)", "11"), ref("(ب/22/1440)", "22")
        shared = vi.EntryBlock(5, 1, "entry", vi.Hierarchy(), title_ar="t", title_basis="bullet_title", wording_paragraphs=["نص"],
                               references=[a, b], numbers=["1", "2"], labels=["10", "10"])
        alone_1 = vi.EntryBlock(5, 2, "entry", vi.Hierarchy(), title_ar="t", title_basis="bullet_title", wording_paragraphs=["نص"],
                                references=[b], numbers=["1"], labels=["10"])
        alone_2 = vi.EntryBlock(5, 3, "entry", vi.Hierarchy(), title_ar="t", title_basis="bullet_title", wording_paragraphs=["نص"],
                                references=[a], numbers=["2"], labels=["10"])
        rulings = {"page": 90, "headings": [], "header": ["م", "رقم الاعتراض", "رقم الصفحة"], "rows": [["1", "22 لعام 1440هـ", "10"]], "row_locs": []}
        parse = vi.IndexParse("f.pdf", {}, [], [], [shared, alone_1, alone_2], [], {}, {}, {}, [], table_pages=[rulings])
        principles, review = vm.build_principles(parse, "Admin-principles-1439-1441")
        f2 = principles["2"].facets[0]
        self.assertEqual([r.ref_ar for r in f2.references], ["(ب/11/1440)", "(ب/22/1440)"])  # recorded unpaired
        self.assertTrue(any("contradicts" in r.get("note", "") for r in review))
        self.assertEqual((principles["1"].facets[0].pairing_basis, f2.pairing_basis), ("references_unpaired", "references_unpaired"))


    def test_a_row_printing_more_references_than_numbers_is_paired_when_the_rulings_index_settles_every_number(self):
        # 1443-v6 page 64: eight numbers and nine references; the rulings index places exactly one of the row's rulings
        # on each number's page, and the ninth (a ruling of a principle the row does not list) on none of them
        def ref(num):
            return vi.RulingRef(f"(أ/{num}/1442)", "أ", num, "1442", "page[64]:r2:c0:L4")
        refs = [ref("11"), ref("99"), ref("22"), ref("33")]
        block = vi.EntryBlock(64, 2, "entry", vi.Hierarchy(), title_ar="اختصاص محكمة الموضوع فيه", title_basis="bullet_title",
                              wording_paragraphs=["نص"], references=refs, numbers=["1", "2", "3"], labels=["10", "20", "30"])

        def parse_with(rows):
            rulings = {"page": 90, "headings": [], "header": ["م", "رقم الاعتراض", "رقم الصفحة"], "rows": rows, "row_locs": []}
            return vi.IndexParse("f.pdf", {}, [], [], [block], [], {}, {}, {}, [], table_pages=[rulings])

        rows = [["1", "11 لعام 1442هـ", "10"], ["2", "22 لعام 1442هـ", "20"], ["3", "33 لعام 1442هـ", "30"], ["4", "99 لعام 1442هـ", "50"]]
        principles, review = vm.build_principles(parse_with(rows), "Admin-principles-1443-v6")
        self.assertEqual({n: [r.ref_ar for r in principles[n].references] for n in ("1", "2", "3")},
                         {"1": ["(أ/11/1442)"], "2": ["(أ/22/1442)"], "3": ["(أ/33/1442)"]})
        f2 = principles["2"].facets[0]
        self.assertEqual(f2.pairing_basis, "confirmed_by_rulings_index")
        self.assertEqual(f2.reference_line, "(أ/11/1442) (أ/99/1442) (أ/22/1442) (أ/33/1442)")  # the row as printed
        self.assertTrue(any("(أ/99/1442)" in r["observed"] and r.get("notice") for r in review))
        # the extra ruling also begins on the page of number 2: the evidence no longer settles it, every number keeps all
        rows[3][2] = "20"
        principles, review = vm.build_principles(parse_with(rows), "Admin-principles-1443-v6")
        self.assertEqual([r.ref_ar for r in principles["1"].references], [r.ref_ar for r in refs])
        self.assertEqual(principles["1"].facets[0].pairing_basis, "references_unpaired")
        self.assertTrue(any("differs from the number count" in r.get("note", "") for r in review))


class ReferenceFormChecksTest(unittest.TestCase):
    """The second-reader comparison and the mutation test on every printed reference form (vault check of 28/11/2026)."""

    def test_the_second_reader_looks_up_every_digit_group_of_a_reference(self):
        # pdftotext prints a reference's digit groups in its own order and with its own separators («1441/2554 ،3147أ»):
        # each digit group of the reference number is looked up on the page, whatever joins the groups
        for num, groups in (("3147، 2554", ["3147", "2554"]), ("2771-2893", ["2771", "2893"]), ("223/2", ["223", "2"]),
                            ("37/ت/4", ["37", "4"]), ("101/158", ["101", "158"]), ("ت/2", ["2"]), ("183", ["183"]), ("444", ["444"])):
            f = _facet(0)
            f.page_label = "212"
            f.references = [vi.RulingRef(f"(أ/{num}/1441)", "أ", num, "1441", "page[1]:r1:c0:L1")]
            self.assertEqual(vv.facet_numbers("43", f), ["43", "212"] + groups, num)
        f = _facet(0)
        f.page_label = None
        self.assertEqual(vv.facet_numbers("7", f), ["7"])

    def test_a_changed_reference_is_rejected_when_another_facet_prints_the_same_reference(self):
        # 1442 p001: facets 1 and 3 both close with «(ب/183/1441هـ)»; changing the first must not pass because the
        # same text is still printed under facet 3
        from types import SimpleNamespace as NS
        ref = "(ب/183/1441هـ)"
        f1, f2, f3 = _facet(0, paragraphs=("أ.",)), _facet(1, paragraphs=("ب.",)), _facet(2, paragraphs=("ج.",))
        f1.reference_line, f2.reference_line, f3.reference_line = ref, "(أ/183/1441هـ)", ref
        vb = NS(principles={"1": vm.Principle("1", [f1, f2, f3])}, held=set())
        rel = f"Principles/{vm.principle_filename('1')}"

        def text(r1):
            return ("---\nprincipal: 1\n---\n\n<div dir=\"rtl\">\n\n# t\n\nأ.\n\n" + r1 + "\n\n## t\n\nب.\n\n(أ/183/1441هـ)\n\n## t\n\nج.\n\n"
                    + ref + "\n\n</div>\n")
        rep = vv.Report()
        vv.check_wording_equality(vb, {rel: text(ref)}, rep)
        self.assertTrue(rep.ok, rep.failures())
        for changed in ("(ب/783/1441هـ)", "(ب/183/7441هـ)"):
            rep = vv.Report()
            vv.check_wording_equality(vb, {rel: text(changed)}, rep)
            self.assertFalse(rep.ok, changed)
        # the facets' texts printed in another order are not the records either
        rep = vv.Report()
        swapped = text(ref).replace("أ.\n\n" + ref, "TMP").replace("ج.\n\n" + ref, "أ.\n\n" + ref).replace("TMP", "ج.\n\n" + ref)
        vv.check_wording_equality(vb, {rel: swapped}, rep)
        self.assertFalse(rep.ok)


class PublishedSwapTest(unittest.TestCase):
    """A published volume is replaced by a swap of whole folders: an interruption never leaves a half-written volume."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="principles-vault-swap-"))
        self.staged = self.tmp / "work" / "staging" / "V"
        self.published = self.tmp / "Saudi-Principles" / "V"
        for root, text in ((self.staged, "new"), (self.published, "old")):
            (root / "Principles").mkdir(parents=True)
            (root / "index.md").write_text(text, encoding="utf-8")
            (root / "Principles" / "p001.md").write_text(text, encoding="utf-8")
        (self.published / "Principles" / "p999.md").write_text("old", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _tree(self, root: Path) -> dict[str, str]:
        return {str(p.relative_to(root)).replace("\\", "/"): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*")) if p.is_file()}

    def test_the_staged_volume_replaces_the_published_one_and_no_temporary_folder_is_left(self):
        pipeline.replace_published(self.staged, self.published)
        self.assertEqual(self._tree(self.published), {"index.md": "new", "Principles/p001.md": "new"})
        self.assertEqual(self._tree(self.staged), {"index.md": "new", "Principles/p001.md": "new"})  # the staged copy stays
        self.assertEqual(sorted(p.name for p in self.published.parent.iterdir()), ["V"])
        # a first publication: nothing to put aside
        shutil.rmtree(self.published)
        pipeline.replace_published(self.staged, self.published)
        self.assertEqual(self._tree(self.published), {"index.md": "new", "Principles/p001.md": "new"})

    def test_a_failed_final_rename_puts_the_previous_volume_back(self):
        from unittest import mock
        real_rename = Path.rename

        def rename(self_, target):
            if self_.name.endswith(".incoming"):
                raise PermissionError("held by another process")
            return real_rename(self_, target)

        with mock.patch.object(Path, "rename", rename), self.assertRaises(PermissionError):
            pipeline.replace_published(self.staged, self.published)
        self.assertEqual(self._tree(self.published)["index.md"], "old")

    def test_a_locked_leftover_does_not_stop_the_restore(self):
        _incoming, replaced = pipeline.swap_names(self.published)
        (replaced / "Principles").mkdir(parents=True)
        from unittest import mock
        with mock.patch.object(shutil, "rmtree", lambda p, ignore_errors=False, **k: None if ignore_errors else (_ for _ in ()).throw(PermissionError())):
            pipeline.restore_interrupted_swap(self.published)  # must not raise
        self.assertEqual(self._tree(self.published)["index.md"], "old")

    def test_an_interrupted_copy_leaves_the_published_volume_whole(self):
        from unittest import mock
        real = shutil.copytree
        calls = []

        def copy(s, d, **kw):
            calls.append(s)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return shutil.copy2(s, d, **kw)

        def interrupted_copy(src, dst, *a, **k):  # the copy is interrupted after its second file
            if a:  # shutil's own recursion into a sub-folder passes the copy function on
                return real(src, dst, *a, **k)
            return real(src, dst, copy_function=copy, **k)
        with mock.patch.object(shutil, "copytree", interrupted_copy), self.assertRaises(KeyboardInterrupt):
            pipeline.replace_published(self.staged, self.published)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self._tree(self.published), {"index.md": "old", "Principles/p001.md": "old", "Principles/p999.md": "old"})
        # the next run removes the partial copy and replaces the volume
        pipeline.replace_published(self.staged, self.published)
        self.assertEqual(self._tree(self.published), {"index.md": "new", "Principles/p001.md": "new"})
        self.assertEqual(sorted(p.name for p in self.published.parent.iterdir()), ["V"])

    def test_a_volume_put_aside_by_an_interrupted_swap_is_restored_first(self):
        # interrupted after the published folder was renamed aside and before the new one was renamed into place
        _new, old = pipeline.swap_names(self.published)
        self.published.rename(old)
        pipeline.restore_interrupted_swap(self.published)
        self.assertEqual(self._tree(self.published)["Principles/p999.md"], "old")
        self.assertFalse(old.exists())

    def test_the_temporary_folders_are_never_volumes(self):
        new, old = pipeline.swap_names(self.published)
        for p in (new, old):
            self.assertEqual(p.parent, self.published.parent)  # same filesystem: the renames are atomic
            self.assertTrue(p.name.startswith("."))  # hidden from the vault reader
            self.assertNotEqual(p.name, self.published.name)
        project = pipeline.Project(self.tmp)
        project.config_dir.mkdir(parents=True)
        (project.config_dir / "V.yaml").write_text("volume_id: V\n", encoding="utf-8")
        new.mkdir()
        old.mkdir()
        self.assertEqual(project.volume_ids(), ["V"])  # volumes are the configured ones, never a folder listing
        self.assertEqual(vv.published_files(self.published), {"Principles/p001.md": "old", "Principles/p999.md": "old", "index.md": "old"})


def _topic_volume(rows_per_subtopic=(2, 1), extra_letter=False):
    """A synthetic volume: letter «أ» with two topics (the first with two sub-topics), optionally a letter «د»."""
    from types import SimpleNamespace as NS
    vid = "Admin-principles-1443-v6"
    cfg = {"volume_id": vid, "collection_name_ar": "مجموعة المبادئ", "collection_name_en": "Principles", "year_hijri": "1443"}
    subs = [{"label": "أولاً/", "title": "الإجراءات القضائية", "loc": "page[8]:r1:c0:L0"},
            {"label": "ثانياً/", "title": "شروط قبول الدعوى", "loc": "page[8]:r2:c0:L0"}]
    t1 = vi.TopicRecord("أ", "حرف (أ)", "اختصاص", 8, 1, outline=["أولاً/ الإجراءات القضائية", "ثانياً/ شروط قبول الدعوى"], subtopics=subs)
    t2 = vi.TopicRecord("أ", "حرف (أ)", "أتعاب محاماة", 9, 1)
    letters = [vi.LetterRecord("أ", "حرف (أ)", 8, 0, "page[8]:r0", topics=[t1, t2])]
    if extra_letter:
        letters.append(vi.LetterRecord("د", "حرف (د)", 10, 0, "page[10]:r0", topics=[vi.TopicRecord("د", "حرف (د)", "دعوى", 10, 1)]))
    letter_h = {"level": "letter", "label_ar": "حرف (أ)", "title_ar": "أ"}
    principles: dict[str, vm.Principle] = {}
    n = 0
    for si, count in enumerate(rows_per_subtopic):
        for _ in range(count):
            n += 1
            f = _facet(n, title=f"عنوان {n}", paragraphs=(f"نص {n}.",))
            f.hierarchy = [letter_h, {"level": "topic", "title_ar": "اختصاص"},
                           {"level": "subtopic", "label_ar": subs[si]["label"], "title_ar": subs[si]["title"]}]
            principles[str(n)] = vm.Principle(str(n), [f])
    n += 1
    f = _facet(n, title="عنوان أتعاب", paragraphs=("نص أتعاب.",))
    f.hierarchy = [letter_h, {"level": "topic", "title_ar": "أتعاب محاماة"}]
    principles[str(n)] = vm.Principle(str(n), [f])
    return cfg, NS(letters=letters, summary_rows=[], table_pages=[]), principles


def _table_rows(text: str) -> list[str]:
    return [l for l in text.split("\n") if l.startswith("| ") and l not in em.INDEX_TABLE_HEADER]


class TopicNavigationTest(unittest.TestCase):
    """Revision 28/11/2026 (2): topics/<topic_id>.md per printed topic, parts above the size cap, the catalog."""

    def test_topic_codes_follow_the_fixed_table_in_source_order(self):
        _cfg, parse, _p = _topic_volume(extra_letter=True)
        self.assertEqual([c for _L, _T, c in vm.topic_codes(parse.letters)], ["L-a-01", "L-a-02", "L-d-01"])
        # a letter printed again continues its own numbering: a topic id never repeats
        again = vi.LetterRecord("أ", "حرف (أ)", 11, 0, "page[11]:r0", topics=[vi.TopicRecord("أ", "حرف (أ)", "إثبات", 11, 1)])
        self.assertEqual([c for _L, _T, c in vm.topic_codes(parse.letters + [again])][-1], "L-a-03")

    def test_one_file_per_printed_topic_with_the_index_rows_of_that_topic(self):
        cfg, parse, principles = _topic_volume()
        files = em.topic_files(cfg, parse, principles)
        self.assertEqual(sorted(files), ["topics/L-a-01.md", "topics/L-a-02.md"])
        index = em.volume_index(cfg, parse, principles)
        expected = [r.replace("](Principles/", "](../Principles/") for r in _table_rows(index)]
        self.assertEqual(_table_rows(files["topics/L-a-01.md"]) + _table_rows(files["topics/L-a-02.md"]), expected)
        front, body = vv.split_front(files["topics/L-a-01.md"])
        front = em.load_yaml(front)
        self.assertEqual(front["topic_id"], "Admin-principles-1443-v6:L-a-01")
        self.assertEqual((front["index_letter"], front["topic_title_ar"], front["row_count"]), ("أ", "اختصاص", 3))
        self.assertIn("### اختصاص", body)
        self.assertIn("أولاً/ الإجراءات القضائية", body)  # the outline lines as printed
        self.assertIn("](../index.md)", body)
        rep = vv.Report()
        vv.check_vault_files({**files, "index.md": index, "Principles/p001.md": "x", "Principles/p002.md": "x", "Principles/p003.md": "x",
                              "Principles/p004.md": "x"}, rep, None, "")
        self.assertNotIn(True, ["broken relative links" in f for f in rep.failures()], rep.failures())

    def test_volume_index_gains_one_line_linking_its_topics(self):
        cfg, parse, principles = _topic_volume()
        index = em.volume_index(cfg, parse, principles)
        lines = [l for l in index.split("\n") if "topics/L-a-01.md" in l]
        self.assertEqual(len(lines), 1)
        self.assertIn("(topics/L-a-02.md)", lines[0])

    def test_a_topic_above_the_cap_is_split_at_its_subtopics(self):
        cfg, parse, principles = _topic_volume(rows_per_subtopic=(3, 2))
        whole = em.topic_files(cfg, parse, principles)["topics/L-a-01.md"]
        cap = len(whole.encode("utf-8")) - 1
        files = em.topic_files(cfg, parse, principles, cap=cap)
        parts = sorted(k for k in files if k.startswith("topics/L-a-01-"))
        self.assertEqual(parts, ["topics/L-a-01-01.md", "topics/L-a-01-02.md"])
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        listing = em.load_yaml(vv.split_front(files["topics/L-a-01.md"])[0])
        self.assertEqual(listing["row_count"], 5)
        self.assertEqual(listing["parts"], [{"file": "L-a-01-01.md", "row_count": 3}, {"file": "L-a-01-02.md", "row_count": 2}])
        self.assertIn("(L-a-01-01.md)", files["topics/L-a-01.md"])
        self.assertEqual(_table_rows(files["topics/L-a-01-01.md"]) + _table_rows(files["topics/L-a-01-02.md"]),
                         _table_rows(whole))
        self.assertIn("#### ثانياً/ شروط قبول الدعوى", files["topics/L-a-01-02.md"])

    def test_a_subtopic_above_the_cap_on_its_own_is_split_at_its_rows(self):
        cfg, parse, principles = _topic_volume(rows_per_subtopic=(12, 1))
        whole = em.topic_files(cfg, parse, principles)["topics/L-a-01.md"]
        cap = len(whole.encode("utf-8")) * 2 // 3
        files = em.topic_files(cfg, parse, principles, cap=cap)
        parts = sorted(k for k in files if k.startswith("topics/L-a-01-"))
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        self.assertEqual([r for p in parts for r in _table_rows(files[p])], _table_rows(whole))

    def test_catalog_groups_topics_only_on_identical_nfc_names(self):
        nfd = unicodedata.normalize("NFD", "أتعاب محاماة")
        self.assertNotEqual(nfd, "أتعاب محاماة")
        volumes = [
            ("Admin-principles-1442", [{"index_letter": "أ", "topic_title_ar": "أتعاب محاماة", "topic_id": "Admin-principles-1442:L-a-01", "row_count": 4}]),
            ("Admin-principles-1443-v6", [{"index_letter": "أ", "topic_title_ar": nfd, "topic_id": "Admin-principles-1443-v6:L-a-02", "row_count": 7},
                                          {"index_letter": "أ", "topic_title_ar": "اتعاب محاماة", "topic_id": "Admin-principles-1443-v6:L-a-03", "row_count": 1}]),
        ]
        text = em.topic_catalog(volumes)
        body = vv.split_front(text)[1]
        self.assertEqual(body.count("### "), 2)  # the NFD spelling joins the NFC one; a different spelling stays apart
        self.assertIn("(Admin-principles-1442/topics/L-a-01.md)", body)
        self.assertIn("(Admin-principles-1443-v6/topics/L-a-02.md)", body)
        self.assertIn("(Admin-principles-1443-v6/topics/L-a-03.md)", body)
        self.assertLessEqual(len(text.encode("utf-8")), em.NAV_MAX_BYTES)
        self.assertEqual(text, em.topic_catalog(list(reversed(volumes))))  # deterministic whatever the input order

    def test_catalog_entries_are_read_back_from_the_topic_files(self):
        cfg, parse, principles = _topic_volume(rows_per_subtopic=(3, 2))
        whole = em.topic_files(cfg, parse, principles)["topics/L-a-01.md"]
        files = em.topic_files(cfg, parse, principles, cap=len(whole.encode("utf-8")) - 1)
        entries = em.topic_catalog_entries(files)
        self.assertEqual([(e["topic_id"], e["row_count"]) for e in entries],
                         [("Admin-principles-1443-v6:L-a-01", 5), ("Admin-principles-1443-v6:L-a-02", 1)])  # parts are not topics


CFG_ONE_YEAR = {"volume_id": "Admin-principles-1443-v6", "collection_name_ar": "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا",
                "collection_name_en": "Principles Decided by the Supreme Administrative Court", "volume_ordinal_ar": "المجلد السادس",
                "volume_number": "6", "year_hijri": "1443", "publisher_ar": "ديوان المظالم", "publisher_en": "Board of Grievances"}
CFG_RANGE = {"volume_id": "Admin-principles-1439-1441", "collection_name_ar": "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا",
             "collection_name_en": "Principles Decided by the Supreme Administrative Court", "year_hijri": "1439-1440-1441",
             "publisher_ar": "ديوان المظالم", "publisher_en": "Board of Grievances"}


class CitationAndSharedWithTest(unittest.TestCase):
    """Revision 28/11/2026 (3) citation_ar / citation_en and (6) shared_with, in the revision's key order."""


    def _principle(self, key, labels, refs=()):
        facets = []
        for i, label in enumerate(labels):
            f = _facet(i, title="عنوان")
            f.facet, f.page_label = i + 1, label
            facets.append(f)
        facets[0].references = [vi.RulingRef(r, "ب", "1", "1443", "page[1]:r1:c0:L1") for r in refs]
        return vm.Principle(key, facets)

    def test_year_phrase_for_one_year_and_for_a_range(self):
        self.assertEqual(em.year_phrase_ar("1443"), "لعام 1443هـ")
        self.assertEqual(em.year_phrase_ar("1439-1440-1441"), "للأعوام 1439-1440-1441هـ")

    def test_citation_of_a_principle_of_a_volume_with_an_ordinal(self):
        p = self._principle("383", ["1777"], ["(ب/1752/1443)"])
        self.assertEqual(em.citation_ar(CFG_ONE_YEAR, p),
                         "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا لعام 1443هـ، المجلد السادس، ديوان المظالم، المبدأ رقم (383)، ص 1777، "
                         "(ب/1752/1443) — Admin-principles-1443-v6:p383")
        self.assertEqual(em.citation_en(CFG_ONE_YEAR, p),
                         "Principles Decided by the Supreme Administrative Court, 1443 AH (Board of Grievances), Vol. 6, Principle No. 383, p. 1777, "
                         "ruling ref. (ب/1752/1443) — Admin-principles-1443-v6:p383")

    def test_citation_of_a_decision_over_a_range_of_years_without_an_ordinal(self):
        p = self._principle("d1", ["12", "15", "12"])
        self.assertEqual(em.citation_ar(CFG_RANGE, p),
                         "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا للأعوام 1439-1440-1441هـ، ديوان المظالم، قرار (1)، ص 12، 15"
                         " — Admin-principles-1439-1441:d001")
        self.assertEqual(em.citation_en(CFG_RANGE, p),
                         "Principles Decided by the Supreme Administrative Court, 1439-1440-1441 AH (Board of Grievances), Decision No. 1, p. 12, 15"
                         " — Admin-principles-1439-1441:d001")

    def test_own_references_are_joined_by_a_space(self):
        p = self._principle("7", ["5"], ["(ب/1/1443)", "(ب/2/1443)"])
        self.assertTrue(em.citation_ar(CFG_ONE_YEAR, p).endswith("، ص 5، (ب/1/1443) (ب/2/1443) — Admin-principles-1443-v6:p007"))
        self.assertIn(", p. 5, ruling ref. (ب/1/1443) (ب/2/1443) — ", em.citation_en(CFG_ONE_YEAR, p))

    def test_shared_with_lists_the_numbers_of_the_shared_row_in_key_order(self):
        from types import SimpleNamespace as NS
        principles = {k: self._principle(k, ["9"]) for k in ("308", "9", "d2")}
        for p in principles.values():
            p.facets[0].block_index = 0
        principles["40"] = vm.Principle("40", [_facet(1)])
        parse = NS(file="a.pdf", blocks=[NS(continues_block=None), NS(continues_block=None)])
        vm.resolve_relations(principles, {"a.pdf": parse}, "Admin-principles-1443-v6")
        front = em.principle_front(CFG_ONE_YEAR, principles["308"])
        self.assertEqual(front["shared_with"], ["Admin-principles-1443-v6:p009", "Admin-principles-1443-v6:d002"])
        self.assertNotIn("shared_with", em.principle_front(CFG_ONE_YEAR, principles["40"]))  # empty: omitted
        self.assertEqual(list(front), ["collection_name_ar", "collection_name_en", "volume_number", "principle_id", "principle_number",
                                       "principle_title_ar", "principle_title_en", "citation_ar", "citation_en", "page_id", "index_page_id",
                                       "shared_with"])
        self.assertEqual(vv.KEY_ORDER, ["collection_name_ar", "collection_name_en", "volume_number", "principle_id", "principle_number",
                                        "principle_title_ar", "principle_title_en", "citation_ar", "citation_en", "index_letter", "page_id",
                                        "index_page_id", "ruling_references", "ruling_index", "shared_with", "source_anomalies"])

    def test_the_verifier_recomputes_citations_and_shared_with(self):
        from types import SimpleNamespace as NS
        principles = {"1": self._principle("1", ["4"]), "2": self._principle("2", ["4"])}
        parse = NS(file="a.pdf", blocks=[NS(continues_block=None)])
        vm.resolve_relations(principles, {"a.pdf": parse}, CFG_ONE_YEAR["volume_id"])
        vb = NS(principles=principles, held=set(), vid=CFG_ONE_YEAR["volume_id"], cfg=CFG_ONE_YEAR)
        files = {f"Principles/{vm.principle_filename(k)}": em.rtl_file(em.principle_front(vb.cfg, p), em.principle_body(vb.cfg, p))
                 for k, p in principles.items()}
        rep = vv.Report()
        vv.check_citations_and_shared_with(vb, files, rep)
        self.assertTrue(rep.ok, rep.failures())
        bad = dict(files)
        bad["Principles/p001.md"] = files["Principles/p001.md"].replace("ص 4", "ص 5", 1)
        rep = vv.Report()
        vv.check_citations_and_shared_with(vb, bad, rep)
        self.assertEqual([f.split(":")[0] for f in rep.failures()], ["citation strings equal their recomputation"])
        bad = dict(files)
        bad["Principles/p002.md"] = files["Principles/p002.md"].replace('shared_with:\n- "Admin-principles-1443-v6:p001"\n', "", 1)
        self.assertNotEqual(bad["Principles/p002.md"], files["Principles/p002.md"])
        rep = vv.Report()
        vv.check_citations_and_shared_with(vb, bad, rep)
        self.assertEqual([f.split(":")[0] for f in rep.failures()], ["shared_with names the principles of the shared index rows"])


def _ruling_row(*cells):
    return {"cells": [{"header_ar": h, "value_ar": v} for h, v in cells], "join_basis": "number_and_page"}


class CitationFallbackTest(unittest.TestCase):
    """Revision 28/11/2026-b (3): a principle without own ruling references is cited by its ruling_index rows'
    printed identity («رقم الاعتراض» before «رقم الحكم»), each row once, in ruling_index order."""

    ROWS = (_ruling_row(("م", "1"), ("رقم الحكم", "12 لعام 1441هـ"), ("رقم الاعتراض", "3556 لعام 1442هـ"), ("رقم الصفحة", "1")),
            _ruling_row(("م", "1"), ("رقم الحكم في الاستئناف", "77 لعام 1441هـ"), ("رقم الصفحة", "1")),
            _ruling_row(("م", "1"), ("رقم القرار", "5 لعام 1441هـ"), ("رقم الصفحة", "1")))  # no identity cell: not named

    def _principle(self, refs=()):
        return CitationAndSharedWithTest._principle(None, "1", ["1"], refs)

    def test_citation_names_the_ruling_index_identity_when_no_own_reference_is_printed(self):
        p = self._principle()
        self.assertEqual(em.citation_ar(CFG_ONE_YEAR, p, self.ROWS),
                         "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا لعام 1443هـ، المجلد السادس، ديوان المظالم، المبدأ رقم (1)، ص 1، "
                         "رقم الاعتراض 3556 لعام 1442هـ، رقم الحكم في الاستئناف 77 لعام 1441هـ — Admin-principles-1443-v6:p001")
        self.assertEqual(em.citation_en(CFG_ONE_YEAR, p, self.ROWS),
                         "Principles Decided by the Supreme Administrative Court, 1443 AH (Board of Grievances), Vol. 6, Principle No. 1, p. 1, "
                         "رقم الاعتراض 3556 لعام 1442هـ, رقم الحكم في الاستئناف 77 لعام 1441هـ — Admin-principles-1443-v6:p001")
        front = em.principle_front(CFG_ONE_YEAR, p, set(), self.ROWS)
        self.assertEqual(front["citation_ar"], em.citation_ar(CFG_ONE_YEAR, p, self.ROWS))
        self.assertEqual(front["citation_en"], em.citation_en(CFG_ONE_YEAR, p, self.ROWS))

    def test_own_references_win_over_the_ruling_index(self):
        p = self._principle(["(ب/1/1443)"])
        self.assertTrue(em.citation_ar(CFG_ONE_YEAR, p, self.ROWS).endswith("، ص 1، (ب/1/1443) — Admin-principles-1443-v6:p001"))
        self.assertTrue(em.citation_en(CFG_ONE_YEAR, p, self.ROWS).endswith(", p. 1, ruling ref. (ب/1/1443) — Admin-principles-1443-v6:p001"))

    def test_without_rows_the_citation_is_unchanged(self):
        p = self._principle()
        self.assertEqual(em.citation_ar(CFG_ONE_YEAR, p, None), em.citation_ar(CFG_ONE_YEAR, p))
        self.assertTrue(em.citation_ar(CFG_ONE_YEAR, p).endswith("، ص 1 — Admin-principles-1443-v6:p001"))

    def test_the_verifier_recomputes_the_fallback(self):
        from types import SimpleNamespace as NS
        p = self._principle()
        joins = em.TableJoins(ruling_index={"1": self.ROWS})
        vb = NS(principles={"1": p}, held=set(), vid=CFG_ONE_YEAR["volume_id"], cfg=CFG_ONE_YEAR, table_joins=joins)
        good = {"Principles/p001.md": em.rtl_file(em.principle_front(vb.cfg, p, set(), self.ROWS), em.principle_body(vb.cfg, p))}
        rep = vv.Report()
        vv.check_citations_and_shared_with(vb, good, rep)
        self.assertTrue(rep.ok, rep.failures())
        stale = {"Principles/p001.md": em.rtl_file(em.principle_front(vb.cfg, p, set(), None) | {"ruling_index": self.ROWS},
                                                   em.principle_body(vb.cfg, p))}
        rep = vv.Report()
        vv.check_citations_and_shared_with(vb, stale, rep)
        self.assertEqual([f.split(":")[0] for f in rep.failures()], ["citation strings equal their recomputation"])


class OneTitleFormTest(unittest.TestCase):
    """Revision 28/11/2026-b (4): the frontmatter names are the configured titles exactly; every volume heading is
    «{collection_name_ar} {year phrase}[ — {volume_ordinal_ar}]» and «{collection_name_en}, {years} AH[, Vol. N]»."""

    def test_frontmatter_names_are_the_configured_titles(self):
        p = CitationAndSharedWithTest._principle(None, "1", ["1"])
        for cfg in (CFG_ONE_YEAR, CFG_RANGE):
            front = em.principle_front(cfg, p)
            self.assertEqual(front["collection_name_ar"], cfg["collection_name_ar"])
            self.assertEqual(front["collection_name_en"], cfg["collection_name_en"])

    def test_volume_headings(self):
        self.assertEqual(em.volume_heading(CFG_ONE_YEAR), "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا لعام 1443هـ — المجلد السادس")
        self.assertEqual(em.volume_heading(CFG_RANGE), "مجموعة المبادئ التي قررتها المحكمة الإدارية العليا للأعوام 1439-1440-1441هـ")
        self.assertEqual(em.volume_heading_en(CFG_ONE_YEAR), "Principles Decided by the Supreme Administrative Court, 1443 AH, Vol. 6")
        self.assertEqual(em.volume_heading_en(CFG_RANGE), "Principles Decided by the Supreme Administrative Court, 1439-1440-1441 AH")

    def test_registry_and_guide_use_the_heading_form(self):
        v = pipeline.volume_summary(CFG_ONE_YEAR | {"folder_name": "Admin-principles-1443-v6"}, 3, 3, 0)
        self.assertIn(f"[{em.volume_heading(v)}](Admin-principles-1443-v6/index.md)", em.collection_registry([v]))
        self.assertIn(f"`Admin-principles-1443-v6/`: {em.volume_heading_en(v)} («المجلد السادس»), 3 files", em._volume_line(v))


class SourceAnomaly1444Test(unittest.TestCase):
    """Revision 28/11/2026-b (7): the 1444-v6 configuration records the P0039 page anomaly, page kept as printed."""

    def test_p0039_record(self):
        cfg = em.load_yaml((ROOT / "config" / "volumes" / "Admin-principles-1444-v6.yaml").read_text(encoding="utf-8"))
        shape = list(em.load_yaml((ROOT / "config" / "volumes" / "Admin-principles-1443-v6.yaml").read_text(encoding="utf-8"))["source_anomalies"][0])
        recs = [r for r in cfg["source_anomalies"] if vm.record_key(r.get("principle")) == "39"]
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertEqual(list(rec), shape)
        for k, v in rec.items():
            self.assertEqual(v, unicodedata.normalize("NFC", v), k)
        self.assertIn("6", rec["observed"])
        for part in ("(39)", "6", "197", "(2)"):
            self.assertIn(part, rec["note_ar"])
        self.assertTrue(re.search(r"[؀-ۿ]", rec["note_ar"]))


def _join_volume(held=()):
    """A synthetic volume with a sectioned rulings index (a decisions table and an objections table continued on a
    page without a header) and an instruments index (revision 28/11/2026 (4) and (5))."""
    from types import SimpleNamespace as NS
    labels = {"d1": ["1"], "1": ["15"], "2": ["24"], "3": ["29", "30"], "4": ["36"], "5": ["36"], "6": ["40"]}
    principles = {}
    topic_h = [{"level": "letter", "label_ar": "حرف (أ)", "title_ar": "أ"}, {"level": "topic", "title_ar": "اختصاص"}]
    for i, (k, ls) in enumerate(labels.items()):
        facets = []
        for j, label in enumerate(ls):
            f = _facet(i, title=f"عنوان {k}")
            f.facet, f.page_label, f.hierarchy = j + 1, label, list(topic_h)
            facets.append(f)
        principles[k] = vm.Principle(k, facets)
    objections = ["م", "رقم الاعتراض", "رقم القضية في محكمة الاستئناف الإدارية", "رقم الحكم في المجموعة", "رقم الصفحة"]
    pages = [
        {"page": 90, "headings": ["أولاً/قرارات الهيئة العامة للمحكمة الإدارية العليا"], "header": ["م", "رقم القرار", "رقم القرار في المجموعة", "رقم الصفحة"],
         "rows": [["1", "1 لعام 1441هـ", "1", "1"]], "row_locs": ["page[90]:r1"]},
        {"page": 91, "headings": ["ثانياً/الأحكام الصادرة في الاعتراضات"], "header": objections,
         "rows": [["1", "46 لعام 1439هـ", "525/ق لعام 1437هـ", "1", "15"],  # number and page: principle 1
                  ["2", "147 لعام 1439هـ", "4817/ق لعام 1438هـ", "", "24"],  # no collection number: page 24 is carried by one file only
                  ["3", "155 لعام 1439هـ", "687/ق لعام 1439هـ", "4", "36"],  # number 4 on page 36, although 5 shares the page
                  ["4", "203 لعام 1439هـ", "1560/ق لعام 1439هـ", "8", "36"],  # no principle 8, two files on page 36: not joined
                  ["5", "210 لعام 1439هـ", "1561/ق لعام 1439هـ", "3", "30"],  # the second page label of principle 3
                  ["7", "401 لعام 1440هـ", "1801/ق لعام 1439هـ", "9", "24"]],  # number 9 contradicts the only file on page 24
         "row_locs": ["page[91]:r1", "page[91]:r2", "page[91]:r3", "page[91]:r4", "page[91]:r5", "page[91]:r6"]},
        {"page": 92, "headings": [], "header": None, "rows": [["6", "300 لعام 1440هـ", "1700/ق لعام 1439هـ", "6", "40"]], "row_locs": ["page[92]:r0"]},
        {"page": 93, "headings": [], "header": ["م", "مستند الحكم", "رقم الصفحة"],
         "rows": [["1", "نظام القضاء الصادر بالمرسوم الملكي رقم (م/78)", "15، 31، 36"], ["2", "نظام العمل", "10"]],
         "row_locs": ["page[93]:r1", "page[93]:r2"]},
    ]
    letters = [vi.LetterRecord("أ", "حرف (أ)", 8, 0, "page[8]:r0", topics=[vi.TopicRecord("أ", "حرف (أ)", "اختصاص", 8, 1)])]
    parse = NS(letters=letters, summary_rows=[], table_pages=pages)
    vb = NS(principles=principles, held=set(held), vid=CFG_RANGE["volume_id"], cfg=CFG_RANGE, parse=parse, anomalies=[])
    vb.table_joins = em.table_index_joins(parse, principles, vb.held)
    return vb


def _join_files(vb):
    files = {f"Principles/{vm.principle_filename(k)}": em.rtl_file(em.principle_front(vb.cfg, p, vb.held, vb.table_joins.ruling_index.get(k)),
                                                                  em.principle_body(vb.cfg, p))
             for k, p in vb.principles.items() if k not in vb.held}
    files.update(em.table_indexes(vb.cfg, vb.parse, vb.table_joins.links, vb.table_joins.page_links))
    # the volume index: its rows are the published source of a held principle's pages (rows marked HELD_MARK)
    files["index.md"] = em.volume_index(vb.cfg, vb.parse, vb.principles, vb.anomalies, {k: [] for k in vb.held})
    return files


class TableIndexJoinTest(unittest.TestCase):
    """Revision 28/11/2026 (4) ruling_index and (5) the generated last column «الملف (مولَّد)» of the table indexes."""

    def test_generated_column_header_is_an_nfc_literal(self):
        self.assertEqual(em.GENERATED_COLUMN_AR, "الملف (مول\u064e\u0651د)")
        self.assertTrue(unicodedata.is_normalized("NFC", em.GENERATED_COLUMN_AR))

    def test_rulings_rows_join_by_number_and_page_else_by_a_page_only_one_file_carries(self):
        joins = _join_volume().table_joins
        self.assertEqual({loc: keys for loc, keys in joins.links.items() if not loc.startswith("page[93]")},
                         {"page[90]:r1": ["d1"], "page[91]:r1": ["1"], "page[91]:r2": ["2"], "page[91]:r3": ["4"], "page[91]:r5": ["3"],
                          "page[92]:r0": ["6"]})
        self.assertEqual(joins.counts["rulings"], {"number_and_page": 5, "page": 1, "unjoined": 2})
        self.assertEqual([n for n in joins.notes if "page[91]:r4" in n],
                         ["rulings-index.md page[91]:r4 not joined: number 8 does not settle it and 2 files carry page 36"])

    def test_a_printed_collection_number_that_contradicts_the_sole_page_carrier_is_not_joined(self):
        joins = _join_volume().table_joins
        self.assertNotIn("page[91]:r6", joins.links)
        self.assertEqual([n for n in joins.notes if "page[91]:r6" in n],
                         ["rulings-index.md page[91]:r6 not joined: the printed number 9 differs from P0002, the only file carrying page 24"])

    def test_without_a_collection_number_column_the_serial_joins_together_with_the_page(self):
        principles = {"12": vm.Principle("12", [_facet(0)]), "13": vm.Principle("13", [_facet(1)])}
        principles["12"].facets[0].page_label = principles["13"].facets[0].page_label = "100"
        header = ["م", "رقم الاعتراض", "رقم الصفحة"]
        self.assertEqual(em._join_ruling_row(["12", "5 لعام 1443هـ", "100"], header, principles), ("12", "number_and_page", ""))
        # the serial is no collection number: one that differs from the only file of the page does not stop the page join
        only = {"7": vm.Principle("7", [_facet(0)])}
        only["7"].facets[0].page_label = "100"
        self.assertEqual(em._join_ruling_row(["5", "5 لعام 1443هـ", "100"], header, only), ("7", "page", ""))

    def test_ruling_index_holds_every_printed_cell_with_its_header_and_section(self):
        joins = _join_volume().table_joins
        self.assertEqual(joins.ruling_index["d1"], [{
            "section_ar": "أولاً/قرارات الهيئة العامة للمحكمة الإدارية العليا",
            "cells": [{"header_ar": "م", "value_ar": "1"}, {"header_ar": "رقم القرار", "value_ar": "1 لعام 1441هـ"},
                      {"header_ar": "رقم القرار في المجموعة", "value_ar": "1"}, {"header_ar": "رقم الصفحة", "value_ar": "1"}],
            "join_basis": "number_and_page"}])
        self.assertEqual(joins.ruling_index["2"][0]["join_basis"], "page")
        # a page without a printed header continues the table above it: its cells carry that header
        self.assertEqual(joins.ruling_index["6"][0]["section_ar"], "ثانياً/الأحكام الصادرة في الاعتراضات")
        self.assertEqual([c["header_ar"] for c in joins.ruling_index["6"][0]["cells"]],
                         ["م", "رقم الاعتراض", "رقم القضية في محكمة الاستئناف الإدارية", "رقم الحكم في المجموعة", "رقم الصفحة"])
        self.assertNotIn("5", joins.ruling_index)

    def test_instrument_pages_link_the_exact_file_else_the_file_whose_span_contains_the_page(self):
        joins = _join_volume().table_joins
        self.assertEqual(joins.links["page[93]:r1"], ["1", "3", "4", "5"])  # 15 exact, 31 within the span of 3, 36 exact (two files)
        self.assertEqual(joins.links["page[93]:r2"], ["d1"])  # 10 within the span of the decision printed from page 1
        self.assertEqual(joins.counts["instruments"], {"exact": 2, "within_span": 2, "unlinked": 0})

    def test_a_span_starts_at_every_printed_listing_and_a_shared_last_start_is_not_linked(self):
        # principle 123 is listed at pages 657 and 653; principle 122 at 653 only (the shape of a real volume)
        principles = {}
        for k, labels in (("122", ["653"]), ("123", ["657", "653"])):
            facets = []
            for j, label in enumerate(labels):
                f = _facet(j)
                f.facet, f.page_label = j + 1, label
                facets.append(f)
            principles[k] = vm.Principle(k, facets)
        starts = em._span_starts(principles)
        # no file starts after page 658 and it lies beyond the last printed page of P0123: the span is not known
        self.assertEqual(em._link_instrument_page("658", principles, starts),
                         ([], None, "no file starts after it and it is beyond page 657, the last printed page of P0123"))
        later = dict(principles, **{"124": vm.Principle("124", [_facet(3)])})
        later["124"].facets[0].page_label = "660"
        self.assertEqual(em._link_instrument_page("658", later, em._span_starts(later)), (["123"], "within_span", ""))
        self.assertEqual(em._link_instrument_page("653", principles, starts), (["122", "123"], "exact", ""))
        self.assertEqual(em._link_instrument_page("655", principles, starts),
                         ([], None, "2 principles start on page 653, the last start before it"))
        self.assertEqual(em._link_instrument_page("600", principles, starts), ([], None, "no principle starts on or before it"))

    def test_ruling_index_follows_ruling_references_in_the_frontmatter(self):
        vb = _join_volume()
        front = em.principle_front(vb.cfg, vb.principles["1"], vb.held, vb.table_joins.ruling_index.get("1"))
        self.assertEqual(list(front), ["collection_name_ar", "collection_name_en", "principle_id", "principle_number", "principle_title_ar",
                                       "principle_title_en", "citation_ar", "citation_en", "index_letter", "page_id", "index_page_id", "ruling_index"])
        self.assertNotIn("ruling_index", em.principle_front(vb.cfg, vb.principles["5"], vb.held, vb.table_joins.ruling_index.get("5")))

    def test_table_indexes_gain_the_generated_column_and_keep_the_printed_columns(self):
        vb = _join_volume()
        files = em.table_indexes(vb.cfg, vb.parse, vb.table_joins.links, vb.table_joins.page_links)
        rulings = files["rulings-index.md"]
        self.assertIn("| م | رقم القرار | رقم القرار في المجموعة | رقم الصفحة | الملف (مول\u064e\u0651د) |\n| --- | --- | --- | --- | --- |\n"
                      "| 1 | 1 لعام 1441هـ | 1 | 1 | [D0001](Principles/d001.md) |\n", rulings)
        self.assertIn("| 4 | 203 لعام 1439هـ | 1560/ق لعام 1439هـ | 8 | 36 |  |\n", rulings)
        # page -> file pairs in printed page order; a within_span link is marked with a trailing «~»
        self.assertIn("| 15، 31، 36 | 15: [P0001](Principles/p001.md)؛ 31: [P0003](Principles/p003.md)~؛ 36: [P0004](Principles/p004.md)، "
                      "[P0005](Principles/p005.md) |\n", files["instruments-index.md"])
        self.assertIn("| 10 | 10: [D0001](Principles/d001.md)~ |\n", files["instruments-index.md"])
        printed = em.table_indexes(vb.cfg, vb.parse)
        self.assertNotIn(em.GENERATED_COLUMN_AR, printed["rulings-index.md"])
        self.assertEqual({rel: vv.without_generated_column(t) for rel, t in files.items()}, printed)

    def test_a_held_principle_is_not_linked_and_its_rows_are_notes(self):
        vb = _join_volume(held=["2"])
        self.assertNotIn("page[91]:r2", vb.table_joins.links)
        self.assertNotIn("2", vb.table_joins.ruling_index)
        self.assertEqual(vb.table_joins.counts["rulings"], {"number_and_page": 5, "page": 0, "unjoined": 3})
        self.assertIn("rulings-index.md page[91]:r2 not joined: the page joins P0002, which is held", vb.table_joins.notes)

    def test_the_verifier_checks_the_joins_the_printed_columns_and_the_links(self):
        vb = _join_volume()
        files = _join_files(vb)
        rep = vv.Report()
        vv.check_table_indexes(vb, files, rep)
        self.assertTrue(rep.ok, rep.failures())
        mutations = {
            # a printed cell of the rulings index changed: the printed columns no longer equal the source
            "printed columns of the table indexes equal the printed tables": ("rulings-index.md", "| 46 لعام 1439هـ |", "| 47 لعام 1439هـ |"),
            # a generated link moved to another file
            "generated links of the table indexes equal their joins": ("rulings-index.md", "[P0001](Principles/p001.md)", "[P0002](Principles/p002.md)"),
            # a ruling_index cell that the rulings index does not print
            "ruling_index cells equal the printed cells of rulings-index.md": ("Principles/p001.md", 'value_ar: "525/ق لعام 1437هـ"', 'value_ar: "526/ق لعام 1437هـ"'),
        }
        for name, (rel, old, new) in mutations.items():
            self.assertIn(old, files[rel])
            bad = dict(files)
            bad[rel] = files[rel].replace(old, new, 1)
            rep = vv.Report()
            vv.check_table_indexes(vb, bad, rep)
            self.assertIn(name, [f.split(":")[0] for f in rep.failures()], rel)
        bad = dict(files)
        del bad["Principles/p003.md"]  # a generated link that no longer resolves
        rep = vv.Report()
        vv.check_table_indexes(vb, bad, rep)
        self.assertIn("every generated link of the table indexes resolves", [f.split(":")[0] for f in rep.failures()])


INDEPENDENT_LINK_CHECK = "generated links agree with the linked files' pages and numbers"


class ReviewFollowUpTest(unittest.TestCase):
    """The fixes of the review of revision 28/11/2026 (F1-F11)."""

    def test_an_instruments_row_that_yields_no_page_is_a_note_and_counted_unlinked(self):
        from types import SimpleNamespace as NS
        principles = {"1": vm.Principle("1", [_facet(0)])}
        pages = [{"page": 5, "headings": [], "header": ["م", "مستند الحكم", "رقم الصفحة"], "rows": [["1", "نظام العمل", ""]], "row_locs": ["page[5]:r1"]},
                 {"page": 6, "headings": ["ب"], "header": ["م", "مستند الحكم"], "rows": [["2", "نظام المرافعات"]], "row_locs": ["page[6]:r1"]},
                 {"page": 7, "headings": ["ج"], "header": None, "rows": [["3", "نظام", "4"]], "row_locs": ["page[7]:r0"]}]
        joins = em.table_index_joins(NS(letters=[], summary_rows=[], table_pages=pages), principles)
        self.assertEqual(joins.notes, ["instruments-index.md page[5]:r1 not linked: no page number under «رقم الصفحة»",
                                       "instruments-index.md page[6]:r1 not linked: the table prints no «رقم الصفحة» column",
                                       "instruments-index.md page[7]:r0 not linked: the table prints no header row"])
        self.assertEqual(joins.counts["instruments"], {"exact": 0, "within_span": 0, "unlinked": 3})

    def test_a_label_or_cell_with_non_decimal_digits_is_skipped_not_a_crash(self):
        p, q = vm.Principle("1", [_facet(0)]), vm.Principle("2", [_facet(1)])
        p.facets[0].page_label, q.facets[0].page_label = "²", "5"
        principles = {"1": p, "2": q}
        self.assertEqual(em._span_starts(principles), [(5, "2")])
        self.assertEqual(em._link_instrument_page("³", principles, em._span_starts(principles)), ([], None, "not a page number"))
        header = ["م", "رقم الاعتراض", "رقم الصفحة"]
        self.assertEqual(em._join_ruling_row(["1", "x", "²"], header, principles)[0], None)
        self.assertEqual(em._join_ruling_row(["²", "x", "5"], header, principles), ("2", "page", ""))
        self.assertEqual(em.g_id("²"), "G²")

    def test_the_verifier_rejects_a_wrong_link_whatever_the_joins_say(self):
        def corrupt(case, j):
            if case == "ruling page":  # row 1 (number 1, page 15) moved to P0002, which does not carry page 15
                j.links["page[91]:r1"] = ["2"]
                j.ruling_index["2"] = j.ruling_index.pop("1") + j.ruling_index["2"]
            elif case == "ruling number":  # row 3 (number 4, page 36) moved to P0005, which carries page 36 but is number 5
                j.links["page[91]:r3"] = ["5"]
                j.ruling_index["5"] = j.ruling_index.pop("4")
            elif case == "exact page":  # instrument page 15 linked to P0002, which does not carry it
                j.page_links["page[93]:r1"][0] = ("15", ["2"], "exact")
            else:  # instrument page 31 linked within the span of P0001, although P0002 and P0003 start between 15 and 31
                j.page_links["page[93]:r1"][1] = ("31", ["1"], "within_span")

        vb = _join_volume()
        rep = vv.Report()
        vv.check_table_indexes(vb, _join_files(vb), rep)
        self.assertTrue(rep.ok, rep.failures())
        for case in ("ruling page", "ruling number", "exact page", "within span"):
            vb = _join_volume()
            corrupt(case, vb.table_joins)
            rep = vv.Report()
            vv.check_table_indexes(vb, _join_files(vb), rep)
            names = [f.split(":")[0] for f in rep.failures()]
            self.assertIn(INDEPENDENT_LINK_CHECK, names, case)
            self.assertNotIn("generated links of the table indexes equal their joins", names, case)  # the joins themselves are wrong

    def test_a_topic_catalog_above_the_cap_is_split_per_volume(self):
        volumes = [(f"Admin-principles-14{n}", [{"index_letter": "أ", "topic_title_ar": f"موضوع {i}", "topic_id": f"Admin-principles-14{n}:L-a-{i:02d}",
                                                 "row_count": i} for i in range(1, 6)]) for n in (42, 43)]
        whole = em.topic_catalog(volumes)
        self.assertEqual(em.topic_catalog_files(volumes), {"topics.md": whole})
        cap = len(whole.encode("utf-8")) - 1
        files = em.topic_catalog_files(volumes, cap=cap)
        self.assertEqual(sorted(files), ["topics-Admin-principles-1442.md", "topics-Admin-principles-1443.md", "topics.md"])
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        front = em.load_yaml(vv.split_front(files["topics.md"])[0])
        self.assertEqual(front["parts"], [{"file": "topics-Admin-principles-1442.md", "volume_id": "Admin-principles-1442", "topic_count": 5},
                                          {"file": "topics-Admin-principles-1443.md", "volume_id": "Admin-principles-1443", "topic_count": 5}])
        self.assertIn("(topics-Admin-principles-1442.md)", files["topics.md"])
        self.assertIn("(Admin-principles-1442/topics/L-a-01.md)", files["topics-Admin-principles-1442.md"])
        self.assertIn("(topics.md)", files["topics-Admin-principles-1442.md"])
        self.assertEqual(em.vault_file_kind("topics-Admin-principles-1442.md"), "topics-<volume_id>.md")
        self.assertTrue(vv.is_navigation("topics-Admin-principles-1442.md"))

    def test_the_collection_navigation_check_rejects_an_oversized_catalog_and_a_broken_link(self):
        coll, _guide, paths = _guide_collection()
        entry = [{"index_letter": "أ", "topic_title_ar": "اختصاص", "topic_id": "V:L-a-01", "row_count": 1}]
        bad = dict(coll, **{"topics.md": em.topic_catalog([("V", entry)])})
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as other:
            for folder in paths:  # the registry links each volume's index.md, the word index its principle files
                (Path(root) / folder / "Principles").mkdir(parents=True)
                for rel in ("index.md", "Principles/p001.md", "Principles/d001.md"):
                    (Path(root) / folder / rel).write_text("x", encoding="utf-8")
            rep = vv.Report()
            vv.check_collection_navigation(coll, rep, [Path(root)])
            self.assertTrue(rep.ok, rep.failures())
            rep = vv.Report()
            vv.check_collection_navigation(coll, rep, [Path(root)], cap=100)
            self.assertEqual([f.split(":")[0] for f in rep.failures()], ["every collection navigation file is at most 100 bytes"])
            rep = vv.Report()
            vv.check_collection_navigation(bad, rep, [Path(root)])
            self.assertEqual([f.split(":")[0] for f in rep.failures()], ["0 broken links in the collection navigation files"])
            (Path(other) / "V" / "topics").mkdir(parents=True)  # a volume published earlier, not built in this run
            (Path(other) / "V" / "topics" / "L-a-01.md").write_text("x", encoding="utf-8")
            rep = vv.Report()
            vv.check_collection_navigation(bad, rep, [Path(root), Path(other)])
            self.assertTrue(rep.ok, rep.failures())

    def test_a_topic_file_that_differs_from_its_rendering_is_rejected(self):
        from types import SimpleNamespace as NS
        cfg, parse, principles = _topic_volume(rows_per_subtopic=(400, 1))
        files = {"index.md": em.volume_index(cfg, parse, principles), **em.topic_files(cfg, parse, principles)}
        self.assertIn("topics/L-a-01-02.md", files)
        vb = NS(cfg=cfg, parse=parse, principles=principles, held=set(), vid=cfg["volume_id"])
        rep = vv.Report()
        vv.check_topic_files(vb, files, rep)
        self.assertTrue(rep.ok, rep.failures())
        mutations = [("topics/L-a-01.md", "أولاً/ الإجراءات القضائية\n\n", ""),  # an outline line dropped
                     ("topics/L-a-01-02.md", "#### أولاً/ الإجراءات القضائية", "#### ثانياً/ الإجراءات القضائية"),  # a wrong sub-topic heading
                     ("topics/L-a-02.md", "### أتعاب محاماة", "### أتعاب")]  # a wrong topic heading
        for rel, old, new in mutations:
            self.assertIn(old, files[rel], rel)
            rep = vv.Report()
            vv.check_topic_files(vb, dict(files, **{rel: files[rel].replace(old, new, 1)}), rep)
            self.assertEqual([f.split(":")[0] for f in rep.failures()], ["each topic file holds exactly the index rows of its topic"], rel)

    def test_parts_of_one_subtopic_split_by_rows_name_their_neighbours(self):
        cfg, parse, principles = _topic_volume(rows_per_subtopic=(12, 1))
        whole = em.topic_files(cfg, parse, principles)["topics/L-a-01.md"]
        cap = len(whole.encode("utf-8")) * 2 // 3
        files = em.topic_files(cfg, parse, principles, cap=cap)
        parts = sorted(k for k in files if k.startswith("topics/L-a-01-"))
        names = [p.split("/")[1] for p in parts]
        fronts = [em.load_yaml(vv.split_front(files[p])[0]) for p in parts]
        # every part but the last carries the first sub-topic; the last part is the second sub-topic on its own
        run = len(fronts) - 1
        self.assertGreaterEqual(run, 2)
        for i, f in enumerate(fronts[:run]):
            self.assertEqual(f.get("continues_from"), names[i - 1] if i > 0 else None, names[i])
            self.assertEqual(f.get("continues_in"), names[i + 1] if i < run - 1 else None, names[i])
        self.assertFalse({"continues_from", "continues_in"} & set(fronts[-1]))
        self.assertEqual(list(fronts[0])[:4], ["volume_id", "topic_id", "part", "continues_in"])
        self.assertNotIn("(تابع)", "".join(files.values()))
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))

    def test_recorded_source_anomalies_are_published_and_verified(self):
        vb = _join_volume()
        rec = {"principle": "3", "location": "page[11]:r3:c0:L0", "observed": "منح الأرضي", "note_ar": "ورد في العنوان «منح الأرضي»؛ أُثبت كما طُبع."}
        vb.anomalies = [rec]
        vb.principles["3"].anomalies.append(rec)
        front = em.principle_front(vb.cfg, vb.principles["3"])
        self.assertIs(front["source_anomalies"], True)
        self.assertEqual(list(front)[-1], "source_anomalies")
        self.assertNotIn("source_anomalies", em.principle_front(vb.cfg, vb.principles["1"]))
        item = "- [P0003](Principles/p003.md) `Admin-principles-1439-1441:p003`: ورد في العنوان «منح الأرضي»؛ أُثبت كما طُبع."
        index = em.volume_index(vb.cfg, vb.parse, vb.principles, vb.anomalies)
        details = em.volume_details(vb.cfg, vb.parse, [], None, vb.anomalies, None, [])
        for text in (index, details):
            self.assertIn("## ملاحظات على نص المصدر\n\n" + item + "\n", text)
        self.assertNotIn("ملاحظات على نص المصدر", em.volume_index(vb.cfg, vb.parse, vb.principles, []))
        self.assertNotIn("ملاحظات على نص المصدر", em.volume_details(vb.cfg, vb.parse, [], None, [], None, []))
        files = {**_join_files(vb), "index.md": index, "volume-details.md": details}
        rep = vv.Report()
        vv.check_source_anomalies(vb, files, rep)
        self.assertTrue(rep.ok, rep.failures())
        cases = {"index.md": index.replace("أُثبت كما", "صُحّح كما", 1),
                 "volume-details.md": details.replace(item + "\n", "", 1),
                 "Principles/p003.md": files["Principles/p003.md"].replace("source_anomalies: true\n", "", 1)}
        for rel, text in cases.items():
            self.assertNotEqual(text, files[rel], rel)
            rep = vv.Report()
            vv.check_source_anomalies(vb, dict(files, **{rel: text}), rep)
            self.assertEqual([f.split(":")[0] for f in rep.failures()], ["source anomalies are published as recorded"], rel)

    def test_the_registry_counts_principle_and_decision_files_apart(self):
        v = pipeline.volume_summary({"volume_id": "Admin-principles-1442", "collection_name_ar": "مجموعة المبادئ", "collection_name_en": "Principles",
                                     "year_hijri": "1442"}, 240, 0, 0, decisions=1)
        text = em.collection_registry([v])
        self.assertIn(" — الملفات: 240 (المبادئ: 239، القرارات: 1)\n", text)
        self.assertNotIn("240 مبدأ", text)
        self.assertEqual(unicodedata.normalize("NFC", text), text)


GUIDE_NAMES = ["AGENTS.md", "ANALYSIS.md", "CLAUDE.md", "DATA.md", "GEMINI.md", "llms.txt"]


def _guide_volumes():
    """Two volume summaries as pipeline.volume_summary gives them: one with an ordinal, one over a range of years."""
    return [pipeline.volume_summary({"volume_id": "Admin-principles-1439-1441", "collection_name_ar": "مجموعة المبادئ", "collection_name_en": "Principles",
                                     "year_hijri": "1439-1440-1441"}, 160, 0, 0),
            pipeline.volume_summary({"volume_id": "Admin-principles-1443-v6", "collection_name_ar": "مجموعة المبادئ", "collection_name_en": "Principles",
                                     "year_hijri": "1443", "volume_number": "6", "volume_ordinal_ar": "المجلد السادس"}, 444, 0, 2)]


def _guide_collection(volumes=None):
    """The collection files of the guide volumes, with the guide rendered from the repository templates, and the
    published paths of each volume folder."""
    volumes = volumes or _guide_volumes()
    guide = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), volumes)
    coll = {"README.md": em.collection_readme(volumes), "index.md": em.collection_registry(volumes), em.TOPIC_CATALOG: em.topic_catalog([]),
            **em.word_index_files([(v["folder"], [("الدعوى", "p001"), ("قرار", "d001")]) for v in volumes]),
            **em.word_index_files([(v["folder"], [("نص الدعوى", "p001")]) for v in volumes], kind=em.TEXT_INDEX), **guide}
    paths = {v["folder"]: ["Principles/p001.md", "Principles/d001.md", "topics/L-a-01.md", "topics/L-d-01-02.md", "index.md", "volume-details.md",
                           "rulings-index.md", "instruments-index.md"] for v in volumes}
    return coll, guide, paths


class ReReviewTest(unittest.TestCase):
    """The fixes of the re-review of revision 28/11/2026 (R1-R6)."""

    def _verify(self, vb):
        rep = vv.Report()
        vv.check_table_indexes(vb, _join_files(vb), rep)
        return [f.split(":")[0] for f in rep.failures()]

    def test_r1_a_held_last_start_bounds_the_span_and_the_build_verifies(self):
        vb = _join_volume(held=["6"])  # principle 6 (page 40) is the last start and is held
        vb.parse.table_pages[3]["rows"].append(["3", "نظام", "38"])
        vb.parse.table_pages[3]["row_locs"].append("page[93]:r3")
        vb.principles["5"].facets[0].page_label = "37"
        vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
        self.assertEqual(vb.table_joins.page_links["page[93]:r3"], [("38", ["5"], "within_span")])
        self.assertEqual(self._verify(vb), [])

    def test_r2_a_page_basis_row_linked_to_one_of_two_carriers_is_rejected(self):
        vb = _join_volume()
        row = ["8", "500 لعام 1440هـ", "1900/ق لعام 1439هـ", "", "36"]
        vb.parse.table_pages[1]["rows"].append(row)
        vb.parse.table_pages[1]["row_locs"].append("page[91]:r7")
        vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
        self.assertNotIn("page[91]:r7", vb.table_joins.links)
        hdr = vb.parse.table_pages[1]["header"]
        vb.table_joins.links["page[91]:r7"] = ["4"]
        vb.table_joins.ruling_index["4"].append({"section_ar": "ثانياً/الأحكام الصادرة في الاعتراضات",
                                                 "cells": [{"header_ar": h, "value_ar": v} for h, v in zip(hdr, row)], "join_basis": "page"})
        self.assertIn(INDEPENDENT_LINK_CHECK, self._verify(vb))

    def test_r2_a_page_basis_row_whose_page_a_held_file_also_carries_is_rejected(self):
        vb = _join_volume(held=["5"])
        row = ["8", "500 لعام 1440هـ", "1900/ق لعام 1439هـ", "", "36"]  # no collection number; page 36: P0004 published, P0005 held
        vb.parse.table_pages[1]["rows"].append(row)
        vb.parse.table_pages[1]["row_locs"].append("page[91]:r7")
        vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
        self.assertNotIn("page[91]:r7", vb.table_joins.links)
        hdr = vb.parse.table_pages[1]["header"]
        vb.table_joins.links["page[91]:r7"] = ["4"]
        vb.table_joins.ruling_index["4"].append({"section_ar": "ثانياً/الأحكام الصادرة في الاعتراضات",
                                                 "cells": [{"header_ar": h, "value_ar": v} for h, v in zip(hdr, row)], "join_basis": "page"})
        self.assertIn(INDEPENDENT_LINK_CHECK, self._verify(vb))

    def test_r2_an_exact_instrument_page_that_misses_a_carrier_is_rejected(self):
        vb = _join_volume()
        self.assertEqual(vb.table_joins.page_links["page[93]:r1"][2], ("36", ["4", "5"], "exact"))
        vb.table_joins.page_links["page[93]:r1"][2] = ("36", ["4"], "exact")
        vb.table_joins.links["page[93]:r1"] = ["1", "3", "4"]
        self.assertIn(INDEPENDENT_LINK_CHECK, self._verify(vb))

    def test_r3_pages_with_leading_zeros_or_arabic_indic_digits_match_a_label_exactly(self):
        for page in ("030", "٣٠"):
            vb = _join_volume()
            vb.parse.table_pages[3]["rows"].append(["3", "نظام", page])
            vb.parse.table_pages[3]["row_locs"].append("page[93]:r3")
            vb.parse.table_pages[1]["rows"].append(["9", "1 لعام 1440هـ", "2/ق لعام 1439هـ", "3", page])
            vb.parse.table_pages[1]["row_locs"].append("page[91]:r9")
            vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
            self.assertEqual(vb.table_joins.page_links["page[93]:r3"], [(page, ["3"], "exact")], page)
            self.assertEqual(vb.table_joins.links["page[91]:r9"], ["3"], page)
            self.assertEqual(vb.table_joins.ruling_index["3"][-1]["join_basis"], "number_and_page", page)
            self.assertIn(f"| نظام | {page} |", em.table_indexes(vb.cfg, vb.parse)["instruments-index.md"])  # printed verbatim
            self.assertEqual(self._verify(vb), [], page)
        self.assertEqual(em._join_ruling_row(["1", "x", "٢٤"], ["م", "رقم الاعتراض", "رقم الصفحة"], _join_volume().principles), ("2", "page", ""))

    def test_r4_one_key_normaliser_for_anomaly_records(self):
        self.assertEqual(vm.record_key("083"), "83")
        self.assertEqual(vm.record_key(83), "83")
        self.assertEqual(vm.record_key("قرار (1)"), "d1")
        self.assertIsNone(vm.record_key("x"))
        self.assertIsNone(vm.record_key(None))
        lines = em.source_anomaly_lines(CFG_RANGE, [{"principle": "083", "note_ar": "أ"}, {"principle": "قرار (1)", "note_ar": "ب"}])
        self.assertIn("(Principles/p083.md)", lines[2])
        self.assertIn("(Principles/d001.md)", lines[3])
        src = (ROOT / "scripts" / "pipeline.py").read_text(encoding="utf-8")
        self.assertIn("vm.record_key(rec.get(\"principle\"))", src)
        self.assertNotIn("str(int(rec[\"principle\"]))", src)

    def test_r5_a_multi_line_note_renders_as_one_lint_clean_line(self):
        # a YAML block scalar ends with a newline and may hold blank lines: one item line, lines joined by a space
        lines = em.source_anomaly_lines(CFG_RANGE, [{"principle": "3", "note_ar": "سطر أول\n\n  سطر ثان\n"}])
        self.assertEqual(lines[2:], ["- [P0003](Principles/p003.md) `" + vm.principle_id(CFG_RANGE["volume_id"], "3") + "`: سطر أول سطر ثان", ""])
        vb = _join_volume()
        rec = {"principle": "3", "note_ar": "سطر أول\nسطر ثان\n"}
        vb.anomalies = [rec]
        vb.principles["3"].anomalies.append(rec)
        files = _join_files(vb)
        rep = vv.Report()
        vv.check_source_anomalies(vb, files, rep)
        vv.check_vault_files(files, rep, None, "")  # the fixture has no topic files: only the lint and whitespace checks count
        self.assertFalse([x for x in rep.failures() if "Markdown lint" in x or "trailing whitespace" in x], rep.failures())
        self.assertTrue(any("Markdown lint" in c[0] for c in rep.checks), rep.checks)

    def test_r4_arabic_indic_record_numbers_resolve_and_unresolved_records_are_notes(self):
        self.assertEqual(vm.record_key("٨٣"), "83")
        self.assertEqual(vm.record_key("قرار (١)"), "d1")
        src = (ROOT / "scripts" / "pipeline.py").read_text(encoding="utf-8")
        self.assertIn("names no principle of the volume", src)

    def test_r2_a_number_and_page_link_that_another_file_of_that_number_also_fits_is_rejected(self):
        vb = _join_volume()
        vb.principles["d5"] = vm.Principle("d5", [_facet(9, title="عنوان d5")])
        f = vb.principles["d5"].facets[0]
        f.page_label = "36"
        f.hierarchy = list(vb.principles["5"].facets[0].hierarchy)
        vb.parse.table_pages[1]["rows"].append(["8", "500 لعام 1440هـ", "1900/ق لعام 1439هـ", "5", "36"])
        vb.parse.table_pages[1]["row_locs"].append("page[91]:r7")
        vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
        self.assertNotIn("page[91]:r7", vb.table_joins.links)  # the emitter does not settle it
        hdr, row = vb.parse.table_pages[1]["header"], vb.parse.table_pages[1]["rows"][-1]
        vb.table_joins.links["page[91]:r7"] = ["d5"]
        vb.table_joins.ruling_index.setdefault("d5", []).append(
            {"section_ar": "ثانياً/الأحكام الصادرة في الاعتراضات", "cells": [{"header_ar": h, "value_ar": v} for h, v in zip(hdr, row)],
             "join_basis": "number_and_page"})
        rep = vv.Report()
        vv.check_table_indexes(vb, _join_files(vb), rep)
        self.assertFalse(rep.ok)
        self.assertTrue(any("also fit" in x for x in rep.failures()), rep.failures())

    def test_r6_agents_md_says_how_the_large_tables_are_published(self):
        # revision 28/11/2026-b (2) replaces «kept whole»: no vault file exceeds the cap, large tables are split into parts
        agents = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), _guide_volumes())["AGENTS.md"]
        for phrase in ("No Markdown file exceeds 30,000 bytes", "`<volume>/index-NN.md`", "`<volume>/rulings-index-NN.md`",
                       "`<volume>/instruments-index-NN.md`", "printed page boundaries", "printed order", "`continues_from`",
                       "by «م», not by objection number", "a single row can be long"):
            self.assertIn(phrase, agents)
        self.assertNotIn("kept whole", agents)


class VaultGuideTest(unittest.TestCase):
    """Revision 28/11/2026 (1): AGENTS.md and its pointer files rendered from config/vault_guide/, and README.md."""

    def test_a_template_is_filled_from_its_values_and_an_unknown_placeholder_is_refused(self):
        self.assertEqual(em.render_template("a {{x}} b {{x}}\n\n", {"x": "1", "unused": "2"}), "a 1 b 1\n")
        with self.assertRaises(ValueError):
            em.render_template("{{missing}}\n", {"x": "1"})

    def test_the_guide_files_are_rendered_from_the_repository_templates(self):
        volumes = _guide_volumes()
        guide = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), volumes)
        self.assertEqual(sorted(guide), GUIDE_NAMES)
        for name, text in guide.items():
            self.assertEqual(unicodedata.normalize("NFC", text), text, name)
            self.assertNotIn("{{", text, name)
            self.assertTrue(text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text, name)
            self.assertLessEqual(len(text.encode("utf-8")), em.NAV_MAX_BYTES, name)
        for name in ("CLAUDE.md", "GEMINI.md", "llms.txt", "ANALYSIS.md", "DATA.md"):
            self.assertIn("AGENTS.md", guide[name])
        for name in ("CLAUDE.md", "GEMINI.md"):
            self.assertLessEqual(len(guide[name].strip().split("\n")), 10, name)
        # llms.txt (revision 07/12/2026 (16)): the llms.txt form, a title, a summary and H2 sections of links
        self.assertLessEqual(len(guide["llms.txt"].strip().split("\n")), 40)
        self.assertGreaterEqual(guide["llms.txt"].count("\n## "), 3)
        agents = guide["AGENTS.md"]
        # filled from data: the volume list with counts, the key names in their order, the generated column
        self.assertIn("`Admin-principles-1443-v6/`", agents)
        self.assertIn("444", agents)
        self.assertIn("1439-1440-1441 AH", agents)
        self.assertIn(", ".join(f"`{k}`" for k in em.PRINCIPLE_KEY_ORDER), agents)
        self.assertIn(em.GENERATED_COLUMN_AR, agents)
        self.assertIn(em.HELD_MARK, agents)
        self.assertIn("`د` d", agents)
        self.assertLess(len(agents.encode("utf-8")), 26_000)  # well under the navigation cap; the SQL and JSON notes live in DATA.md
        quick = agents.split("## Quick start", 1)[1].split("\n## ", 1)[0]  # revision 07/12/2026 (13): a short quick start
        self.assertLess(len(quick), 6_000)

    def test_agents_md_states_every_rule_of_the_revision(self):
        agents = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), _guide_volumes())["AGENTS.md"]
        for phrase in ("read-only", "pipeline", "verbatim", "backslash", "YAML", '<div dir="rtl">', "Western digit",
                       "`citation_ar`", "`citation_en`", "`principle_id`", "`P0151`", "`D0001`", "`G0697`", "`GI0016`",
                       "`ruling_references`", "`shared_with`", "`ruling_index`", "`join_basis`", "`##`",
                       "`<volume>/Principles/p151.md`", "`<volume>/Principles/dNNN.md`", "`<volume>/topics/<topic_id>.md`", "[topics.md](topics.md)",
                       "`<volume>/rulings-index.md`", "`<volume>/instruments-index.md`", "`<volume>/volume-details.md`", "`<volume>/index.md`",
                       "facts or reasoning", "status", "later changes", "«راجع»", "decision dates", "anomal",
                       # the review follow-up of 28/11/2026
                       "`continues_from`", "`continues_in`", "`~`", "`source_anomalies`", "«ملاحظات على نص المصدر»", "quoted as printed, never corrected",
                       "serial «م» together with the page", "`topics-<volume_id>.md`", "complete keyword search", "may belong to no file",
                       "backslash escapes", "own reference line", "p061"):
            self.assertIn(phrase, agents)
        # English rules first, then the Arabic glossary
        self.assertLess(agents.index("## Quoting"), agents.index("## Arabic glossary"))
        self.assertIn("| المبدأ |", agents)

    def test_readme_names_every_published_file_kind_and_links_agents(self):
        coll, _guide, paths = _guide_collection()
        readme = coll["README.md"]
        kinds = {em.vault_file_kind(rel) for rel in coll} | {em.vault_file_kind(f"{v}/{rel}") for v, rels in paths.items() for rel in rels}
        for kind in kinds:
            self.assertIn(f"`{kind}`", readme)
        self.assertIn("](AGENTS.md)", readme)
        self.assertNotIn("work/", readme)
        self.assertEqual(unicodedata.normalize("NFC", readme), readme)
        with tempfile.TemporaryDirectory() as vault:  # the README's link to AGENTS.md resolves at the vault root
            (Path(vault) / "AGENTS.md").write_text(coll["AGENTS.md"], encoding="utf-8")
            rep = vv.Report()
            vv.check_vault_files({"README.md": readme}, rep, Path(vault))
        self.assertTrue(rep.ok, rep.failures())

    def test_file_kinds_of_published_paths(self):
        self.assertEqual(em.vault_file_kind("AGENTS.md"), "AGENTS.md")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/Principles/p007.md"), "<volume>/Principles/pNNN.md")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/Principles/d001.md"), "<volume>/Principles/dNNN.md")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/topics/L-d-01-02.md"), "<volume>/topics/")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/rulings-index.md"), "<volume>/rulings-index.md")

    def test_the_verifier_rejects_a_guide_that_differs_from_its_rendering(self):
        coll, guide, paths = _guide_collection()
        rep = vv.Report()
        vv.check_guide_files(coll, guide, paths, rep, None, extra_paths=pipeline.ROOT_DATA_FILES)
        self.assertTrue(rep.ok, rep.failures())
        cases = {
            "guide and pointer files equal their template rendering": dict(coll, **{"AGENTS.md": coll["AGENTS.md"].replace("read-only", "editable", 1)}),
            "AGENTS.md and README.md name every published file kind": dict(coll, **{"README.md": coll["README.md"].replace("`<volume>/rulings-index.md`", "", 1)}),
            "guide files are NFC, LF, one trailing newline and at most the navigation cap": dict(coll, **{"llms.txt": coll["llms.txt"] + "\n"}),
            "0 broken links in the guide files": {k: v for k, v in coll.items() if k != em.TOPIC_CATALOG},
        }
        for name, bad in cases.items():
            self.assertNotEqual(bad, coll, name)
            rep = vv.Report()
            vv.check_guide_files(bad, guide, paths, rep, None, extra_paths=pipeline.ROOT_DATA_FILES)
            self.assertIn(name, [f.split(":")[0] for f in rep.failures()], name)
        # a published file kind that the guide does not name
        rep = vv.Report()
        vv.check_guide_files(coll, guide, {**paths, "Admin-principles-1442": ["notes/n1.md"]}, rep, None)
        self.assertIn("AGENTS.md and README.md name every published file kind", [f.split(":")[0] for f in rep.failures()])


def _split_volume(rows=(4, 2), per_page=3, anomalies=None):
    """The topic volume of _topic_volume with its rows spread over printed index pages (GI), `per_page` rows a page."""
    cfg, parse, principles = _topic_volume(rows_per_subtopic=rows)
    for i, k in enumerate(sorted(principles, key=vm.key_sort)):
        principles[k].facets[0].page = 8 + i // per_page
    return cfg, parse, principles, anomalies or []


def _part_fronts(files: dict[str, str], name: str) -> list[tuple[str, dict]]:
    base = em.load_yaml(vv.split_front(files[name])[0])
    return [(p["file"], em.load_yaml(vv.split_front(files[p["file"]])[0])) for p in base.get("parts") or []]


class NoOversizedFileTest(unittest.TestCase):
    """Revision 28/11/2026-b (2): a volume index.md, rulings-index.md or instruments-index.md above the cap is published
    as parts <name>-<NN>.md, cut between whole rows at printed page boundaries; the parts joined equal the unsplit file."""

    def test_a_volume_index_within_the_cap_stays_one_file(self):
        cfg, parse, principles, anomalies = _split_volume()
        self.assertEqual(em.volume_index_files(cfg, parse, principles, anomalies), {"index.md": em.volume_index(cfg, parse, principles, anomalies)})

    def test_a_volume_index_above_the_cap_is_split_between_rows_at_page_boundaries(self):
        cfg, parse, principles, anomalies = _split_volume(rows=(8, 4))
        whole = em.volume_index(cfg, parse, principles, anomalies)
        cap = len(whole.encode("utf-8")) // 2
        files = em.volume_index_files(cfg, parse, principles, anomalies, cap=cap)
        self.assertGreater(len(files), 2)
        self.assertTrue(all(re.fullmatch(r"index(-[0-9]{2})?\.md", rel) for rel in files), sorted(files))
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        self.assertEqual(em.join_split_file(files, "index.md"), whole)  # the parts concatenated equal the unsplit rendering
        parts = [f for f, _front in _part_fronts(files, "index.md")]
        self.assertEqual(parts, [f"index-{n:02d}.md" for n in range(1, len(parts) + 1)])
        # rows verbatim and in printed order
        self.assertEqual([r for p in parts for r in _table_rows(files[p])], _table_rows(whole))
        # no printed page is in two parts: the cut is at page boundaries
        pages = [set(front.get("index_page_id") or []) for _f, front in _part_fronts(files, "index.md")]
        for i, a in enumerate(pages):
            for b in pages[i + 1:]:
                self.assertFalse(a & b)
        base = vv.split_front(files["index.md"])[1]
        self.assertIn("# " + em.volume_heading(cfg), base)
        self.assertIn("(topics/L-a-01.md)", base)  # the base keeps its headings and links
        self.assertNotIn("](Principles/", base)  # no index row in the base
        for p in parts:
            self.assertIn(f"]({p})", base)  # the base lists its parts
        front = em.load_yaml(vv.split_front(files["index.md"])[0])
        self.assertEqual(front["principle_count"], len(principles))
        self.assertEqual([p["file"] for p in front["parts"]], parts)
        self.assertEqual(sum(p["row_count"] for p in front["parts"]), len(_table_rows(whole)))
        self.assertTrue(all(p["first_page"].startswith("GI") and p["last_page"].startswith("GI") for p in front["parts"] if p["row_count"]))

    def test_a_printed_page_above_the_cap_is_cut_between_rows_and_names_its_neighbours(self):
        cfg, parse, principles, anomalies = _split_volume(rows=(12, 1), per_page=100)  # every row on one printed page
        whole = em.volume_index(cfg, parse, principles, anomalies)
        cap = len(whole.encode("utf-8")) // 2
        files = em.volume_index_files(cfg, parse, principles, anomalies, cap=cap)
        fronts = _part_fronts(files, "index.md")
        self.assertGreater(len(fronts), 1)
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        self.assertEqual(em.join_split_file(files, "index.md"), whole)
        names = [f for f, _ in fronts]
        for i, (_f, front) in enumerate(fronts):
            self.assertEqual(front["page"], "GI0008")
            self.assertEqual(front.get("continues_from"), names[i - 1] if i > 0 else None)
            self.assertEqual(front.get("continues_in"), names[i + 1] if i < len(names) - 1 else None)
        self.assertNotIn("(تابع)", "".join(files.values()))
        # a part that starts inside a table repeats the table header so that its rows stay a table
        self.assertTrue(all(em.INDEX_TABLE_HEADER[0] in files[f] for f in names))

    def test_the_source_anomaly_section_goes_in_its_own_part(self):
        rec = {"principle": "1", "note_ar": "ملاحظة على النص كما طبع."}
        cfg, parse, principles, anomalies = _split_volume(rows=(8, 4), anomalies=[rec])
        principles["1"].anomalies.append(rec)
        whole = em.volume_index(cfg, parse, principles, anomalies)
        files = em.volume_index_files(cfg, parse, principles, anomalies, cap=len(whole.encode("utf-8")) // 2)
        last = _part_fronts(files, "index.md")[-1][0]
        body = vv.split_front(files[last])[1]
        self.assertIn(f"## {em.SOURCE_ANOMALIES_HEADING}", body)
        self.assertEqual(_table_rows(body), [])
        self.assertIn("](Principles/p001.md)", body)
        self.assertEqual(em.join_split_file(files, "index.md"), whole)

    def test_a_table_index_above_the_cap_is_split_and_joins_back(self):
        vb = _join_volume()
        unsplit = em.table_indexes(vb.cfg, vb.parse, vb.table_joins.links, vb.table_joins.page_links)
        cap = len(unsplit["rulings-index.md"].encode("utf-8")) * 3 // 4
        files = em.table_index_files(vb.cfg, vb.parse, vb.table_joins.links, vb.table_joins.page_links, cap=cap)
        self.assertIn("rulings-index-01.md", files)
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        for name in ("rulings-index.md", "instruments-index.md"):
            self.assertEqual(em.join_split_file(files, name), unsplit[name], name)
        # the generated links of a part stay relative to the volume folder
        self.assertTrue(any("](Principles/p001.md)" in files[f] for f, _ in _part_fronts(files, "rulings-index.md")))
        self.assertEqual(em.table_index_files(vb.cfg, vb.parse, vb.table_joins.links, vb.table_joins.page_links), unsplit)

    def test_topic_files_link_the_index_part_that_holds_their_topic(self):
        cfg, parse, principles, anomalies = _split_volume(rows=(8, 4))
        whole = em.volume_index(cfg, parse, principles, anomalies)
        index_files = em.volume_index_files(cfg, parse, principles, anomalies, cap=len(whole.encode("utf-8")) // 2)
        topics = em.topic_files(cfg, parse, principles, index_files=index_files)
        holder = next(f for f, _ in _part_fronts(index_files, "index.md") if "### أتعاب محاماة" in index_files[f])
        self.assertIn(f"](../{holder})", topics["topics/L-a-02.md"])
        self.assertNotIn("](../index.md)", topics["topics/L-a-02.md"])
        first = next(f for f, _ in _part_fronts(index_files, "index.md") if "### اختصاص" in index_files[f])
        self.assertIn(f"](../{first})", topics["topics/L-a-01.md"])
        # without a split the topic files link index.md, as before
        self.assertIn("](../index.md)", em.topic_files(cfg, parse, principles, index_files={"index.md": whole})["topics/L-a-02.md"])

    def test_file_kinds_of_parts(self):
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/index-03.md"), "<volume>/index-NN.md")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/rulings-index-01.md"), "<volume>/rulings-index-NN.md")
        self.assertEqual(em.vault_file_kind("Admin-principles-1442/instruments-index-02.md"), "<volume>/instruments-index-NN.md")
        readme = em.collection_readme(_guide_volumes())
        for kind in ("<volume>/index-NN.md", "<volume>/rulings-index-NN.md", "<volume>/instruments-index-NN.md"):
            self.assertIn(f"`{kind}`", readme)

    def _split_vb(self):
        from types import SimpleNamespace as NS
        vb = _join_volume()
        cfg, parse, principles, anomalies = _split_volume(rows=(8, 4))
        return vb, NS(cfg=cfg, parse=parse, principles=principles, anomalies=anomalies, held=set(), vid=cfg["volume_id"])

    def test_the_verifier_accepts_split_files_and_rejects_a_broken_split(self):
        _vb, vb = self._split_vb()
        whole = em.volume_index(vb.cfg, vb.parse, vb.principles, vb.anomalies)
        cap = len(whole.encode("utf-8")) // 2
        files = em.volume_index_files(vb.cfg, vb.parse, vb.principles, vb.anomalies, cap=cap)
        files.update(em.topic_files(vb.cfg, vb.parse, vb.principles, index_files=files))
        rep = vv.Report()
        vv.check_split_files(vb, files, rep, cap=cap)
        self.assertTrue(rep.ok, rep.failures())
        name = "parts concatenated equal the unsplit rendering"
        part = _part_fronts(files, "index.md")[1][0]
        row = _table_rows(files[part])[0]
        cases = {
            "changed row": dict(files, **{part: files[part].replace(row, row.replace("| GI", "| GI9", 1), 1)}),
            "missing part": {k: v for k, v in files.items() if k != part},
            "unlisted part": dict(files, **{"index-99.md": files[part]}),
        }
        for label, bad in cases.items():
            rep = vv.Report()
            vv.check_split_files(vb, bad, rep, cap=cap)
            self.assertIn(name, [f.split(":")[0] for f in rep.failures()], label)
        # the joined view gives the content checks the unsplit file
        self.assertEqual(vv.joined_view(files)["index.md"], whole)
        self.assertFalse([k for k in vv.joined_view(files) if re.fullmatch(r"index-[0-9]{2}\.md", k)])

    def test_the_verifier_rejects_a_topic_link_to_a_part_that_does_not_hold_the_topic(self):
        _vb, vb = self._split_vb()
        whole = em.volume_index(vb.cfg, vb.parse, vb.principles, vb.anomalies)
        files = em.volume_index_files(vb.cfg, vb.parse, vb.principles, vb.anomalies, cap=len(whole.encode("utf-8")) // 2)
        topics = em.topic_files(vb.cfg, vb.parse, vb.principles, index_files=files)
        files.update(topics)
        rep = vv.Report()
        vv.check_topic_index_links(vb, files, rep)
        self.assertTrue(rep.ok, rep.failures())
        holder = re.search(r"\]\(\.\./(index-[0-9]{2}\.md)\)", files["topics/L-a-02.md"]).group(1)
        bad = dict(files, **{"topics/L-a-02.md": files["topics/L-a-02.md"].replace(f"](../{holder})", "](../index.md)")})
        rep = vv.Report()
        vv.check_topic_index_links(vb, bad, rep)
        self.assertIn("each topic file links the index part that holds its topic", [f.split(":")[0] for f in rep.failures()])

    def test_every_vault_file_is_checked_against_the_cap(self):
        files = {"index.md": "x" * 10, "Principles/p001.md": "ن" * 20, "volume-details.md": "y"}
        rep = vv.Report()
        vv.check_file_size(files, rep, cap=30)
        self.assertIn("every vault file is at most 30 bytes", [f.split(":")[0] for f in rep.failures()])
        rep = vv.Report()
        vv.check_file_size(files, rep, cap=40)
        self.assertTrue(rep.ok, rep.failures())


def _word_volumes():
    """Word entries of two volumes as em.word_index_entries reads them back from an index.md: (keyword cell, file stem)."""
    return [("Admin-principles-1443-v6", [("الدَّعْوَى الإدارية", "p010"), ("الـدعوى — قرار", "d001"), ("الدعوى", "p002"), ("الدعوى", "p002")]),
            ("Admin-principles-1442", [("بطلان الدعوى (2)", "p007"), ("ءامن", "p001")])]


class WordIndexTest(unittest.TestCase):
    """Revision 28/11/2026-b (1): Saudi-Principles/words/ and words.md, the word index over the printed index entries."""

    def test_a_word_is_a_maximal_run_of_arabic_letters_looked_up_without_tashkeel_and_tatweel(self):
        self.assertEqual(em.index_words("المختص بالفصل (2) في منازعاتها/أ"), ["المختص", "بالفصل", "في", "منازعاتها", "أ"])
        self.assertEqual(em.index_words("الدَّعْوَى"), ["الدَّعْوَى"])  # the marks belong to the word as printed
        self.assertEqual(em.index_words("ـ ، 12"), [])  # a run without a letter is no word
        self.assertEqual(em.word_lookup_form("الدَّعْوَى"), "الدعوى")
        self.assertEqual(em.word_lookup_form("الـدعـوى"), "الدعوى")
        nfd = unicodedata.normalize("NFD", "إلغاء")
        self.assertNotEqual(nfd, "إلغاء")
        self.assertEqual(em.word_lookup_form(nfd), "إلغاء")  # NFC first: the hamza forms stay letters

    def test_the_word_file_is_named_by_the_first_letter_of_the_lookup_form(self):
        for word, slug in (("الدعوى", "a"), ("إلغاء", "a"), ("آثار", "a"), ("أتعاب", "a"), ("بطلان", "b"), ("هيئة", "h2"), ("ظلم", "z2")):
            self.assertEqual(em.word_letter_slug(word), slug, word)
        self.assertEqual(em.word_letter_slug("ءامن"), "u0621")  # outside the fixed table: «u» and the code point
        self.assertEqual(em.word_letter_slug("ڤيلا"), "u06a4")

    def test_word_entries_are_read_back_from_the_volume_index_rows(self):
        files = {"index.md": em.rtl_file({"volume_id": "V"}, [
            "# فهرس", "", *em.INDEX_TABLE_HEADER,
            "| [المختص بالفصل](Principles/p150.md) | P0150 | G0807 | GI0004 |",
            "| [قرار الجمعية](Principles/d001.md) | D0001 | G0001 | GI0004 |",
            "| [نسخة مكررة](Principles/p020-dup1.md) | P0020 | G0002 | GI0004 |",
            f"| عنوان محجوز ({em.HELD_MARK}) | P0061 | G0003 | GI0005 |", ""])}
        self.assertEqual(em.word_index_entries(files), [("المختص بالفصل", "p150"), ("قرار الجمعية", "d001"), ("نسخة مكررة", "p020-dup1")])

    def test_each_word_lists_its_printed_forms_and_its_ids_as_sorted_relative_links(self):
        files = em.word_index_files(_word_volumes())
        self.assertEqual(sorted(files), ["words.md", "words/a.md", "words/b.md", "words/q.md", "words/u0621.md"])
        body = vv.split_front(files["words/a.md"])[1]
        self.assertIn("## الدعوى", body)
        self.assertEqual(body.count("## الدعوى\n"), 1)  # one entry per lookup form
        block = body.split("## الدعوى\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("الصيغ المطبوعة: الدعوى، الدَّعْوَى، الـدعوى\n", block)  # every printed form seen, in code-point order
        lines = re.findall(r"^- ([A-Za-z0-9-]+): (.+)$", block, re.MULTILINE)
        # revision 07/12/2026 (11): one compact line per volume, by volume, then principles before decisions, by number
        self.assertEqual(lines, [("Admin-principles-1442", "p007"), ("Admin-principles-1443-v6", "p002 p010 d001")])
        self.assertIn("(../words.md)", body)
        catalog = files["words.md"]
        self.assertIn("(words/a.md)", catalog)
        self.assertIn("(words/u0621.md)", catalog)
        self.assertEqual(files, em.word_index_files(list(reversed(_word_volumes()))))  # deterministic whatever the input order
        for name, text in files.items():
            self.assertEqual(unicodedata.normalize("NFC", text), text, name)

    def test_the_word_catalog_counts_the_words_of_each_letter_file(self):
        files = em.word_index_files(_word_volumes())
        front = em.load_yaml(vv.split_front(files["words.md"])[0])
        # words: الدعوى الإدارية (a) · قرار (q) · بطلان (b) · ءامن (u0621); the table order first, then the fallbacks
        self.assertEqual([(f["file"], f["word_count"]) for f in front["files"]],
                         [("words/a.md", 2), ("words/b.md", 1), ("words/q.md", 1), ("words/u0621.md", 1)])
        self.assertEqual(front["word_count"], 5)

    def test_a_letter_file_above_the_cap_is_split_into_parts_listed_by_it(self):
        entries = [(f"الكلمة{chr(0x628 + i % 20)}{'ب' * (i % 7)} الدعوى", f"p{i:03d}") for i in range(1, 300)]
        volumes = [("Admin-principles-1442", entries)]
        whole = em.word_index_files(volumes, cap=10**9)
        cap = 6000
        files = em.word_index_files(volumes, cap=cap)
        parts = sorted(k for k in files if re.fullmatch(r"words/a-[0-9]{2}\.md", k))
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(len(t.encode("utf-8")) <= cap for t in files.values()))
        front = em.load_yaml(vv.split_front(files["words/a.md"])[0])
        self.assertEqual([p["file"] for p in front["parts"]], [k.split("/")[1] for k in parts])
        for p in front["parts"]:
            self.assertIn(f"({p['file']})", files["words/a.md"])
            pf = em.load_yaml(vv.split_front(files["words/" + p["file"]])[0])
            self.assertEqual((pf["part_of"], pf["first_word"], pf["last_word"]), ("a.md", p["first_word"], p["last_word"]))

        def id_lines(texts):
            out, word = [], None
            for t in texts:
                for line in vv.split_front(t)[1].split("\n"):
                    if line.startswith("## "):
                        word = line[3:]
                    elif line.startswith("- [Admin"):
                        out.append((word, line))
            return out
        # «الدعوى» carries 299 ids and continues over parts under its repeated heading: nothing lost, nothing added
        self.assertEqual(id_lines(files[k] for k in parts), id_lines([whole["words/a.md"]]))
        self.assertEqual(front["word_count"], em.load_yaml(vv.split_front(whole["words/a.md"])[0])["word_count"])

    def test_the_verifier_checks_the_word_index_against_its_recomputation_and_the_files(self):
        volumes = _word_volumes()
        coll = em.word_index_files(volumes)
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "index.md").write_text("x", encoding="utf-8")  # words.md links the registry
            for folder, entries in volumes:
                for _label, stem in entries:
                    (Path(root) / folder / "Principles").mkdir(parents=True, exist_ok=True)
                    (Path(root) / folder / "Principles" / f"{stem}.md").write_text("x", encoding="utf-8")
            rep = vv.Report()
            vv.check_word_files(coll, volumes, rep, [Path(root)])
            self.assertTrue(rep.ok, rep.failures())
            rep = vv.Report()
            vv.check_collection_navigation(coll, rep, [Path(root)])  # links resolve relative to words/
            self.assertTrue(rep.ok, rep.failures())
            changed = dict(coll, **{"words/b.md": coll["words/b.md"].replace("بطلان", "بطلا", 1)})
            missing = {k: v for k, v in coll.items() if k != "words/u0621.md"}
            stale = dict(coll, **{"words/z.md": coll["words/b.md"]})
            for bad in (changed, missing, stale):
                rep = vv.Report()
                vv.check_word_files(bad, volumes, rep, [Path(root)])
                self.assertIn("word index files equal their recomputation", [f.split(":")[0] for f in rep.failures()])
            (Path(root) / "Admin-principles-1442" / "Principles" / "p007.md").unlink()
            rep = vv.Report()
            vv.check_word_files(coll, volumes, rep, [Path(root)])
            self.assertEqual([f.split(":")[0] for f in rep.failures()], ["every principle_id of the word index names an existing file"])
            (Path(root) / "Admin-principles-1442" / "Principles" / "p007.md").write_text("x", encoding="utf-8")
            rep = vv.Report()
            vv.check_word_files(coll, volumes, rep, [Path(root)], cap=200)
            self.assertIn("every word index file is at most 200 bytes", [f.split(":")[0] for f in rep.failures()])

    def test_word_files_are_navigation_files_of_named_kinds(self):
        self.assertTrue(vv.is_navigation("words.md"))
        self.assertTrue(vv.is_navigation("words/a-03.md"))
        self.assertEqual(em.vault_file_kind("words.md"), "words.md")
        self.assertEqual(em.vault_file_kind("words/a.md"), "words/<letter_slug>.md")
        self.assertEqual(em.vault_file_kind("words/u0621.md"), "words/<letter_slug>.md")
        self.assertEqual(em.vault_file_kind("words/a-03.md"), "words/<letter_slug>-NN.md")
        agents = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), _guide_volumes())["AGENTS.md"]
        for phrase in ("[words.md](words.md)", "`words/<letter_slug>.md`", "`words/<letter_slug>-NN.md`", "By index keyword", "tashkeel", "tatweel", "`u0621`"):
            self.assertIn(phrase, agents)



def _sqlite_volume(cfg=None):
    """The join volume of _join_volume with an own ruling reference (principle 1) and a marked title (principle 2), as
    one volume of the SQL copy (revision 28/11/2026-b (5)); `cfg` gives it another volume identity."""
    vb = _join_volume()
    if cfg is not None:
        vb.cfg, vb.vid = cfg, cfg["volume_id"]
    f = vb.principles["1"].facets[0]
    f.references = [vi.RulingRef("(ب/3011/1442)", "ب", "3011", "1442", "page[15]:r1")]
    f.reference_line = "(ب/3011/1442)"
    vb.principles["2"].facets[0].title_ar = "الدَّعْوَى الإداريّة"
    vb.principles["2"].facets[0].wording_paragraphs = ["سطر أول.", "سطر ثانٍ."]
    vb.table_joins = em.table_index_joins(vb.parse, vb.principles, vb.held)
    return vb


def _sqlite_ro(path):
    import sqlite3
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


class SqliteCopyTest(unittest.TestCase):
    """Revision 28/11/2026-b (5): Saudi-Principles/principles.sqlite, written by the build from the same records as
    the Markdown, deterministic, and verified against the published Markdown."""

    def setUp(self):
        import vault_sqlite as vs
        self.vs = vs
        self.tmp = Path(tempfile.mkdtemp(prefix="sqlite-copy-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, vbs, name="principles.sqlite"):
        path = self.tmp / name
        self.vs.write_database(path, self.vs.database_rows(vbs, files={vb.vid: _join_files(vb) for vb in vbs}))
        return path

    def test_rows_are_the_records_of_the_markdown(self):
        vb = _sqlite_volume()
        rows = self.vs.database_rows([vb])
        vid = vb.vid
        principles = {r[0]: r for r in rows["principles"]}
        self.assertEqual(sorted(principles), sorted(vm.principle_id(vid, k) for k in vb.principles))
        front = em.principle_front(vb.cfg, vb.principles["1"], vb.held, vb.table_joins.ruling_index.get("1"))
        cols = self.vs.COLUMNS["principles"]
        one = dict(zip(cols, principles[f"{vid}:p001"]))
        self.assertEqual(one["citation_ar"], front["citation_ar"])
        self.assertEqual(one["citation_en"], front["citation_en"])
        self.assertEqual(one["principle_title_ar"], front["principle_title_ar"])
        self.assertEqual(one["path"], f"{vid}/Principles/p001.md")
        self.assertEqual(one["kind"], "p")
        self.assertEqual(dict(zip(cols, principles[f"{vid}:d001"]))["kind"], "d")
        # one listing per facet: principle 3 has two
        listings = [dict(zip(self.vs.COLUMNS["listings"], r)) for r in rows["listings"]]
        self.assertEqual(len(listings), sum(len(p.facets) for p in vb.principles.values()))
        self.assertEqual([l["facet"] for l in listings if l["principle_id"] == f"{vid}:p003"], [1, 2])
        two = next(l for l in listings if l["principle_id"] == f"{vid}:p002")
        self.assertEqual((two["title_ar"], two["body"], two["topic_id"]), ("الدَّعْوَى الإداريّة", "سطر أول.\nسطر ثانٍ.", f"{vid}:L-a-01"))
        self.assertEqual([r[2] for r in rows["ruling_refs"]], ["(ب/3011/1442)"])
        ri = [dict(zip(self.vs.COLUMNS["ruling_index"], r)) for r in rows["ruling_index"] if r[0] == f"{vid}:p001"]
        self.assertEqual(json.loads(ri[0]["cells"]), vb.table_joins.ruling_index["1"][0]["cells"])
        self.assertEqual(ri[0]["join_basis"], "number_and_page")
        inst = [dict(zip(self.vs.COLUMNS["instruments"], r)) for r in rows["instruments"]]
        self.assertEqual(len(inst), 2)
        links = [dict(zip(self.vs.COLUMNS["instrument_links"], r)) for r in rows["instrument_links"]]
        self.assertIn(("15", f"{vid}:p001", "exact"), [(l["page"], l["principle_id"], l["basis"]) for l in links])
        self.assertEqual([r[0] for r in rows["topics"]], [f"{vid}:L-a-01"])
        self.assertEqual(rows["meta"], [(self.vs.SCHEMA_VERSION, f'["{vid}"]', self.vs.NOTES)])

    def test_the_file_is_written_in_one_transaction_with_fixed_settings_and_no_journal_left(self):
        path = self._write([_sqlite_volume()])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["principles.sqlite"])  # no -journal, no -wal
        con = _sqlite_ro(path)
        try:
            self.assertEqual(con.execute("PRAGMA page_size").fetchone()[0], 4096)
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for t in ("meta", "volumes", "principles", "listings", "ruling_refs", "ruling_index", "instruments", "instrument_links",
                      "topics", "shared_with", "anomalies", "listings_fts"):
                self.assertIn(t, names)
            fts = con.execute("SELECT sql FROM sqlite_master WHERE name = 'listings_fts'").fetchone()[0]
            self.assertIn("fts5", fts)
            self.assertIn("unicode61 remove_diacritics 2", fts)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")}
            for name in ("listings_topic_id", "listings_page_id", "instrument_links_principle_id", "instrument_links_page"):
                self.assertIn(name, idx)
        finally:
            con.close()

    def test_equal_records_give_equal_bytes_whatever_their_order(self):
        a = self._write([_sqlite_volume(), _sqlite_volume(CFG_ONE_YEAR)], "a.sqlite")
        b = self._write([_sqlite_volume(CFG_ONE_YEAR), _sqlite_volume()], "b.sqlite")
        vb = _sqlite_volume()
        vb.principles = dict(reversed(list(vb.principles.items())))
        c = self._write([_sqlite_volume(CFG_ONE_YEAR), vb], "c.sqlite")
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertEqual(a.read_bytes(), c.read_bytes())
        vb = _sqlite_volume()
        self.vs.write_database(a, self.vs.database_rows([vb], files={vb.vid: _join_files(vb)}))  # an existing file is replaced, not appended to
        self.assertEqual(a.read_bytes(), self._write([_sqlite_volume()], "d.sqlite").read_bytes())

    def test_full_text_search_finds_a_listing_by_the_lookup_form_of_its_words(self):
        vb = _sqlite_volume()
        con = _sqlite_ro(self._write([vb]))
        try:
            def hits(query):
                return [r[0] for r in con.execute(
                    "SELECT l.principle_id FROM listings_fts AS f JOIN listings AS l ON l.listing_id = f.rowid "
                    "WHERE listings_fts MATCH ? ORDER BY l.principle_id", (query,))]
            self.assertEqual(hits('title_lookup : "الدعوى"'), [f"{vb.vid}:p002"])  # printed «الدَّعْوَى»
            self.assertEqual(hits('title_lookup : "الإدارية"'), [f"{vb.vid}:p002"])
            self.assertEqual(hits('body_lookup : "ثان"'), [f"{vb.vid}:p002"])
        finally:
            con.close()

    def _published(self, vb):
        return {vb.cfg.get("folder_name") or vb.vid: _join_files(vb)}

    def test_the_verifier_accepts_the_copy_of_the_published_markdown(self):
        vb = _sqlite_volume()
        path = self._write([vb])
        rep = vv.Report()
        vv.check_sqlite(path, self._published(vb), rep)
        self.assertTrue(rep.ok, rep.failures())

    def test_the_verifier_rejects_a_copy_that_differs_from_the_markdown(self):
        vb = _sqlite_volume()
        path = self._write([vb])
        files = self._published(vb)
        folder = next(iter(files))
        for rel, old, new in (("Principles/p001.md", "(ب/3011/1442)", "(ب/3012/1442)"),  # a reference
                              ("Principles/p002.md", "سطر ثانٍ.", "سطر ثان."),  # body text
                              ("Principles/p003.md", "عنوان 3", "عنوان 9")):  # a title
            changed = {folder: dict(files[folder], **{rel: files[folder][rel].replace(old, new)})}
            self.assertNotEqual(changed[folder][rel], files[folder][rel])
            rep = vv.Report()
            vv.check_sqlite(path, changed, rep)
            self.assertFalse(rep.ok, rel)
        missing = {folder: {k: v for k, v in files[folder].items() if k != "Principles/p004.md"}}
        rep = vv.Report()
        vv.check_sqlite(path, missing, rep)
        self.assertFalse(rep.ok)
        rep = vv.Report()
        vv.check_sqlite(self.tmp / "absent.sqlite", files, rep)
        self.assertFalse(rep.ok)

    def test_the_verifier_rejects_a_copy_without_the_volume_or_with_a_broken_search_table(self):
        import sqlite3
        vb = _sqlite_volume()
        other = _sqlite_volume(CFG_ONE_YEAR)
        path = self._write([other])
        rep = vv.Report()
        vv.check_sqlite(path, self._published(vb), rep)
        self.assertFalse(rep.ok)
        path = self._write([vb])
        con = sqlite3.connect(path)
        lid, title, sub, body = con.execute("SELECT listing_id, title_lookup, subtopic_lookup, body_lookup FROM listings WHERE principle_id = ?",
                                            (f"{vb.vid}:p002",)).fetchone()
        con.execute("INSERT INTO listings_fts (listings_fts, rowid, title_lookup, subtopic_lookup, body_lookup) VALUES ('delete', ?, ?, ?, ?)",
                    (lid, title, sub, body))
        con.commit()
        con.close()
        rep = vv.Report()
        vv.check_sqlite(path, self._published(vb), rep)
        self.assertTrue(any(f.startswith("principles.sqlite full-text search") for f in rep.failures()), rep.failures())

    def test_a_partial_build_keeps_the_rows_of_the_volumes_it_does_not_build(self):
        a, b = _sqlite_volume(), _sqlite_volume(CFG_ONE_YEAR)
        full = self._write([a, b], "full.sqlite")
        rows = self.vs.database_rows([_sqlite_volume()], previous=full, keep=[b.vid], files={a.vid: _join_files(a)})
        self.assertEqual(rows["meta"], [(self.vs.SCHEMA_VERSION, f'["{a.vid}","{b.vid}"]', self.vs.NOTES)])
        partial = self.tmp / "partial.sqlite"
        self.vs.write_database(partial, rows)
        self.assertEqual(partial.read_bytes(), full.read_bytes())
        # without a previous copy the unbuilt volume is simply not held
        self.assertEqual(self.vs.database_rows([a], previous=self.tmp / "none.sqlite", keep=[b.vid])["meta"],
                         [(self.vs.SCHEMA_VERSION, f'["{a.vid}"]', self.vs.NOTES)])

    def test_the_staged_copy_is_moved_into_place_without_a_temporary_file_in_the_vault(self):
        staged = self._write([_sqlite_volume()], "staged.sqlite")
        data = staged.read_bytes()
        vault = self.tmp / "vault"
        vault.mkdir()
        (vault / "principles.sqlite").write_bytes(b"old")
        pipeline.publish_sqlite(staged, vault / "principles.sqlite")
        self.assertEqual((vault / "principles.sqlite").read_bytes(), data)
        self.assertEqual(sorted(p.name for p in vault.iterdir()), ["principles.sqlite"])

    def test_the_guide_names_the_sql_copy_its_tables_and_example_queries(self):
        self.assertEqual(em.vault_file_kind("principles.sqlite"), "principles.sqlite")
        guides = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), _guide_volumes())
        self.assertIn("`principles.sqlite`", guides["AGENTS.md"])
        agents = guides["DATA.md"]  # the SQL copy is described in DATA.md (revision 07/12/2026 (17))
        self.assertIn("authority", agents)
        for t in self.vs.TABLES:
            self.assertIn(f"`{t}`", agents)
        self.assertGreaterEqual(agents.count("SELECT "), 2)
        self.assertNotIn("SELECT *", agents)
        self.assertIn("`principles.sqlite`", em.collection_readme(_guide_volumes()))
        # the example queries run against a copy
        vb = _sqlite_volume()
        con = _sqlite_ro(self._write([vb]))
        try:
            for sql in re.findall(r"```sql\n(.*?)```", agents, re.DOTALL):
                con.execute(sql.replace("<volume_id>", vb.vid)).fetchall()
        finally:
            con.close()
        self.assertGreaterEqual(len(re.findall(r"```sql\n", agents)), 2)



class CleanVaultTest(unittest.TestCase):
    """Revision 28/11/2026-b (6): the vault holds only the file kinds the specification names, every file named by a
    generated list; verify and build fail on anything else, and nothing but the publication writes under the vault."""

    VOL = "Admin-principles-1442"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="clean-vault-test-"))
        self.vault = self.tmp / "Saudi-Principles"
        self.named = {"README.md", "AGENTS.md", "llms.txt", "CLAUDE.md", "GEMINI.md", "index.md", "topics.md", "words.md", "words/a.md",
                      "principles.sqlite", f"{self.VOL}/index.md", f"{self.VOL}/index-01.md", f"{self.VOL}/volume-details.md",
                      f"{self.VOL}/Principles/p001.md", f"{self.VOL}/topics/L-a-01.md"}
        self._make()

    def _make(self):
        shutil.rmtree(self.vault, ignore_errors=True)
        for rel in self.named:
            (self.vault / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.vault / rel).write_bytes(b"x\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _problems(self):
        return vv.clean_vault_problems(self.vault, self.named, [self.VOL])

    def test_known_file_kinds(self):
        for rel in ("README.md", "topics-x.md", "llms.txt", "principles.sqlite", "words/a-01.md", f"{self.VOL}/rulings-index-02.md",
                    f"{self.VOL}/Principles/d001.md", f"{self.VOL}/topics/L-d-05-01.md"):
            self.assertTrue(vv.is_known_vault_file(rel), rel)
        for rel in ("desktop.ini", "Thumbs.db", ".DS_Store", "principles.sqlite-journal", "principles.sqlite-wal", "principles.sqlite-shm",
                    "notes.txt", f"{self.VOL}/llms.txt", f"{self.VOL}/principles.sqlite", f"{self.VOL}/Principles/Thumbs.db",
                    f"{self.VOL}/Principles/x/p001.md", "words/x/a.md", ".hidden.md", "scripts/run.py", f"{self.VOL}/topics/desktop.ini"):
            self.assertFalse(vv.is_known_vault_file(rel), rel)

    def test_a_vault_of_named_files_is_clean(self):
        self.assertEqual(self._problems(), [])

    def test_every_stray_file_or_folder_is_a_problem(self):
        cases = ["desktop.ini", "Thumbs.db", ".DS_Store", "principles.sqlite-journal", "principles.sqlite-wal", "principles.sqlite-shm",
                 f"{self.VOL}/Principles/desktop.ini", "words/.DS_Store", f"{self.VOL}/Principles/p999.md", "topics-old.md",
                 f".{self.VOL}.incoming/index.md", f".{self.VOL}.replaced/index.md", "Admin-principles-9999/index.md",
                 "__pycache__/x.pyc", f"{self.VOL}/notes/n1.md", "build.log"]
        for rel in cases:
            with self.subTest(rel=rel):
                path = self.vault / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
                problems = self._problems()
                self._make()
                self.assertTrue(problems)
                self.assertTrue(any(rel in p or rel.rsplit("/", 1)[0] in p for p in problems), problems)

    def test_an_empty_folder_no_list_names_is_a_problem(self):
        (self.vault / f"{self.VOL}" / "notes").mkdir()
        (self.vault / ".tmp").mkdir()
        problems = self._problems()
        self.assertTrue(any("notes" in p for p in problems), problems)
        self.assertTrue(any(".tmp" in p for p in problems), problems)

    def test_a_leftover_swap_folder_is_named_as_such(self):
        (self.vault / f".{self.VOL}.replaced").mkdir()
        self.assertTrue(any("leftover" in p and f".{self.VOL}.replaced" in p for p in self._problems()))

    def test_the_check_reports_one_line(self):
        rep = vv.Report()
        vv.check_clean_vault(self.vault, self.named, [self.VOL], rep)
        self.assertTrue(rep.ok, rep.failures())
        (self.vault / "Thumbs.db").write_bytes(b"x")
        rep = vv.Report()
        vv.check_clean_vault(self.vault, self.named, [self.VOL], rep)
        self.assertEqual([f.split(":")[0] for f in rep.failures()], [vv.CLEAN_VAULT_CHECK])

    def test_the_published_lists_are_the_ledger_of_the_publication(self):
        project = pipeline.Project(self.tmp)
        self.assertEqual(pipeline.published_lists(project), set())
        pipeline.write_yaml(project.work / "ledger" / "manifest.yaml",
                            {self.VOL: {"index.md": "0", "Principles/p001.md": "1"}, "collection": {"README.md": "2", "words/a.md": "3"},
                             "principles.sqlite": "4"})
        self.assertEqual(pipeline.published_lists(project),
                         {f"{self.VOL}/index.md", f"{self.VOL}/Principles/p001.md", "README.md", "words/a.md", "principles.sqlite"})

    def test_the_sql_copy_crossing_a_drive_takes_no_temporary_file_under_the_vault(self):
        import vault_sqlite as vs
        staged = self.tmp / "staged.sqlite"
        staged.write_bytes(b"new")
        published = self.vault / "principles.sqlite"
        real = vs.os.replace
        sources = []

        def replace(src, dst):
            sources.append(Path(src))
            if Path(src) == staged:
                raise OSError(18, "cross-device link")
            return real(src, dst)

        with mock.patch.object(vs.os, "replace", replace):
            vs.replace_file(staged, published)
        self.assertEqual(published.read_bytes(), b"new")
        self.assertTrue(all(self.vault not in p.parents for p in sources[1:]), sources)
        self.assertEqual(self._problems(), [])

    def test_the_guide_and_readme_name_the_clean_vault_rule(self):
        coll, _guide, _paths = _guide_collection()
        agents, readme = coll["AGENTS.md"], coll["README.md"]
        for phrase in ("`.incoming`", "`.replaced`", "`desktop.ini`", "not part of the vault", "`llms.txt`", "`principles.sqlite`"):
            self.assertIn(phrase, agents)
        self.assertNotIn("no search index", agents)
        self.assertIn("principles and decisions apart", agents)
        for phrase in ("`llms.txt`", "`principles.sqlite`", "`.incoming`", "ويرفض البناء والتحقق"):
            self.assertIn(phrase, readme)


def _names(rep) -> list[str]:
    return [f.split(":")[0] for f in rep.failures()]


class ReviewOf2811bTest(unittest.TestCase):
    """The fixes of the review of revision 28/11/2026-b."""

    def setUp(self):
        import vault_sqlite as vs
        self.vs = vs
        self.tmp = Path(tempfile.mkdtemp(prefix="review-2811b-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _copy(self, vb, name="principles.sqlite"):
        files = _join_files(vb)
        path = self.tmp / name
        self.vs.write_database(path, self.vs.database_rows([vb], files={vb.vid: files}))
        return path, files

    def _edited(self, path, sql, args=()):
        import sqlite3
        out = self.tmp / "edited.sqlite"
        shutil.copy(path, out)
        con = sqlite3.connect(out)
        self.assertGreater(con.execute(sql, args).rowcount, 0, sql)
        con.commit()
        con.close()
        return out

    # (1) check_sqlite: a missing listing, and every column compared with a fresh derivation

    def test_check_sqlite_rejects_a_copy_without_one_listing_of_a_file(self):
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        rep = vv.Report()
        vv.check_sqlite(path, {vb.vid: files}, rep)
        self.assertTrue(rep.ok, rep.failures())
        holed = self._edited(path, "DELETE FROM listings WHERE principle_id = ? AND facet = 2", (f"{vb.vid}:p003",))
        rep = vv.Report()
        vv.check_sqlite(holed, {vb.vid: files}, rep)
        self.assertIn("principles.sqlite rows equal the published Markdown values", _names(rep))

    def test_the_copy_rows_equal_a_fresh_derivation_of_the_records(self):
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        rep = vv.Report()
        vv.check_sqlite_records(path, [(vb, files)], rep)
        self.assertTrue(rep.ok, rep.failures())
        pid = f"{vb.vid}:p001"
        for sql, args in (("UPDATE listings SET page_label = '9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET page_id = 'G9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET index_page_id = 'GI9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET letter = 'x' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET topic_id = NULL WHERE principle_id = ?", (pid,)),
                          ("UPDATE topics SET row_count = 0", ()),
                          ("UPDATE instrument_links SET principle_id = ? WHERE rowid = (SELECT min(rowid) FROM instrument_links)", (f"{vb.vid}:d001",)),
                          ("UPDATE ruling_refs SET ruling_ref_id = 'bogus'", ()),
                          ("UPDATE volumes SET markdown_sha256 = 'stale'", ())):
            rep = vv.Report()
            vv.check_sqlite_records(self._edited(path, sql, args), [(vb, files)], rep)
            self.assertEqual(_names(rep), ["principles.sqlite rows equal a fresh derivation from the records"], sql)

    def test_check_sqlite_compares_pages_letters_topics_and_links_with_the_markdown(self):
        """Final re-review 1: a wrong derivation that writes wrong pages passes the fresh-derivation check (same
        function), so check_sqlite compares these columns with the published index rows themselves."""
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        pid = f"{vb.vid}:p001"
        for sql, args in (("UPDATE listings SET page_label = '9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET page_id = 'G9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET index_page_id = 'GI9999' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET letter = 'x' WHERE principle_id = ?", (pid,)),
                          ("UPDATE listings SET topic_id = NULL WHERE principle_id = ?", (pid,)),
                          ("UPDATE topics SET row_count = 0", ()),
                          ("UPDATE instrument_links SET principle_id = ? WHERE rowid = (SELECT min(rowid) FROM instrument_links)", (f"{vb.vid}:d001",))):
            rep = vv.Report()
            vv.check_sqlite(self._edited(path, sql, args), {vb.vid: files}, rep)
            self.assertIn("principles.sqlite pages, letters, topics and instrument links equal the published index rows", _names(rep), sql)

    def test_the_index_check_reads_every_printed_letter_heading_form(self):
        """Review 2 (1): the letter heading is printed as the source prints it («حرف (أ):», «حرف(أ)», «حرف ( أ )»);
        the parser accepts all, so the index check reads them all."""
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        con = _sqlite_ro(path)
        try:
            self.assertEqual(vv._sqlite_index_problems(con, vb.vid, files), [])
            for form in ("## حرف (أ):", "## حرف(أ)", "## حرف ( أ )"):
                varied = {rel: t.replace("## حرف (أ)\n", form + "\n") for rel, t in files.items()}
                self.assertNotEqual(varied, files)
                self.assertEqual(vv._sqlite_index_problems(con, vb.vid, varied), [], form)
        finally:
            con.close()

    def test_the_index_check_compares_the_instruments_row_of_a_link(self):
        """Review 2 (2): a link moved to another instruments row fails, as the file prints it on its own row."""
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        moved = self._edited(path, "UPDATE instrument_links SET row_seq = row_seq + 1000 WHERE rowid = (SELECT min(rowid) FROM instrument_links)")
        rep = vv.Report()
        vv.check_sqlite(moved, {vb.vid: files}, rep)
        self.assertIn("principles.sqlite pages, letters, topics and instrument links equal the published index rows", _names(rep))

    def test_the_copy_names_the_markdown_it_was_built_from_and_describes_itself(self):
        vb = _sqlite_volume()
        path, files = self._copy(vb)
        con = _sqlite_ro(path)
        try:
            self.assertEqual(con.execute("SELECT markdown_sha256 FROM volumes").fetchone()[0], self.vs.markdown_digest(files))
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], self.vs.SCHEMA_VERSION)
            notes = con.execute("SELECT notes FROM meta").fetchone()[0]
        finally:
            con.close()
        for phrase in ("authority", "lookup form", "MATCH", "json_each", "markdown_sha256", "Markdown escapes"):
            self.assertIn(phrase, notes)
        stale = dict(files, **{"index.md": files["index.md"].replace("\n", "\n\n", 1)})
        rep = vv.Report()
        vv.check_sqlite(path, {vb.vid: stale}, rep)
        self.assertIn("principles.sqlite rows equal the published Markdown values", _names(rep))

    def test_shared_ids_are_foreign_keys_and_ruling_ref_ids_are_indexed(self):
        import sqlite3
        ddl = "\n".join(self.vs.schema())
        self.assertIn("shared_id TEXT NOT NULL REFERENCES principles(principle_id)", ddl)
        self.assertIn("ON ruling_refs(ruling_ref_id)", ddl)
        vb = _sqlite_volume()
        rows = self.vs.database_rows([vb])
        rows["shared_with"].append((f"{vb.vid}:p001", f"{vb.vid}:p999"))
        with self.assertRaises((ValueError, sqlite3.IntegrityError)):
            self.vs.write_database(self.tmp / "dangling.sqlite", rows)

    # (2) the SQL copy is published first: a copy a reader holds open stops the build before any Markdown

    def _project(self):
        project = pipeline.Project(self.tmp / "project")
        (project.config_dir).mkdir(parents=True)
        project.vault.mkdir(parents=True)
        return project

    def test_the_sql_copy_is_published_before_the_markdown_and_a_failure_replaces_nothing(self):
        project = self._project()
        staged = self.tmp / "staged.sqlite"
        staged.write_bytes(b"new")
        refused = mock.patch.object(pipeline, "publish_sqlite", side_effect=PermissionError(13, "Access is denied"))
        with refused, self.assertRaises(SystemExit) as ctx:
            pipeline.publish_build(project, {}, {"README.md": "x\n"}, staged)
        self.assertIn("nothing replaced", str(ctx.exception))
        self.assertEqual(list(project.vault.iterdir()), [])
        order = []
        with mock.patch.object(pipeline, "publish_sqlite", side_effect=lambda *a: order.append("sqlite")), \
                mock.patch.object(pipeline, "write_text", side_effect=lambda path, text: order.append(Path(path).name)), \
                mock.patch.object(pipeline, "sha256_file", return_value="0"), mock.patch.object(pipeline, "write_yaml"), \
                mock.patch.object(vv, "clean_vault_problems", return_value=[]):
            pipeline.publish_build(project, {}, {"README.md": "x\n"}, staged)
        # the SQL copy, then the JSON exports with manifest.json last (revision 02/12/2026), then the Markdown
        n = len(pipeline.ROOT_DATA_FILES)
        self.assertEqual(order[:n + 1], ["sqlite"] * n + ["README.md"])

    @unittest.skipUnless(sys.platform == "win32", "Windows refuses to replace a file another process holds open")
    def test_a_copy_held_open_by_a_reader_stops_the_build_before_any_markdown(self):
        import sqlite3
        project = self._project()
        published = project.vault / self.vs.SQLITE_NAME
        self.vs.write_database(published, self.vs.database_rows([_sqlite_volume()]))
        before = published.read_bytes()
        staged = self.tmp / "staged.sqlite"
        self.vs.write_database(staged, self.vs.database_rows([_sqlite_volume(CFG_ONE_YEAR)]))
        reader = sqlite3.connect(published)
        try:
            reader.execute("SELECT count(*) FROM listings").fetchone()
            with self.assertRaises(SystemExit) as ctx:
                pipeline.publish_build(project, {}, {"README.md": "x\n"}, staged)
        finally:
            reader.close()
        self.assertIn("nothing replaced", str(ctx.exception))
        self.assertFalse((project.vault / "README.md").exists())
        self.assertEqual(published.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in project.vault.parent.iterdir() if p.name.endswith(".incoming")), [])

    # (3) the word index is checked against its entries independently of the code that wrote it

    def _word_root(self, volumes):
        root = self.tmp / "vault"
        (root / "index.md").parent.mkdir(parents=True, exist_ok=True)
        (root / "index.md").write_text("x", encoding="utf-8")
        for folder, entries in volumes:
            for _label, stem in entries:
                (root / folder / "Principles").mkdir(parents=True, exist_ok=True)
                (root / folder / "Principles" / f"{stem}.md").write_text("x", encoding="utf-8")
        return root

    def test_the_word_check_does_not_trust_the_word_index_it_checks(self):
        volumes = _word_volumes()
        root = self._word_root(volumes)
        rep = vv.Report()
        vv.check_word_files(em.word_index_files(volumes), volumes, rep, [root])
        self.assertTrue(rep.ok, rep.failures())
        real_index, real_words = em.word_index, em.index_words

        def forgetful(vols):  # forgets the first id of «الدعوى»
            index = real_index(vols)
            index["الدعوى"]["ids"] = index["الدعوى"]["ids"][1:]
            return index
        for name, broken in (("word_index", forgetful), ("index_words", lambda t: [w for w in real_words(t) if not w.startswith("ب")])):
            with mock.patch.object(em, name, broken):
                coll = em.word_index_files(volumes)
                rep = vv.Report()
                vv.check_word_files(coll, volumes, rep, [root])
            self.assertIn("every word of the word index entries is listed with its ids, and nothing else", _names(rep), name)

    # (4) a mark inside a word belongs to the word

    def test_a_mark_inside_a_word_does_not_split_it(self):
        for word in ("الحكمؘة", "الحكمࣰة", "الدَّعْوَى"):
            self.assertEqual(em.index_words(f"({word}) 2"), [word])
        self.assertEqual(em.word_lookup_form("الحكمؘة"), "الحكمة")
        # final re-review 3: the word pattern and the verifier's Unicode reading agree on every Arabic code point
        for cp in range(0x0600, 0x0900):
            c = chr(cp)
            self.assertEqual(bool(em.RE_WORD.fullmatch(c)), vv._is_word_char(c), f"U+{cp:04X}")

    # (5) one name for a volume folder

    def test_a_folder_name_other_than_the_volume_id_is_refused(self):
        project = self._project()
        vid = "Admin-principles-1442"
        path = project.config_dir / f"{vid}.yaml"
        path.write_text(f'volume_id: "{vid}"\nfolder_name: "{vid}"\n', encoding="utf-8")
        self.assertEqual(project.load_config(vid)["volume_id"], vid)
        path.write_text(f'volume_id: "{vid}"\nfolder_name: "X"\n', encoding="utf-8")
        with self.assertRaises(SystemExit):
            project.load_config(vid)

    # (6) the 1444 page swap: both principles flagged

    def test_the_1444_page_swap_flags_both_principles(self):
        cfg = em.load_yaml((ROOT / "config" / "volumes" / "Admin-principles-1444-v6.yaml").read_text(encoding="utf-8"))
        recs = {vm.record_key(r.get("principle")): r for r in cfg["source_anomalies"]}
        self.assertIn("39", recs)
        self.assertIn("2", recs)
        rec = recs["2"]
        self.assertEqual(list(rec), list(recs["39"]))
        for k, v in rec.items():
            self.assertEqual(v, unicodedata.normalize("NFC", v), k)
        for part in ("(2)", "197", "6", "(39)"):
            self.assertIn(part, rec["note_ar"])

    # (7)-(17) what a reader must know

    def test_the_guide_states_what_the_readers_must_know(self):
        coll, _guide, _paths = _guide_collection()
        agents, readme, registry = coll["AGENTS.md"] + coll["DATA.md"], coll["README.md"], coll["index.md"]
        for phrase in (
                "A principle file does not show the page of one `##` section",  # (7)
                "`وال`", "`بال`", "`لل`", "`فال`", "`كال`",  # (8) proclitic forms
                "a binary SQLite file",  # (10)
                "the pipeline keeps those lists outside the vault",  # (11)
                "Reduce the `MATCH` string to the lookup form",  # (13)
                "`listings.page_id` and `listings.index_page_id` are plain ids",  # (14)
                "`listings.page_id` is NULL",
                "Markdown backslash escapes removed",  # (15)
                "`volumes.markdown_sha256`", "`meta.notes`",  # (16)
                "`anomalies.principle_id`"):  # (17)
            self.assertIn(phrase, agents)
        self.assertIn("لا يتجاوز ملف Markdown", readme)  # (9), revision 07/12/2026: the size rule names Markdown files
        self.assertIn("(words.md)", registry)  # (12)
        front = em.load_yaml(vv.split_front(registry)[0])
        self.assertEqual([v.get("decision_count") for v in front["volumes"]], [0, 0])
        one = pipeline.volume_summary({"volume_id": "Admin-principles-1442", "collection_name_ar": "م", "collection_name_en": "P", "year_hijri": "1442"}, 5, 5, 0, 2)
        self.assertEqual(em.load_yaml(vv.split_front(em.collection_registry([one]))[0])["volumes"][0]["decision_count"], 2)


class CrosscheckReverseTest(unittest.TestCase):
    """The reverse direction of the cross-check: the second reader's words inside a facet's wording lines that the
    vault does not have. Poppler's -bbox-layout output gives each word's box and writes its glyphs left to right,
    so an Arabic line arrives left to right with each word reversed («دعوى» as «ىوعد»); the words absent from the
    vault are listed in reading order."""

    HTML = (
        '<doc>\n  <page width="481.89" height="680.31">\n    <flow>\n      <block xMin="1" yMin="1" xMax="2" yMax="2">\n'
        '        <line xMin="100" yMin="100" xMax="300" yMax="118">\n'
        '          <word xMin="100.0" yMin="100.0" xMax="140.0" yMax="118.0">ىوعد</word>\n'
        '          <word xMin="150.0" yMin="100.0" xMax="200.0" yMax="118.0">ض�يوعتلا</word>\n'
        '          <word xMin="210.0" yMin="100.0" xMax="230.0" yMax="118.0">&amp;12</word>\n'
        '        </line>\n      </block>\n    </flow>\n  </page>\n  <page width="481.89" height="680.31">\n  </page>\n</doc>\n')

    @staticmethod
    def visual(text: str) -> list[str]:
        """The words of a logical Arabic line as Poppler's -bbox writes them: the words left to right, each reversed."""
        return [w[::-1] for w in reversed(text.split())]

    def test_the_bbox_output_is_read_page_by_page_line_by_line(self):
        pages = vv.pdftotext_bbox_pages(self.HTML)
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[1], [])
        (line,) = pages[0]
        self.assertEqual([t for _box, t in line], ["ىوعد", "ضيوعتلا", "&12"])  # as drawn, left to right; U+FFFD dropped
        self.assertEqual(line[0][0], (100.0, 100.0, 140.0, 118.0))

    def test_only_words_inside_the_facets_line_boxes_are_taken(self):
        line = [((10.0, 100.0, 40.0, 118.0), "أ"), ((50.0, 100.0, 90.0, 118.0), "ب"), ((300.0, 100.0, 340.0, 118.0), "ج"),
                ((100.0, 100.0, 140.0, 118.0), "د")]
        other = [((10.0, 300.0, 40.0, 318.0), "هـ")]
        # the facet's cell line spans x 0..150; the word at x 300 belongs to another cell of the same row
        self.assertEqual(vv.reader_runs([line, other], [(0.0, 99.5, 150.0, 118.5)]), [["أ", "ب", "د"]])
        # one printed line the reader cut into pieces is one run, left to right
        pieces = [[((60.0, 100.0, 90.0, 118.0), "ب")], [((10.0, 100.0, 40.0, 118.0), "أ")], [((100.0, 300.0, 140.0, 318.0), "و")]]
        self.assertEqual(vv.reader_runs(pieces, [(0.0, 99.5, 150.0, 118.5), (0.0, 299.5, 150.0, 318.5)]), [["أ", "ب"], ["و"]])
        self.assertEqual(vv.reader_runs([line, other], []), [])

    def test_the_readers_known_defects_are_not_differences(self):
        vault = "إذا كان النزاع متعلقاً بأتعاب محاماة فإن تقديره للبينات قصوراً في التسبيب."
        reader = ("إذا كان النزاع متعلقاً بأتعاب "
                  "حماماة "  # a ligature drawn in another order
                  "فإن تقديرهللبينات "  # two words run together
                  "ق صور اً "  # one word split at a glyph the reader cannot decode
                  "في التسبيب.")
        self.assertEqual(vv.reader_words_absent([self.visual(reader)], vault), [])
        self.assertEqual(vv.reader_words_absent([reader.split()], vault), [])  # a reader that keeps reading order
        # a word split around a mark the reader draws as a token of its own: «ولائيّاً» as «ًا ي ّ ئلاو», «يُسْره،» as «،هر س ْ ُي»
        self.assertEqual(vv.reader_words_absent([["ًا", "ي", "ّ", "ئلاو", "مكامح"]], "محاكم ولائيّاً"), [])
        self.assertEqual(vv.reader_words_absent([["،هر", "س", "ْ", "ُي", "وأ"]], "أو يُسْره،"), [])
        # a word drawn with a mark on every letter arrives as one token per letter: «مُصْدِرُ» as «ر ُ د ِ ص ْ م ُ»
        self.assertEqual(vv.reader_words_absent([["رارقلا", "ر", "ُ", "د", "ِ", "ص", "ْ", "م", "ُ", "ناك"]], "كان مُصْدِرُ القرار"), [])

    def test_a_word_the_vault_lacks_is_listed(self):
        vault = "يكون النزاع متعلقاً بأتعاب تحمله الإدارة"
        reader = "لا يكون الخلاف متعلقاً بأتعاب حمل تحمله الإدارة 1443/12"
        # listed in reading order, reversed, with the token as drawn where its two orders differ
        self.assertEqual(vv.reader_words_absent([self.visual(reader)], vault), ["لا (as drawn ال)", "الخلاف (as drawn فالخلا)", "حمل (as drawn لمح)"])
        # a short word is never accounted for from inside a longer vault word («حمل» in «تحمله»)
        self.assertEqual(vv.reader_words_absent([["لمح"]], "تحمله"), ["حمل (as drawn لمح)"])
        self.assertEqual(vv.reader_words_absent([["12", "(", "."]], "نص"), [])

    def test_a_short_word_dropped_next_to_a_long_one_is_listed(self):
        # joined with its long neighbour, «لا» would form a run of letters found inside the vault's wording; a joined
        # candidate counts as such a run only when every one of its pieces has four letters
        for reader, vault in (("رفض الدعوى شكلاً لا وقبولها", "رفض الدعوى شكلاً وقبولها"),
                              ("مع العلم لم يثبت", "مع العلم يثبت"), ("ليس إلا لا غير", "ليس إلا غير")):
            listed = vv.reader_words_absent([self.visual(reader)], vault)
            self.assertEqual(len(listed), 1, (reader, listed))
            self.assertTrue(listed[0].startswith(("لا", "لم")), listed)

    def test_a_ligature_token_in_logical_order_shows_the_true_word(self):
        # Poppler keeps the text of a ligature glyph in logical order: «لا» arrives as «لا», not «ال»
        (listed,) = vv.reader_words_absent([["زوجي", "لا", "ام"]], "ما يجوز")
        self.assertIn("لا", listed)

    def test_the_run_rule_reads_the_wording_only(self):
        # «خالف» is a run inside the reference line's text, not inside the wording
        self.assertEqual(vv.reader_words_absent([["فلاخ"]], "نص مخالفة", "نص"), ["خالف (as drawn فلاخ)"])
        self.assertEqual(vv.reader_words_absent([["فلاخ"]], "نص مخالفة"), [])

    def test_a_reader_without_word_boxes_fails_the_crosscheck(self):
        failed = mock.Mock(returncode=99, stdout="", stderr="unknown option -bbox-layout")
        with mock.patch.object(vv.subprocess, "run", return_value=failed), self.assertRaises(RuntimeError):
            vv.pdftotext_bbox("pdftotext", "x.pdf")
        empty = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(vv.subprocess, "run", return_value=empty), self.assertRaises(RuntimeError):
            vv.pdftotext_bbox("pdftotext", "x.pdf")


class JsonExportsTest(unittest.TestCase):
    """Revision 02/12/2026: principles.jsonl, principles.schema.json and manifest.json, derived from the rows of the SQL
    copy, deterministic, valid against their schema, and checked against the copy they are built beside."""

    def setUp(self):
        import vault_exports as vx
        import vault_sqlite as vs
        self.vx, self.vs = vx, vs
        self.tmp = Path(tempfile.mkdtemp(prefix="json-exports-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _stage(self, vbs, folder="a"):
        out = self.tmp / folder
        out.mkdir()
        rows = self.vs.database_rows(vbs, files={vb.vid: _join_files(vb) for vb in vbs})
        self.vs.write_database(out / self.vs.SQLITE_NAME, rows)
        self.vx.write_exports(out, rows, out / self.vs.SQLITE_NAME)
        return out

    def _check(self, folder):
        rep = vv.Report()
        vv.check_exports(folder, folder / self.vs.SQLITE_NAME, rep)
        return rep

    def test_one_record_per_file_with_the_values_of_its_frontmatter(self):
        vb = _sqlite_volume()
        out = self._stage([vb])
        lines = (out / self.vx.JSONL_NAME).read_text(encoding="utf-8").split("\n")
        self.assertEqual(lines[-1], "")
        recs = [json.loads(l) for l in lines[:-1]]
        vid = vb.vid
        self.assertEqual([r["principle_id"] for r in recs], sorted(vm.principle_id(vid, k) for k in vb.principles))
        one = next(r for r in recs if r["principle_id"] == f"{vid}:p001")
        front = em.principle_front(vb.cfg, vb.principles["1"], vb.held, vb.table_joins.ruling_index.get("1"))
        self.assertEqual((one["citation_ar"], one["citation_en"], one["title_ar"]),
                         (front["citation_ar"], front["citation_en"], front["principle_title_ar"]))
        self.assertEqual((one["kind"], one["path"], one["number"]), ("principle", f"{vid}/Principles/p001.md", 1))
        self.assertEqual(one["ruling_references"][0]["ref_ar"], "(ب/3011/1442)")
        self.assertEqual(one["ruling_index"][0]["cells"], vb.table_joins.ruling_index["1"][0]["cells"])
        self.assertIn({"page": "15", "basis": "exact"}, [pg for i in one["instruments"] for pg in i["pages"]])
        self.assertEqual(next(r for r in recs if r["principle_id"] == f"{vid}:d001")["kind"], "decision")
        two = next(r for r in recs if r["principle_id"] == f"{vid}:p002")
        self.assertEqual(two["listings"][0]["paragraphs"], ["سطر أول.", "سطر ثانٍ."])
        self.assertEqual(two["listings"][0]["topic_id"], f"{vid}:L-a-01")
        self.assertTrue(two["listings"][0]["topic_title_ar"])
        self.assertEqual([l["facet"] for l in next(r for r in recs if r["principle_id"] == f"{vid}:p003")["listings"]], [1, 2])
        # every key is present in every record (an absent value is null or an empty list)
        keys = list(self.vx.SCHEMA["properties"])
        self.assertTrue(all(list(r) == keys for r in recs))

    def test_every_line_is_valid_against_the_schema_and_the_checks_pass(self):
        from jsonschema import Draft202012Validator
        out = self._stage([_sqlite_volume(), _sqlite_volume(CFG_ONE_YEAR)])
        schema = json.loads((out / self.vx.SCHEMA_NAME).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        for line in (out / self.vx.JSONL_NAME).read_text(encoding="utf-8").splitlines():
            Draft202012Validator(schema).validate(json.loads(line))
        rep = self._check(out)
        self.assertTrue(rep.ok, rep.failures())
        manifest = json.loads((out / self.vx.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(sorted(f["path"] for f in manifest["files"]), sorted([n for n in self.vx.EXPORT_NAMES if n != self.vx.MANIFEST_NAME] + [self.vs.SQLITE_NAME]))
        self.assertEqual(len(manifest["volumes"]), 2)
        self.assertTrue(all(v["markdown_sha256"] for v in manifest["volumes"]))

    def test_equal_records_give_equal_bytes_whatever_their_order(self):
        a = self._stage([_sqlite_volume(), _sqlite_volume(CFG_ONE_YEAR)], "a")
        b = self._stage([_sqlite_volume(CFG_ONE_YEAR), _sqlite_volume()], "b")
        for name in self.vx.EXPORT_NAMES:
            self.assertEqual((a / name).read_bytes(), (b / name).read_bytes(), name)

    def test_a_changed_missing_or_stale_export_fails(self):
        out = self._stage([_sqlite_volume()])
        jsonl = out / self.vx.JSONL_NAME
        good = jsonl.read_bytes()
        jsonl.write_bytes(good.replace("سطر أول.".encode(), "سطر آخر.".encode(), 1))
        self.assertIn("JSON exports equal a fresh derivation from principles.sqlite", [f.split(":")[0] for f in self._check(out).failures()])
        jsonl.write_bytes(good)
        manifest = out / self.vx.MANIFEST_NAME
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        doc["files"][0]["sha256"] = "0" * 64
        manifest.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.assertFalse(self._check(out).ok)
        manifest.unlink()
        self.assertEqual([f.split(":")[0] for f in self._check(out).failures()], ["JSON exports present"])
        # exports of another copy: a stale set beside a rebuilt principles.sqlite fails
        other = self._stage([_sqlite_volume(CFG_ONE_YEAR)], "other")
        for name in self.vx.EXPORT_NAMES:
            (out / name).write_bytes((other / name).read_bytes())
        self.assertFalse(self._check(out).ok)

    def test_a_record_the_schema_rejects_is_reported(self):
        out = self._stage([_sqlite_volume()])
        schema = out / self.vx.SCHEMA_NAME
        doc = json.loads(schema.read_text(encoding="utf-8"))
        doc["properties"]["number"] = {"type": "string"}
        schema.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        fails = self._check(out).failures()
        self.assertTrue(any(f.startswith("principles.jsonl lines are valid records") and "is not of type" in f for f in fails), fails)

    def test_the_schema_accepts_split_ids_and_page_labels_that_are_not_numbers(self):
        from jsonschema import Draft202012Validator
        out = self._stage([_sqlite_volume()])
        rec = json.loads((out / self.vx.JSONL_NAME).read_text(encoding="utf-8").splitlines()[0])
        rec["principle_id"] += "-dup2"
        rec["page_ids"] = ["G30-31", "G0012"]
        Draft202012Validator(self.vx.SCHEMA).validate(rec)
        rec["principle_id"] = "no-colon"
        self.assertFalse(Draft202012Validator(self.vx.SCHEMA).is_valid(rec))

    def test_a_damaged_manifest_is_reported_not_raised(self):
        out = self._stage([_sqlite_volume()])
        for damaged in ("[]\n", '"x"\n', '{"files": 1}\n', "{"):
            (out / self.vx.MANIFEST_NAME).write_text(damaged, encoding="utf-8")
            rep = self._check(out)  # no exception
            self.assertIn("principles.jsonl lines are valid records of principles.schema.json and manifest.json matches the files",
                          [f.split(":")[0] for f in rep.failures()], damaged)

    def test_a_refused_export_puts_the_replaced_files_back(self):
        project = pipeline.Project(self.tmp / "project")
        project.vault.mkdir(parents=True)
        staging = self.tmp / "staging"
        staging.mkdir()
        for name in pipeline.ROOT_DATA_FILES:
            (project.vault / name).write_bytes(b"old " + name.encode())
            (staging / name).write_bytes(b"new " + name.encode())
        real = pipeline.publish_sqlite

        def refuse_schema(staged, published):
            if published.name == self.vx.SCHEMA_NAME:
                raise PermissionError(13, "Access is denied")
            real(staged, published)

        with mock.patch.object(pipeline, "publish_sqlite", side_effect=refuse_schema), self.assertRaises(SystemExit) as ctx:
            pipeline.publish_root_data(project, staging)
        self.assertIn("nothing replaced", str(ctx.exception))
        for name in pipeline.ROOT_DATA_FILES:
            self.assertEqual((project.vault / name).read_bytes(), b"old " + name.encode(), name)

    def test_the_exports_are_known_vault_files_named_by_the_guide(self):
        for name in ("principles.jsonl", "principles.schema.json", "manifest.json"):
            self.assertTrue(vv.is_known_vault_file(name))
            self.assertFalse(vv.is_known_vault_file(f"Admin-principles-1442/{name}"))
        self.assertFalse(vv.is_known_vault_file("other.json"))
        self.assertEqual(pipeline.ROOT_DATA_FILES, ("principles.sqlite", "principles.jsonl", "principles.schema.json",
                                                    "principles-sections.jsonl", "principles-sections.schema.json", "topics.jsonl",
                                                    "instruments.jsonl", "rulings.jsonl", "llms-full.txt", "manifest.json"))
        guides = em.guide_files(pipeline.load_guide_templates(pipeline.Project(ROOT)), _guide_volumes())
        for name in ("`principles.jsonl`", "`principles.schema.json`", "`manifest.json`"):
            self.assertIn(name, guides["AGENTS.md"])
        self.assertIn("## JSON lines files", guides["DATA.md"])



class AiReadyExportsTest(unittest.TestCase):
    """Revision 07/12/2026 (5), (10), (11), (17)-(19): section kinds, search forms, word families, the field
    dictionary, the section export and the upload text."""

    def setUp(self):
        import vault_exports as vx
        import vault_fields as vf
        import vault_sqlite as vs
        self.vs, self.vx, self.vf = vs, vx, vf
        self.tmp = Path(tempfile.mkdtemp(prefix="principles-ai-ready-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_section_of_pointers_only_is_see_also(self):
        self.assertEqual(self.vs.listing_kind(["- راجع (حرف ج/ جامعات)"]), "see_also")
        self.assertEqual(self.vs.listing_kind(["راجع (حرف د)", "• راجع (حرف ق)"]), "see_also")
        self.assertEqual(self.vs.listing_kind(["نص المبدأ.", "راجع (حرف د)"]), "statement")
        self.assertEqual(self.vs.listing_kind([]), "statement")

    def test_search_forms_fold_hamza_and_strip_one_proclitic(self):
        self.assertEqual(self.vs.word_forms("بالتعويض")[0], "بالتعويض")
        self.assertIn("تعويض", self.vs.word_forms("بالتعويض"))
        self.assertIn("التعويض", self.vs.word_forms("للتعويض"))  # «لل» + rest is «ال» + rest
        self.assertIn("الغاء", self.vs.word_forms("إلغاء"))  # alef forms folded
        self.assertEqual(self.vs.word_forms("في"), ["في"])  # a remainder keeps two letters
        self.assertIn("تعويض", self.vs.search_forms("والتَّعويضُ").split())

    def test_word_families_join_forms_that_are_words_of_the_index(self):
        fam = em.word_families(["تعويض", "التعويض", "بالتعويض", "الإلغاء", "الالغاء", "قرار"])
        self.assertEqual(fam["تعويض"], ["التعويض", "بالتعويض"])
        self.assertEqual(fam["الإلغاء"], ["الالغاء"])  # hamza variants are one family
        self.assertEqual(fam["قرار"], [])

    def test_the_text_index_lists_words_of_the_principle_text(self):
        front = '---\nprinciple_id: "V:p001"\n---\n\n<div dir="rtl">\n\n# عنوان المبدأ\n\nلا يجوز \\- التعويض إلا بنص.\n\n</div>\n'
        entries = em.principle_text_entries({"Principles/p001.md": front, "index.md": front})
        self.assertEqual(entries, [("عنوان المبدأ\nلا يجوز - التعويض إلا بنص.", "p001")])
        files = em.word_index_files([("Admin-principles-1442", entries)], kind=em.TEXT_INDEX)
        self.assertIn("text-words.md", files)
        self.assertIn("- Admin-principles-1442: p001", files["text-words/a.md"])
        rep = vv.Report()
        vv.check_word_files(files, [("Admin-principles-1442", entries)], rep, [], kind=em.TEXT_INDEX)
        self.assertEqual([f for f in rep.failures() if "names an existing file" not in f], [])

    def test_the_text_index_lists_the_family_of_each_word(self):
        # AGENTS.md: look a text word up "exactly as in words/ ... with its proclitic forms"
        entries = [("طلب التعويض", "p001"), ("الحكم بالتعويض", "p002")]
        files = em.word_index_files([("Admin-principles-1442", entries)], kind=em.TEXT_INDEX)
        self.assertIn("صيغ أخرى للكلمة", files["text-words/a.md"])
        rep = vv.Report()
        vv.check_word_files(files, [("Admin-principles-1442", entries)], rep, [], kind=em.TEXT_INDEX)
        self.assertEqual([f for f in rep.failures() if "names an existing file" not in f], [])

    def test_every_column_and_json_key_has_a_meaning(self):
        for table, cols in self.vs.COLUMNS.items():
            for c in cols:
                self.assertTrue(self.vf.meaning(table, c), (table, c))

        def keys(schema):
            for k, spec in (schema.get("properties") or {}).items():
                yield k, spec
                yield from keys(spec.get("items") or {}) if isinstance(spec.get("items"), dict) else ()
                yield from keys(spec)

        for schema in (self.vx.SCHEMA, self.vx.SECTIONS_SCHEMA):
            for k, spec in keys(schema):
                self.assertTrue(spec.get("description"), k)

    def test_the_section_export_and_the_upload_text(self):
        vb = _sqlite_volume()
        rows = self.vs.database_rows([vb], files={vb.vid: _join_files(vb)})
        recs = self.vx.records(self.vx.record_rows(rows))
        sections = self.vx.section_records(recs)
        self.assertEqual(len(sections), sum(len(r["listings"]) for r in recs))
        s = sections[0]
        self.assertTrue(s["citation_ar"].endswith(" — " + s["principle_id"]))
        self.assertTrue(s["section_citation_ar"].endswith(" — " + s["principle_id"]))
        self.assertEqual(s["text"].split("\n")[0], s["title_ar"])
        self.assertEqual(s["text_sha256"], hashlib.sha256(s["text"].encode("utf-8")).hexdigest())
        full = self.vx.full_text(recs)
        for r in recs:
            self.assertIn(f"=== {r['principle_id']} | {r['path']}", full)
            self.assertIn(f"cite: {r['citation_ar']}", full)
        out = self.tmp / "out"
        out.mkdir()
        self.vs.write_database(out / self.vs.SQLITE_NAME, rows)
        self.vx.write_exports(out, rows, out / self.vs.SQLITE_NAME)
        rep = vv.Report()
        vv.check_exports(out, out / self.vs.SQLITE_NAME, rep)
        self.assertTrue(rep.ok, rep.failures())
        manifest = json.loads((out / self.vx.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["spec_revision"], self.vx.SPEC_REVISION)
        self.assertIsInstance(manifest["volumes"][0]["source_files"], list)  # the fixture volume configures no source file

    def test_the_sql_copy_describes_itself_and_its_search_tables_check(self):
        vb = _sqlite_volume()
        path = self.tmp / "c.sqlite"
        self.vs.write_database(path, self.vs.database_rows([vb], files={vb.vid: _join_files(vb)}))
        con = _sqlite_ro(path)
        try:
            self.assertEqual(con.execute("PRAGMA application_id").fetchone()[0], self.vs.APPLICATION_ID)
            self.assertEqual([r[0] for r in con.execute("SELECT topic FROM guide ORDER BY seq")], [k for k, _v in self.vs.GUIDE])
            self.assertTrue(con.execute("SELECT COUNT(*) FROM listing_context").fetchone()[0])
            ok, detail = vv._search_index_problems(con)
            self.assertTrue(ok, detail)
            hits = con.execute("SELECT COUNT(*) FROM listings_fts_forms WHERE listings_fts_forms MATCH '\"دعوى\"*'").fetchone()[0]
            self.assertGreaterEqual(hits, 1)  # «الدَّعْوَى» found by its bare form
        finally:
            con.close()


class IndexCrossCheckTest(unittest.TestCase):
    """Revision 07/12/2026 (5): the ruling identities the generic index cross-checks compare."""

    def test_numbers_and_year_of_printed_forms(self) -> None:
        cases = {
            "211 لعام 1440هـ": ({211}, 1440),
            "2771، 2893 لعام 1442هـ": ({2771, 2893}, 1442),
            "(3147) ورقم (2554) لعام 1441هـ": ({3147, 2554}, 1441),
            "4102 ورقم الاعتراض 4422 لعام 1441هـ": ({4102, 4422}, 1441),
            "(أ/2771-2893/1442)": ({2771, 2893}, 1442),
            "(ب/ط101/158/1439)": ({101, 158}, 1439),
        }
        for text, (numbers, year) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(em._numbers_and_year(text), (frozenset(numbers), year))
        self.assertIsNone(em._numbers_and_year("_ _ _ _ _"))

    def test_same_ruling_needs_the_year_and_a_shared_number(self) -> None:
        row = em._numbers_and_year("211 لعام 1440هـ")
        self.assertTrue(em._same_ruling(row, em._numbers_and_year("(أ/211/1440)")))
        self.assertFalse(em._same_ruling(row, em._numbers_and_year("(أ/211/1439)")))  # the 1439-1441 p106 case
        self.assertFalse(em._same_ruling(row, None))

    def test_printed_references_of_a_reference_line(self) -> None:
        line = "(أ/3849/1442) (ب/ط101/158/1439) راجع"
        self.assertEqual(em.RE_PRINTED_REF.findall(line), ["(أ/3849/1442)", "(ب/ط101/158/1439)"])


if __name__ == "__main__":
    unittest.main()
