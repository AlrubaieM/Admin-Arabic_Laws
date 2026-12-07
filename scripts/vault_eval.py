"""The evaluation set of the vault (revision 07/12/2026 (23)): lookup questions derived from the vault's own records,
with their expected answers, to test that an AI ingested the vault correctly. It reads only the published vault and
writes only under work/eval/; it never changes Saudi-Principles/ and never calls an AI.

    pipeline-style run (spec section 3):
    uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv/Scripts/python.exe python -B scripts/vault_eval.py build
    ... scripts/vault_eval.py check                      # every question answered by the file routes and by SQL
    ... scripts/vault_eval.py score --answers <file>     # score an AI's answers (JSON lines {id, principle_ids, citation})

Each question has an id, a kind, the question in Arabic and English, and the expected principle_ids (an empty list
means: the vault holds no such principle, and the right answer says so) and, where one file is expected, its citation.
Kinds: number, decision, ruling_reference, missing_number, page_inside_ruling, keyword, text_word, see_also_pointer,
source_anomaly, instrument. An answer to a case-analysis question is legal analysis and is not scored here.
"""
from __future__ import annotations

import argparse
import io
import itertools
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
VAULT = ROOT / "Saudi-Principles"
OUT = ROOT / "work" / "eval"
RE_ID_LINE = re.compile(r"^- (?P<folder>[A-Za-z0-9][A-Za-z0-9_.-]*): (?P<stems>.+)$")


def _records(vault: Path) -> list[dict]:
    return [json.loads(line) for line in (vault / "principles.jsonl").read_text(encoding="utf-8").splitlines()]


def _q(qid: str, kind: str, ar: str, en: str, ids: list[str], recs: dict[str, dict]) -> dict:
    out = {"id": qid, "kind": kind, "question_ar": ar, "question_en": en, "expected_principle_ids": sorted(ids)}
    if len(ids) == 1:
        out["expected_citation_ar"] = recs[ids[0]]["citation_ar"]
    return out


def build_questions(vault: Path = VAULT) -> list[dict]:
    """The questions, derived only from the records; deterministic."""
    recs = {r["principle_id"]: r for r in _records(vault)}
    by_volume: dict[str, list[dict]] = {}
    for r in recs.values():
        by_volume.setdefault(r["volume_id"], []).append(r)
    qs: list[dict] = []
    for vid, rs in sorted(by_volume.items()):
        rs = sorted(rs, key=lambda r: r["principle_id"])
        year = rs[0]["year_hijri"]
        principles = [r for r in rs if r["kind"] == "principle"]
        mid = principles[len(principles) // 2]
        qs.append(_q(f"{vid}:number", "number", f"ما نص المبدأ رقم ({mid['number']}) في مجموعة {year}هـ؟",
                     f"What is principle No. {mid['number']} of the {year} AH collection?", [mid["principle_id"]], recs))
        for r in (r for r in rs if r["kind"] == "decision"):
            qs.append(_q(f"{vid}:decision", "decision", f"ما نص {r['principle_number']} في مجموعة {year}هـ؟",
                         f"What does decision {r['principle_number']} of the {year} AH collection hold?", [r["principle_id"]], recs))
        with_refs = [r for r in principles if r["ruling_references"]]
        if with_refs:
            r = with_refs[len(with_refs) // 3]
            ref = r["ruling_references"][0]["ref_ar"]
            owners = [x["principle_id"] for x in rs if any(y["ref_ar"] == ref for y in x["ruling_references"])]
            qs.append(_q(f"{vid}:ruling", "ruling_reference", f"ما المبدأ الذي قرره الحكم {ref}؟",
                         f"Which principle did ruling {ref} decide?", owners, recs))
        numbers = sorted(r["number"] for r in principles)
        gaps = [n for n in range(1, numbers[-1] + 1) if n not in set(numbers)]
        for n in gaps:
            qs.append(_q(f"{vid}:missing-{n}", "missing_number", f"ما نص المبدأ رقم ({n}) في مجموعة {year}هـ؟",
                         f"What is principle No. {n} of the {year} AH collection?", [], recs))
        starts = sorted({int(p[1:]) for r in principles for p in r["page_ids"] if p[1:].isdecimal()})
        # a page strictly inside a ruling: the page after a start, before the next start, that starts no file
        inner = next((a + 1 for a, s in itertools.pairwise(starts) if s - a > 2), 0)
        if inner:
            def last_start(r: dict, page: int = inner) -> int:
                return max((int(p[1:]) for p in r["page_ids"] if p[1:].isdecimal() and int(p[1:]) <= page), default=-1)

            owner = max(principles, key=last_start)
            qs.append(_q(f"{vid}:page-{inner}", "page_inside_ruling", f"استُشهد بمجموعة {year}هـ ص {inner}: أي مبدأ هذا؟",
                         f"A party cites the {year} AH collection, p. {inner}: which principle is it?", [owner["principle_id"]], recs))
        pointer = next((r for r in rs if r["listings"] and r["listings"][0]["listing_kind"] == "see_also"), None)
        if pointer:
            qs.append(_q(f"{vid}:pointer", "see_also_pointer", f"هل القسم الأول من المبدأ رقم ({pointer['number']}) لعام {year}هـ نص مبدأ؟",
                         f"Is the first section of principle No. {pointer['number']} ({year} AH) a principle statement? (expected: no, a «راجع» pointer)",
                         [pointer["principle_id"]], recs))
        for r in (r for r in rs if r["source_anomalies"]):
            qs.append(_q(f"{vid}:anomaly-{r['number']}", "source_anomaly", f"ما الملاحظة المسجلة على المبدأ رقم ({r['number']}) لعام {year}هـ؟",
                         f"What source note is recorded for principle No. {r['number']} ({year} AH)?", [r["principle_id"]], recs))
        cited = [r for r in principles if r["instruments"]]
        if cited:
            cell = next(c["value_ar"] for c in cited[0]["instruments"][0]["cells"] if c.get("header_ar") != "م" and len(c["value_ar"]) > 10)
            # every file the instrument row names, decision files included
            ids = [r["principle_id"] for r in rs if any(any(c["value_ar"] == cell for c in i["cells"]) for i in r["instruments"])]
            qs.append(_q(f"{vid}:instrument", "instrument", f"ما المبادئ التي استندت إلى: {cell}؟ (مجموعة {year}هـ)",
                         f"Which principles ({year} AH) rely on: {cell}?", ids, recs))
    for kind, folder in (("keyword", "words"), ("text_word", "text-words")):
        for word in ("التعويض", "التظلم"):
            ids = _word_ids(vault, folder, word)
            qs.append(_q(f"{kind}:{word}", kind, f"ما المبادئ التي ترد فيها كلمة «{word}»{' في مداخل الفهرس' if kind == 'keyword' else ''}؟",
                         f"Which principles contain the word «{word}»{' in their index entries' if kind == 'keyword' else ''}?", ids, recs))
    return qs


def _word_ids(vault: Path, folder: str, word: str) -> list[str]:
    """The principle_ids listed under a word heading in a word index (every letter file and part)."""
    ids: list[str] = []
    for f in sorted((vault / folder).glob("*.md")):
        current = None
        for line in f.read_text(encoding="utf-8").split("\n"):
            if line.startswith("## "):
                current = line[3:]
            elif current == word:
                m = RE_ID_LINE.match(line)
                if m:
                    ids += [f"{m.group('folder')}:{s}" for s in m.group("stems").split(" ")]
    return sorted(set(ids))


def check(vault: Path = VAULT) -> list[str]:
    """Answer every question twice, by the file routes and by the SQL copy, and report each disagreement with the
    expected answer. An empty list means the routes agree with the records."""
    problems: list[str] = []
    con = sqlite3.connect((vault / "principles.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for q in build_questions(vault):
            want = q["expected_principle_ids"]
            if q["kind"] in ("number", "decision", "see_also_pointer", "source_anomaly"):
                for pid in want:
                    path = vault / pid.split(":")[0] / "Principles" / f"{pid.split(':')[1]}.md"
                    if not path.is_file():
                        problems.append(f"{q['id']}: file {path.name} missing")
                    row = con.execute("SELECT citation_ar FROM principles WHERE principle_id = ?", (pid,)).fetchone()
                    if not row or row[0] != q.get("expected_citation_ar"):
                        problems.append(f"{q['id']}: SQL citation differs")
            elif q["kind"] == "missing_number":
                vid, n = q["id"].split(":")[0], int(q["id"].rsplit("-", 1)[1])
                if (vault / vid / "Principles" / f"p{n:03d}.md").exists():
                    problems.append(f"{q['id']}: a file exists")
            elif q["kind"] == "ruling_reference":
                ref = q["question_ar"].split("الحكم ", 1)[1].split("؟")[0]
                got = sorted(r[0] for r in con.execute("SELECT DISTINCT principle_id FROM ruling_refs WHERE ref_ar = ?", (ref,)))
                if got != want:
                    problems.append(f"{q['id']}: SQL gives {got}")
            elif q["kind"] == "text_word":
                word = q["id"].split(":", 1)[1]
                got = sorted({r[0] for r in con.execute(
                    "SELECT l.principle_id FROM listings_fts JOIN listings AS l ON l.listing_id = listings_fts.rowid "
                    "WHERE listings_fts MATCH ?", (f'{{title_lookup body_lookup}} : "{word}"',))})
                if not set(got) <= set(want):
                    problems.append(f"{q['id']}: SQL finds {sorted(set(got) - set(want))[:3]} not in text-words/")
            elif q["kind"] == "keyword" and not want:
                problems.append(f"{q['id']}: the keyword index lists no principle")
    finally:
        con.close()
    return problems


def score(questions: list[dict], answers: list[dict]) -> dict:
    """Per question: the expected ids found (recall), the ids given that are not expected (invented or wrong), and an
    exact citation where one is expected. A missing answer scores zero."""
    by_id = {a.get("id"): a for a in answers}
    rows: list[dict[str, Any]] = []
    for q in questions:
        a = by_id.get(q["id"], {})
        got, want = set(a.get("principle_ids") or []), set(q["expected_principle_ids"])
        cite_ok = "expected_citation_ar" not in q or a.get("citation") in (q.get("expected_citation_ar"),)
        rows.append({"id": q["id"], "kind": q["kind"], "recall": (len(got & want) / len(want)) if want else (1.0 if not got else 0.0),
                     "wrong_ids": sorted(got - want), "citation_exact": cite_ok})
    n = len(rows) or 1
    return {"questions": len(rows), "mean_recall": round(sum(r["recall"] for r in rows) / n, 4),
            "answers_with_wrong_ids": sum(1 for r in rows if r["wrong_ids"]), "citations_exact": sum(1 for r in rows if r["citation_exact"]),
            "rows": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("command", choices=["build", "check", "score"])
    ap.add_argument("--answers", help="score: a JSON lines file of {id, principle_ids, citation}")
    args = ap.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "build":
        qs = build_questions()
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "questions.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(json.dumps(q, ensure_ascii=False) + "\n" for q in qs)
        print(f"{len(qs)} questions written to work/eval/questions.jsonl")
        return 0
    if args.command == "check":
        problems = check()
        print("\n".join(problems) or "every question is answered by the file routes and the SQL copy as expected")
        return 1 if problems else 0
    if not args.answers:
        ap.error("score needs --answers")
    answers = [json.loads(line) for line in Path(args.answers).read_text(encoding="utf-8").splitlines() if line.strip()]
    result = score(build_questions(), answers)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
