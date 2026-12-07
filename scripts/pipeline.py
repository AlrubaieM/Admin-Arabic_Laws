"""Principles vault pipeline: calibrate, build, verify, crosscheck, ocr-confirm.

Usage (through uv, see the master prompt, section 3):
  pipeline.py build [--volume VOLUME_ID | --all] [--project ROOT]
  pipeline.py verify [--volume VOLUME_ID | --all]
  pipeline.py crosscheck [--volume VOLUME_ID | --all]
  pipeline.py calibrate --volume VOLUME_ID
  pipeline.py ocr-confirm [--volume VOLUME_ID | --all]

The project root holds config/volumes/<volume_id>.yaml, Input/<volume_id>/,
work/, and Saudi-Principles/ (master prompt, section 7).  Saudi-Principles/
is a pure function of the sources and the configuration: nothing about the
machine that ran the build is written into it.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pdf_source as ps
import vault_emit as em
import vault_exports as vx
import vault_index as vi
import vault_model as vm
import vault_sqlite as vs

VAULT_DIR = "Saudi-Principles"


# ----------------------------------------------------------------------------
# Project and configuration
# ----------------------------------------------------------------------------


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.config_dir = root / "config" / "volumes"
        self.guide_dir = root / "config" / "vault_guide"  # the reader-rule templates (revision 28/11/2026 (1))
        self.input_dir = root / "Input"
        self.work = root / "work"
        self.vault = root / VAULT_DIR

    def source_path(self, volume_id: str, entry: dict) -> Path:
        """A configured source file: `path` relative to Input/ (any folder layout, e.g. one Arabic folder per
        collection), else Input/<volume_id>/<stored or original name>."""
        if entry.get("path"):
            return self.input_dir / entry["path"]
        return self.input_dir / volume_id / (entry.get("stored_name") or entry["original_name"])

    def volume_ids(self) -> list[str]:
        return sorted(p.stem for p in self.config_dir.glob("*.yaml"))

    def load_config(self, volume_id: str) -> dict:
        path = self.config_dir / f"{volume_id}.yaml"
        cfg = em.load_yaml(path.read_text(encoding="utf-8"))
        if cfg.get("volume_id") != volume_id or not vm.RE_VOLUME_ID.match(volume_id):
            raise SystemExit(f"configuration {path} does not define volume_id {volume_id!r} in the required form")
        if cfg.get("folder_name") not in (None, "", volume_id):
            # the volume is published under Saudi-Principles/<volume_id>/ and every principle_id starts with it: one name
            raise SystemExit(f"configuration {path}: folder_name {cfg['folder_name']!r} differs from volume_id {volume_id!r}; "
                             "the volume folder is named by its volume_id")
        return cfg


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not text.endswith("\n"):
        text += "\n"
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_yaml(path: Path, data) -> None:
    write_text(path, em.dump_yaml(data))


def read_yaml(path: Path):
    return em.load_yaml(path.read_text(encoding="utf-8"))


def current_run(project: Project, vid: str) -> int:
    path = project.work / "ledger" / f"{vid}.yaml"
    return int(read_yaml(path).get("run_counter", 0)) if path.exists() else 0


WORDING_DIR = ("config", "wording")  # the committed wording locks, one per volume (revision 07/12/2026 (1))
RE_PRINCIPLE_REL = re.compile(r"Principles/([pd]\d{3,}(?:-dup\d+)?)\.md")


def wording_lock_path(project: Project, vid: str) -> Path:
    return project.root.joinpath(*WORDING_DIR, f"{vid}.yaml")


def quoted_text_digests(vid: str, files: dict[str, str]) -> dict[str, str]:
    """principle_id -> sha256 of the file's quoted text: every non-empty body line (headings, wording paragraphs and
    reference lines) with the Markdown escapes removed, without the frontmatter and the RTL wrapper. A change to any
    printed text an AI may quote changes the digest; a change to generated frontmatter does not."""
    import vault_verify as vv  # late import: vault_verify imports this module

    out: dict[str, str] = {}
    for rel, text in files.items():
        m = RE_PRINCIPLE_REL.fullmatch(rel)
        if not m:
            continue
        body = vv.split_front(text)[1]
        lines = [em.md_unescape(l) for l in body.split("\n") if l.strip() and not l.startswith(("<div", "</div"))]
        out[f"{vid}:{m.group(1)}"] = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return dict(sorted(out.items()))


def digests_sha256(digests: dict[str, str]) -> str:
    """One digest of a volume's quoted-text digests (recorded with the OCR confirmation)."""
    return hashlib.sha256(json.dumps(digests, sort_keys=True).encode("utf-8")).hexdigest()


def wording_lock_problems(project: Project, vid: str, digests: dict[str, str]) -> list[str] | None:
    """Differences between a fresh derivation and the committed wording lock; None when the volume has no lock."""
    path = wording_lock_path(project, vid)
    if not path.exists():
        return None
    locked: dict[str, str] = read_yaml(path).get("principles") or {}

    def listed(label: str, ids: list[str]) -> list[str]:
        return [f"{label} {len(ids)}: {', '.join(ids[:8])}{' …' if len(ids) > 8 else ''}"] if ids else []

    return (listed("quoted text changed", [k for k in digests if k in locked and locked[k] != digests[k]])
            + listed("added", [k for k in digests if k not in locked])
            + listed("removed", [k for k in locked if k not in digests]))


def write_wording_lock(project: Project, vid: str, digests: dict[str, str]) -> None:
    write_yaml(wording_lock_path(project, vid), {
        "volume_id": vid,
        "note": ("sha256 of each published principle's quoted text (body lines without the frontmatter). build refuses to "
                 "publish a different text until it is reviewed and accepted with build --accept-wording (revision 07/12/2026 (1))."),
        "principles": digests})


def item_id(vid: str, location: str, issue_type: str) -> str:
    return hashlib.sha256(f"{vid}|{location}|{issue_type}".encode()).hexdigest()[:12]


def ddmmyyyy(d) -> str:
    return f"{d.day:02d}/{d.month:02d}/{d.year:04d}"


# ----------------------------------------------------------------------------
# Extraction of one volume
# ----------------------------------------------------------------------------


class VolumeBuild:
    """Everything derived from the sources of one volume, before emission."""

    def __init__(self, project: Project, cfg: dict):
        self.project = project
        self.cfg = cfg
        self.vid = cfg["volume_id"]
        self.settings = ps.ReaderSettings.from_config(cfg.get("reader"))
        self.repairs = ps.build_repairs(cfg.get("fonts") or [])
        self.parse: vi.IndexParse | None = None  # the index file ranked first
        self.parses: list[tuple[dict, vi.IndexParse]] = []
        self.principles: dict[str, vm.Principle] = {}
        self.held: set[str] = set()  # principle keys held from publication
        self.review: list[dict] = []
        self.anomalies: list[dict] = []
        self.extraction_summary: dict = {}
        self.extraction_details: dict = {}
        self.cataloging_lines: list[str] = []
        self.file_entries: list[dict] = []
        self.year_span_value: dict | None = None
        self.notes: list[str] = []  # findings printed as found (project rule 3): build-report notes, not review items
        self.table_joins = em.TableJoins()  # revision 28/11/2026 (4) and (5): rulings / instruments index joins
        self.index_hits: list[dict] = []  # revision 07/12/2026 (5)

    def source_path(self, entry: dict) -> Path:
        return self.project.source_path(self.vid, entry)

    def reference_candidates(self) -> list[ps.ReferenceCandidate]:
        """Every verified source PDF of every configured volume (present in Input/ with its configured SHA-256),
        with the glyph repairs its configuration establishes. A font of the file being read takes text from a
        candidate only for glyphs with byte-identical outlines (ps.discover_references); reader.reference_fonts:
        false switches this off for a volume."""
        if not (self.cfg.get("reader") or {}).get("reference_fonts", True):
            return []
        if getattr(self, "_candidates", None) is None:
            self._candidates = []
            for vid in self.project.volume_ids():
                try:
                    cfg = self.project.load_config(vid)
                except SystemExit:
                    continue
                repairs = ps.build_repairs(cfg.get("fonts") or [])
                for entry in cfg.get("source_files") or []:
                    path = self.project.source_path(vid, entry)
                    if path.exists() and sha256_file(path) == entry.get("sha256"):
                        self._candidates.append(ps.ReferenceCandidate(f"{vid}/{path.name}", str(path), repairs))
        return self._candidates

    def font_maps(self, doc: pymupdf.Document, path: Path) -> tuple[ps.FontMaps, dict]:
        """Font maps and glyph repairs for one source document: its own CMaps first, then text and repairs inherited
        from identical fonts of other verified sources, then this volume's configured repairs (which always win)."""
        others = [c for c in self.reference_candidates() if Path(c.path).resolve() != path.resolve()]
        refs, inherited, summary = ps.discover_references(doc, others)
        self.extraction_details.setdefault("reference_fonts", {})[path.name] = summary
        return ps.load_font_maps(doc, refs), {**inherited, **self.repairs}

    def add_review(self, issue_type: str, location: str, observed: str, note: str, affected_ids: list[str] | None = None,
                   options: list[str] | None = None, crop: str | None = None) -> dict:
        iid = item_id(self.vid, location, issue_type)
        for existing in self.review:
            if existing["item_id"] == iid:
                return existing
        item = {"item_id": iid, "issue_type": issue_type, "location": location, "affected_ids": affected_ids or [], "observed": observed,
                "note": note, "options": options or [], "status": "open"}
        if crop:
            item["crop"] = crop
        self.review.append(item)
        return item

    # ------------------------------------------------------------------
    def extract(self) -> None:
        entries = sorted([e for e in self.cfg.get("source_files", []) if e.get("kind") == "index"], key=lambda e: int(e.get("rank", 1)))
        principle_files = [e for e in self.cfg.get("source_files", []) if e.get("kind") == "principle"]
        if principle_files:
            self.add_review("other", "config:source_files", ", ".join(e.get("stored_name") or e["original_name"] for e in principle_files),
                            "principle files are configured but no body_sections calibration exists; principle bodies are not published in this revision",
                            options=["calibrate the first principle file (Appendix B) and record body_sections"])
        if not entries:
            raise SystemExit(f"{self.vid}: no index file configured")
        declared = {int(k): v for k, v in (self.cfg.get("page_classes") or {}).items()}
        for entry in entries:
            path = self.source_path(entry)
            if not path.exists():
                raise SystemExit(f"{self.vid}: source file missing: {path}")
            digest = sha256_file(path)
            if digest != entry.get("sha256"):
                raise SystemExit(f"{self.vid}: SHA-256 of {path.name} is {digest}, configuration says {entry.get('sha256')}")
            doc = pymupdf.open(str(path))
            fm, repairs = self.font_maps(doc, path)
            parse = vi.parse_index_file(doc, path.name, fm, repairs, self.settings, entry.get("page_label_offset"), declared)
            self.parses.append((entry, parse))
            if not parse.detailed_tables and not parse.summary_tables:
                self.add_review("other", f"file:{path.name}", "", "configured as an index file but no page of the index classes was found",
                                options=["check the file kind in the configuration"])
            self._glyph_items(doc, parse)
            numbers = sorted({int(n) for b in parse.blocks for n in b.numbers if n.isdigit()})  # plain principle numbers
            page_classes: dict[str, list[int]] = {}
            for pno, cls in parse.page_classes.items():
                page_classes.setdefault(cls, []).append(pno)
            self.file_entries.append({"file": path.name, "kind": "index", "pages": len(doc),
                                      "numbers": f"{numbers[0]}–{numbers[-1]} ({len(numbers)})" if numbers else "", "extraction": "text_layer_repaired",
                                      "page_classes": page_classes})
            doc.close()
        self.parse = self.parses[0][1]
        self._build_principles()
        self.cataloging_lines = []
        for l in self.parse.lines:
            if l.cls != "cataloging_text":
                continue
            if l.unresolved or "�" in l.text:
                # held like a principle: never published with an unresolved glyph (the glyph item names the repair)
                self.add_review("glyph", l.loc, l.text, "cataloging line with an unresolved glyph; not published until the glyph is repaired",
                                options=["repair the glyph in the configuration"])
                continue
            self.cataloging_lines.append(l.text)
        self._summaries()
        # revision 28/11/2026 (4) and (5): join the table indexes to the principle files; a row or page that does not
        # join is a build-report note (project rule 3), never a review item
        self.table_joins = em.table_index_joins(self.parse, self.principles, self.held)
        self.notes += self.table_joins.notes
        # generic index cross-checks (revision 07/12/2026 (5)): printed disagreements kept as printed, each a note here
        # and, in verify, a failure until a source anomaly is configured for the principle
        self.index_hits = em.index_cross_checks(self.principles, self.table_joins, self.held)
        self.notes += [f"index cross-check {h['rule']}: {vm.principle_id(self.vid, h['principle'])}: {h['detail']}" for h in self.index_hits]

    def _glyph_items(self, doc, parse: vi.IndexParse) -> None:
        crops_dir = self.project.work / "review" / "crops" / self.vid
        for g in parse.unresolved_glyphs:
            loc = f"{parse.file}:page[{g.page}] x={g.x0:.1f} y={g.oy:.1f}"
            crop = crops_dir / f"{item_id(self.vid, loc, 'glyph')}.png"
            crop.parent.mkdir(parents=True, exist_ok=True)
            ps.render_crop(doc, g.page, (g.x0 - 20, g.y0 - 3, g.x1 + 20, g.y1 + 3), crop, dpi=500)
            self.add_review("glyph", loc, f"font {g.font} gid {g.gid} ({g.status})", "glyph without a resolved text; its line and principle are held",
                            options=["add a glyph repair for this (font, gid) to the configuration"], crop=crop.relative_to(self.project.root).as_posix())

    def _build_principles(self) -> None:
        assert self.parse is not None
        _primary_entry, primary = self.parses[0]
        for i in primary.issues:
            if i.get("notice"):
                self.notes.append(f"{i['location']}: {i['observed']} — {i['note']}")
                continue
            self.add_review(i["issue_type"], i["location"], i["observed"], i["note"], options=i.get("options"))
        self.principles, review = vm.build_principles(primary, self.vid)
        for i in review:
            if i.get("notice"):  # project rule 3: printed as found; a report note, not a review item
                self.notes.append(f"{i['location']}: {i['observed']} — {i['note']}")
                continue
            self.add_review(i["issue_type"], i["location"], i["observed"], i["note"], affected_ids=i.get("affected_ids"), options=i.get("options"))
        # further index files (section 2): identical wording -> one output with both files in sources;
        # different wording -> the first-ranked file's wording is published, the variant is recorded and shown, review item
        for _entry, parse in self.parses[1:]:
            for i in parse.issues:
                if i.get("notice"):
                    self.notes.append(f"{parse.file}:{i['location']}: {i['observed']} — {i['note']}")
                    continue
                self.add_review(i["issue_type"], f"{parse.file}:{i['location']}", i["observed"], i["note"], options=i.get("options"))
            others, review2 = vm.build_principles(parse, self.vid)
            for i in review2:
                if i.get("notice"):
                    self.notes.append(f"{parse.file}:{i['location']}: {i['observed']} — {i['note']}")
                    continue
                self.add_review(i["issue_type"], f"{parse.file}:{i['location']}", i["observed"], i["note"], affected_ids=i.get("affected_ids"))
            for key, q in others.items():
                if key not in self.principles:
                    self.principles[key] = q
                    self.add_review("other", f"{parse.file}:{parse.blocks[q.facets[0].block_index].loc}", str(q.number),
                                    "principle number present only in a lower-ranked index file; published from that file",
                                    affected_ids=[vm.principle_id(self.vid, key)])
                    continue
                p = self.principles[key]
                if _wording_key(p) == _wording_key(q):
                    p.extra_source_files.append(parse.file)
                else:
                    p.alt_wordings.append(vm.AltWording(parse.file, [para for f in q.facets for para in f.wording_paragraphs],
                                                        " ".join(f.reference_line for f in q.facets if f.reference_line),
                                                        [l for f in q.facets for l in f.text_locations]))
                    item = self.add_review("wording", f"{parse.file}:{parse.blocks[q.facets[0].block_index].loc}", _wording_key(q)[:80],
                                           "wording differs between the supplied index files; the first-ranked file's wording is published and the variant is shown",
                                           affected_ids=[vm.principle_id(self.vid, key)], options=["decision keep (first-ranked file)", "decision prefer:<file>"])
                    p.open_issues.append(item)
        self._apply_decisions()
        parses_by_file = {parse.file: parse for _entry, parse in self.parses}
        for i in vm.resolve_relations(self.principles, parses_by_file, self.vid):
            self.add_review(i["issue_type"], i["location"], i["observed"], i["note"], affected_ids=i.get("affected_ids"), options=i.get("options"))
        # held principles: a line with an unresolved glyph, or an entry without wording
        for key, p in self.principles.items():
            for f in p.facets:
                block = parses_by_file[f.file].blocks[f.block_index]  # a principle from a lower-ranked file is checked in that file
                bad = [l for l in block.opener_lines + block.title_lines + block.wording_lines + block.reference_lines if l.unresolved or "�" in l.text]
                if bad:
                    self.held.add(key)
                    self.add_review("wording", bad[0].loc, bad[0].text, "line with an unresolved glyph; principle held",
                                    affected_ids=[vm.principle_id(self.vid, key)], options=["repair the glyph in the configuration", "decision ocr: publish the OCR reading"])
                if not block.wording_paragraphs:
                    self.held.add(key)
                    self.add_review("wording", block.loc, "", "entry block without wording; principle held", affected_ids=[vm.principle_id(self.vid, key)])
        for a in self.cfg.get("source_anomalies") or []:
            rec = dict(a)
            self.anomalies.append(rec)
            key = vm.record_key(rec.get("principle"))  # one normaliser with vault_emit.source_anomaly_lines
            p = self.principles.get(key) if key is not None else None
            if p is not None:
                p.anomalies.append(rec)
            elif rec.get("principle") not in (None, ""):  # visible, never dropped silently (project rule 1)
                self.notes.append(f"source anomaly record {rec.get('principle')!r} names no principle of the volume; published unlinked")
        # project rule 3 (extract and convert only): configured reading questions are report notes; the value is
        # published as the reader converts it (digit groups right to left as printed)
        self.notes += [f"{q['location']}: {q.get('observed', '')} — {q.get('note', '')}" for q in self.cfg.get("reading_questions") or []]
        for p in self.principles.values():
            for issue in p.open_issues:
                issue.setdefault("item_id", item_id(self.vid, issue["location"], issue["issue_type"]))
        self._apply_decisions()
        self._ocr_items()
        for problem in vm.validate_ids(self.vid, self.principles, primary.letters):
            self.add_review("identity", "ids", problem, "generated identifier outside the ID grammar")

    def _apply_decisions(self) -> None:
        decisions = self.cfg.get("decisions") or {}
        created = vm.apply_split_decisions(self.principles, decisions, self.vid, lambda loc, t: item_id(self.vid, loc, t))
        for key in created:
            item = self.add_review("identity", f"split:{key}", key, "published under a -dupN suffix by a decided split", affected_ids=[vm.principle_id(self.vid, key)])
            item["status"] = "decided"
        applied: set[str] = set()
        for item in self.review:
            d = decisions.get(item["item_id"])
            if d:
                item["status"] = "decided"
                item["resolution"] = d.get("resolution")
                item["decided_on"] = d.get("decided_on")
                applied.add(item["item_id"])
        for p in self.principles.values():
            p.open_issues = [i for i in p.open_issues if i.get("item_id") not in applied]
        for iid in decisions:
            if iid not in applied and not any(i["item_id"] == iid for i in self.review):
                self.review.append({"item_id": iid, "issue_type": "other", "location": "config:decisions", "affected_ids": [], "observed": iid,
                                    "note": "decision whose item no longer occurs", "options": [], "status": "stale"})

    def _ocr_items(self) -> None:
        """Unacknowledged OCR disagreements recorded by ocr-confirm join the review queue."""
        path = self.project.work / "review" / f"ocr-{self.vid}.yaml"
        if not path.exists():
            return
        data = read_yaml(path)
        decisions = self.cfg.get("decisions") or {}
        for it in data.get("items") or []:
            if it["item_id"] in decisions or it.get("resolution") == "auto_keep":
                continue
            # add_review derives the same item_id (volume|location|wording) that ocr-confirm recorded
            self.add_review("wording", it["location"], it.get("published", ""), f"OCR disagrees: {it.get('ocr', '')!r}", options=it.get("options"), crop=it.get("crop"))

    def _summaries(self) -> None:
        assert self.parse is not None
        ocr_path = self.project.work / "review" / f"ocr-{self.vid}.yaml"
        summary: dict = {
            "fonts": [{"name": f["name"], "text_layer": f.get("text_layer", "unknown"), "glyph_repairs": len(f.get("glyph_repairs") or {})}
                      for f in self.cfg.get("fonts") or []],
            "text_layer": "defective" if any(f.get("text_layer") == "defective" for f in self.cfg.get("fonts") or []) else "reliable",
            "glyph_repairs_applied": sum(v for k, v in self.parse.glyph_status.items() if k in ("repair", "compose")),
        }
        if ocr_path.exists():
            data = read_yaml(ocr_path)
            summary["ocr_confirmed_lines"] = int(data.get("confirmed", 0))
            summary["ocr_disagreements"] = int(data.get("disagreeing", 0))
        self.extraction_summary = summary
        self.extraction_details = {
            "reference_fonts": self.extraction_details.get("reference_fonts", {}),
            "glyphs_by_status": dict(sorted(self.parse.glyph_status.items())),
            "wrap_joins": sum(len(b.wrap_joins) for b in self.parse.blocks),
            "reference_separations": sum(len(b.reference_separations) for b in self.parse.blocks),
            "geometry_spaces": sum(l.gap_spaces for l in self.parse.lines),
            "tatweel_runs_removed": self.parse.tatweel_removed,
            "duplicate_space_glyphs_dropped": self.parse.glyph_status.get("drop:duplicate_space", 0),
            "covered_space_glyphs_dropped": self.parse.glyph_status.get("drop:covered_space", 0),
            "font_objects": self.parse.font_objects,
            "page_apparatus": {str(k): v for k, v in self.parse.page_apparatus.items()},
            "summary_coverage": self.parse.summary_coverage,
        }
        self.year_span_value = self.year_span()

    # ------------------------------------------------------------------
    def year_span(self) -> dict | None:
        try:
            from hijridate import Hijri
        except ImportError as exc:
            raise SystemExit("hijridate is required for the volume's computed Gregorian year span; install it into the project .venv") from exc
        years = [int(x) for x in re.findall(r"[0-9]{4}", str(self.cfg["year_hijri"]))]
        y, y_last = years[0], years[-1]
        try:
            start = Hijri(y, 1, 1).to_gregorian()
        except Exception as exc:  # outside the converter's range: omit and flag (section 12)  # noqa: BLE001
            self.add_review("date", "config:year_hijri", str(y), f"year outside the range of hijridate ({exc}); year_gregorian_computed omitted")
            return None
        try:
            end, last_day = Hijri(y_last, 12, 30).to_gregorian(), 30
        except Exception:  # noqa: BLE001
            end, last_day = Hijri(y_last, 12, 29).to_gregorian(), 29
        return {"start": ddmmyyyy(start), "end": ddmmyyyy(end), "last_day_of_year": last_day, "basis": "computed (hijridate, Umm al-Qura)"}

    # ------------------------------------------------------------------
    def emit(self) -> dict[str, str]:
        """Return {relative path: content} for the volume folder."""
        assert self.parse is not None
        cfg = self.cfg
        files: dict[str, str] = {}
        for key in sorted(self.principles, key=vm.key_sort):
            if key in self.held:
                continue
            p = self.principles[key]
            front = em.principle_front(cfg, p, self.held, self.table_joins.ruling_index.get(key))
            files[f"Principles/{vm.principle_filename(key)}"] = em.rtl_file(front, em.principle_body(cfg, p, self.principles, self.held))
        held_items = {k: [i["item_id"] for i in self.review if vm.principle_id(self.vid, k) in i.get("affected_ids", [])] for k in self.held}
        # the volume index, split into parts above the size cap (revision 28/11/2026-b (2))
        index_files = em.volume_index_files(cfg, self.parse, self.principles, self.anomalies, held_items)
        files.update(index_files)
        # topic navigation (revision 28/11/2026), each topic linking the index part that holds it
        files.update(em.topic_files(cfg, self.parse, self.principles, held_items, index_files=index_files))
        files["volume-details.md"] = em.volume_details(cfg, self.parse, self.cataloging_lines, self.extraction_summary, self.anomalies,
                                                       self.year_span_value, self.file_entries, len(self.held),
                                                       set(self.principles) - self.held)
        # the volume's other index tables, verbatim, with the generated column linking the joined files
        files.update(em.table_index_files(cfg, self.parse, self.table_joins.links, self.table_joins.page_links))
        return files

    def records(self) -> dict:
        assert self.parse is not None
        return {
            "volume_id": self.vid,
            "files": [fe["file"] for fe in self.file_entries],
            "page_classes": {str(k): v for k, v in self.parse.page_classes.items()},
            "page_labels": {str(k): v for k, v in self.parse.page_labels.items()},
            "held_principles": sorted(self.held, key=vm.key_sort),
            "extraction": self.extraction_details,
            "lines": [{"loc": l.loc, "class": l.cls, "text": l.text, "bold": round(l.bold, 2), "gap_spaces": l.gap_spaces, "unresolved": l.unresolved,
                       "tatweel_removed": l.tatweel_removed} for l in self.parse.lines],
            "blocks": [
                {"loc": b.loc, "kind": b.kind, "numbers": b.numbers, "labels": b.labels, "references": [r.ref_ar for r in b.references],
                 "title_ar": b.title_ar, "title_basis": b.title_basis, "hierarchy": vars(b.hierarchy), "paragraphs": b.wording_paragraphs,
                 "wrap_joins": b.wrap_joins, "reference_separations": b.reference_separations, "continues_block": b.continues_block}
                for b in self.parse.blocks
            ],
            "summary_rows": self.parse.summary_rows,
            "relations": {vm.principle_id(self.vid, k): [{"principle_id": vm.principle_id(self.vid, r.principle_key) if r.principle_key else None,
                                                          "relation": r.relation} for r in p.relations] for k, p in self.principles.items()},
        }


def _wording_key(p: vm.Principle) -> str:
    return "\n".join(para for f in p.facets for para in f.wording_paragraphs) + "\n" + " ".join(f.reference_line for f in p.facets)


# ----------------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------------


def volume_summary(cfg: dict, principles_count: int, with_body: int, held: int, decisions: int = 0) -> dict:
    """`principles_count` counts the published files (principles and decisions); `decisions` the decision files."""
    return {"volume_id": cfg["volume_id"], "collection_name_ar": cfg["collection_name_ar"], "collection_name_en": cfg["collection_name_en"],
            "year_hijri": str(cfg["year_hijri"]), "volume_number": str(cfg.get("volume_number") or ""), "volume_ordinal_ar": cfg.get("volume_ordinal_ar") or "",
            "folder": cfg.get("folder_name") or cfg["volume_id"], "principle_count": principles_count, "principles_with_body": with_body,
            "principles_held": held, "decision_count": decisions}


def build_volume_files(project: Project, volume_id: str) -> tuple[VolumeBuild, dict[str, str]]:
    cfg = project.load_config(volume_id)
    vb = VolumeBuild(project, cfg)
    vb.extract()
    return vb, vb.emit()


def load_guide_templates(project: Project) -> dict[str, str]:
    """{published name: template text} of AGENTS.md and its pointer files, from config/vault_guide/."""
    templates = {}
    for name, template in em.GUIDE_TEMPLATES.items():
        path = project.guide_dir / template
        if not path.is_file():
            raise SystemExit(f"reader-rule template {path} is missing (revision 28/11/2026 (1)); nothing built")
        templates[name] = path.read_text(encoding="utf-8")
    return templates


def manifest(files: dict[str, str]) -> dict[str, str]:
    return {k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in sorted(files.items())}


def collection_files(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]]) -> dict[str, str]:
    """The collection files: reader guide, registry, topic catalog, and AGENTS.md with its pointer files. A volume not
    built in this run is described by its published files."""
    summaries = []
    topics: list[tuple[str, list[dict]]] = []
    for vid in project.volume_ids():
        if vid in builds:
            vb, files = builds[vid]
            decisions = sum(1 for k in vb.principles if k not in vb.held and vm.key_kind(k) == "d")
            summary = volume_summary(vb.cfg, len(vb.principles) - len(vb.held), 0, len(vb.held), decisions)
        else:
            cfg = project.load_config(vid)
            idx = project.vault / vid / "index.md"
            count = held = 0
            if idx.exists():
                front = em.load_yaml(idx.read_text(encoding="utf-8").split("---\n")[1])
                count, held = int(front.get("principle_count", 0)), int(front.get("principles_held", 0))
            summary = volume_summary(cfg, count, 0, held)
            pdir = project.vault / summary["folder"] / "Principles"
            summary["decision_count"] = sum(1 for _p in pdir.glob("d*.md")) if pdir.is_dir() else 0
            tdir = project.vault / summary["folder"] / em.TOPICS_DIR
            files = {f"{em.TOPICS_DIR}/{p.name}": p.read_text(encoding="utf-8") for p in sorted(tdir.glob("*.md"))} if tdir.is_dir() else {}
        summaries.append(summary)
        topics.append((summary["folder"], em.topic_catalog_entries(files)))
    summaries.sort(key=lambda s: s["volume_id"])
    return {"README.md": em.collection_readme(summaries), "index.md": em.collection_registry(summaries),
            **em.topic_catalog_files(topics), **em.word_index_files(collection_word_volumes(project, builds)),
            **em.word_index_files(collection_text_volumes(project, builds), kind=em.TEXT_INDEX), **em.guide_files(load_guide_templates(project), summaries)}


def published_index_files(folder: Path) -> dict[str, str]:
    """A published volume's index.md and its parts index-NN.md, by their paths in the volume folder."""
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("index*.md"))
            if p.name == "index.md" or (em.RE_SPLIT_PART.fullmatch(p.name) and p.name.startswith("index-"))}


def collection_word_volumes(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]]) -> list[tuple[str, list[tuple[str, str]]]]:
    """The word index entries of every configured volume: from its files when built in this run, else from its
    published index (revision 28/11/2026-b (1))."""
    out = []
    for vid in project.volume_ids():
        cfg = builds[vid][0].cfg if vid in builds else project.load_config(vid)
        files = builds[vid][1] if vid in builds else published_index_files(project.vault / vid)
        out.append((cfg["volume_id"], em.word_index_entries(files)))
    return out


def collection_text_volumes(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]]) -> list[tuple[str, list[tuple[str, str]]]]:
    """The text index entries of every configured volume (revision 07/12/2026 (9)): the body text of each principle
    file, from its files when built in this run, else from its published files."""
    out = []
    for vid in project.volume_ids():
        cfg = builds[vid][0].cfg if vid in builds else project.load_config(vid)
        if vid in builds:
            files = builds[vid][1]
        else:
            folder = project.vault / vid / "Principles"
            files = {f"Principles/{p.name}": p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))} if folder.is_dir() else {}
        out.append((cfg["volume_id"], em.principle_text_entries(files)))
    return out


LEDGER_COLLECTION = "collection"  # the ledger key of the collection files (vault root and words/)
# the vault-root data files, in their order of publication: the SQL copy, then the JSON exports (revision 02/12/2026)
ROOT_DATA_FILES = (vs.SQLITE_NAME, *vx.EXPORT_NAMES)


def ledger_path(project: Project) -> Path:
    return project.work / "ledger" / "manifest.yaml"


def published_lists(project: Project, skip=()) -> set[str]:
    """The vault paths named by the publication lists of the builds that published them (work/ledger/manifest.yaml):
    each configured volume's files under its folder, the collection files, principles.sqlite and the JSON exports. `skip` leaves out
    ledger keys (a volume id, LEDGER_COLLECTION) whose list the caller derives afresh (revision 28/11/2026-b (6))."""
    path = ledger_path(project)
    ledger = read_yaml(path) if path.exists() else None
    named: set[str] = set()
    for key, files in (ledger or {}).items():
        if key in skip:
            continue
        if key in ROOT_DATA_FILES:
            named.add(key)
        elif key == LEDGER_COLLECTION:
            named |= set(files or {})
        else:
            named |= {f"{key}/{rel}" for rel in files or {}}
    return named


def vault_problems_before_publication(project: Project, builds: dict, collection: dict[str, str]) -> list[str]:
    """The clean-vault check before anything is published (revision 28/11/2026-b (6)): an interrupted swap of a
    configured volume is first recovered (section 14); then every file or folder must be a known kind and be named
    either by the list this build publishes or by the ledger of the publication it replaces (the files the swap of a
    built volume and the stale-file pass remove)."""
    for vid in project.volume_ids():
        restore_interrupted_swap(project.vault / vid)
    named = (published_lists(project) | {f"{vid}/{rel}" for vid, (_vb, files) in builds.items() for rel in files}
             | set(collection) | set(ROOT_DATA_FILES))
    import vault_verify as vv  # late import: vault_verify imports this module
    return vv.clean_vault_problems(project.vault, named, project.volume_ids())


def swap_names(published: Path) -> tuple[Path, Path]:
    """The temporary folders of a swap: siblings of the published volume folder (same filesystem, so each rename is
    one step), named with a leading dot so that neither the vault reader nor a folder listing takes them for a volume
    (volumes are the configured ones). The incoming copy, and the published folder put aside."""
    return published.with_name(f".{published.name}.incoming"), published.with_name(f".{published.name}.replaced")


def restore_interrupted_swap(published: Path) -> None:
    """After an interrupted swap: a volume put aside and not yet replaced is put back; a partial incoming copy and a
    volume put aside after its replacement was in place are removed."""
    incoming, replaced = swap_names(published)
    if replaced.exists() and not published.exists():
        replaced.rename(published)
    for p in (incoming, replaced):
        if p.exists():
            # a leftover does not touch the published volume: a locked file must not stop the build
            shutil.rmtree(p, ignore_errors=True)


def replace_published(staged: Path, published: Path) -> None:
    """Replace a published volume folder with a staged one by a swap (section 14): the staged volume is copied to a
    temporary sibling, the published folder is renamed aside, the copy is renamed into place, then the old folder is
    removed. Until the last rename the published folder is the previous volume, whole; the staged folder is kept."""
    restore_interrupted_swap(published)
    incoming, replaced = swap_names(published)
    try:
        shutil.copytree(staged, incoming)
    except BaseException:
        shutil.rmtree(incoming, ignore_errors=True)
        raise
    if replaced.exists():
        shutil.rmtree(incoming, ignore_errors=True)
        raise SystemExit(f"{published.name}: a leftover {replaced.name} could not be removed; nothing replaced")
    put_aside = published.exists()
    if put_aside:
        published.rename(replaced)
    try:
        incoming.rename(published)
    except BaseException:
        # the new copy could not be put in place (e.g. a file held by another process): put the previous volume back
        if put_aside and not published.exists():
            replaced.rename(published)
        raise
    shutil.rmtree(replaced, ignore_errors=True)


def publish_sqlite(staged: Path, published: Path) -> None:
    """Put a staged vault-root data file (principles.sqlite, a JSON export) in place by one rename (revision
    28/11/2026-b (5)); the previous copy stays whole until then."""
    vs.replace_file(staged, published)


def publish_root_data(project: Project, staging: Path) -> None:
    """Put the staged vault-root data files (ROOT_DATA_FILES) in place, in order, each by one rename. The published
    copies are first saved to work/recovery/root-data (reading a file succeeds even while a reader holds it open); if
    a replacement is refused, the files already replaced are put back from there, so the SQL copy, the JSON exports
    and the Markdown stay one publication, and the build stops with nothing replaced."""
    backup = project.work / "recovery" / "root-data"
    shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir(parents=True, exist_ok=True)
    for name in ROOT_DATA_FILES:
        if (project.vault / name).is_file():
            shutil.copy2(project.vault / name, backup / name)
    done: list[str] = []
    for name in ROOT_DATA_FILES:
        try:
            publish_sqlite(staging / name, project.vault / name)
        except OSError as exc:
            unrestored = []
            for prev in reversed(done):
                try:
                    if (backup / prev).is_file():
                        shutil.copy2(backup / prev, project.vault / prev)
                    else:
                        (project.vault / prev).unlink()
                except OSError:
                    unrestored.append(prev)
            state = (f"{', '.join(unrestored)} could not be put back (copies in {backup})" if unrestored else "nothing replaced")
            raise SystemExit(f"{name} could not be replaced (is it open in another program?); {state}: {exc}") from exc
        done.append(name)


def stage_sqlite(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]], staging: Path) -> tuple[Path, list[str]]:
    """Write principles.sqlite into the staging area from the records of the built volumes, with the rows of the
    configured volumes not built in this run carried over from the published copy (rows an earlier build wrote from
    its records), and the JSON exports (revision 02/12/2026) from the same rows beside it; returns the staged path and
    the volume ids the copy holds."""
    staged = staging / vs.SQLITE_NAME
    rows = vs.database_rows([vb for vb, _files in builds.values()], project.vault / vs.SQLITE_NAME,
                            [vid for vid in project.volume_ids() if vid not in builds], files={vid: files for vid, (_vb, files) in builds.items()})
    vs.write_database(staged, rows)
    vx.write_exports(staging, rows, staged)
    return staged, json.loads(rows["meta"][0][1])


def wording_gate(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]], accept_wording: bool) -> dict[str, dict[str, str]]:
    """The regression lock on published quoted text (revision 07/12/2026 (1)): a volume that was published before
    must have a wording lock, and a build that would change, add or remove a principle's quoted text stops before
    anything is replaced, unless the change was reviewed and is accepted with --accept-wording."""
    digests = {vid: quoted_text_digests(vid, files) for vid, (_vb, files) in builds.items()}
    if accept_wording:
        return digests
    for vid, d in digests.items():
        problems = wording_lock_problems(project, vid, d)
        rel = wording_lock_path(project, vid).relative_to(project.root).as_posix()
        if problems is None and (project.work / "ledger" / f"{vid}.yaml").exists():
            raise SystemExit(f"{vid}: no wording lock ({rel}) for a published volume; review the published text, then run "
                             "build --accept-wording once to record it; nothing replaced")
        if problems:
            raise SystemExit(f"{vid}: the build would change published quoted text ({'; '.join(problems)}); review it "
                             f"(the changes report lists the diffs after an accepted build), then rerun with --accept-wording; nothing replaced")
    return digests


def cmd_build(project: Project, volume_ids: list[str], accept_wording: bool = False) -> int:
    import vault_verify as vv

    builds: dict[str, tuple[VolumeBuild, dict[str, str]]] = {vid: build_volume_files(project, vid) for vid in volume_ids}
    digests = wording_gate(project, builds, accept_wording)
    collection = collection_files(project, builds)
    problems = vault_problems_before_publication(project, builds, collection)
    if problems:
        raise SystemExit(f"{project.vault.name}/ holds files or folders of no known kind or that no generated list names "
                         "(revision 28/11/2026-b (6)); nothing replaced: " + "; ".join(problems[:5]))
    staging = project.work / "staging"
    if staging.exists():
        shutil.rmtree(staging)
    for vid, (_vb, files) in builds.items():
        for rel, content in files.items():
            write_text(staging / vid / rel, content)
    for rel, content in collection.items():
        write_text(staging / rel, content)
    # validate the staged files before anything published is replaced (section 14)
    for vid, (vb, files) in builds.items():
        rep = vv.content_checks(vb, files, staging, vid)
        if not rep.ok:
            raise SystemExit(f"{vid}: staged files fail the content checks; nothing replaced: " + "; ".join(rep.failures()[:3]))
    rep = vv.Report()
    # the SQL copy (revision 28/11/2026-b (5)), from the same records as the Markdown, checked against the staged files
    sqlite_staged, sqlite_volumes = stage_sqlite(project, builds, staging)
    vv.check_sqlite(sqlite_staged, {vid: files for vid, (_vb, files) in builds.items()}, rep)
    vv.check_sqlite_records(sqlite_staged, list(builds.values()), rep)
    vv.check_exports(staging, sqlite_staged, rep)
    vv.check_guide_files(collection, {n: collection[n] for n in em.GUIDE_TEMPLATES}, {vid: list(files) for vid, (_vb, files) in builds.items()},
                         rep, staging, extra_paths=list(ROOT_DATA_FILES))
    if not rep.ok:
        raise SystemExit("staged guide files, principles.sqlite or the JSON exports fail their checks; nothing replaced: " + "; ".join(rep.failures()[:3]))
    # the collection navigation files (topics.md and its parts, the registry, README.md): size cap and links, against
    # the staged volumes and the published ones not built in this run
    rep = vv.Report()
    vv.check_collection_navigation(collection, rep, [staging, project.vault])
    vv.check_word_files(collection, collection_word_volumes(project, builds), rep, [staging, project.vault])
    vv.check_word_files(collection, collection_text_volumes(project, builds), rep, [staging, project.vault], kind=em.TEXT_INDEX)
    if not rep.ok:
        raise SystemExit("staged collection navigation files fail their checks; nothing replaced: " + "; ".join(rep.failures()[:3]))
    publish_build(project, builds, collection, sqlite_staged)
    for vid, d in digests.items():
        if accept_wording or wording_lock_problems(project, vid, d) is None:
            write_wording_lock(project, vid, d)
    for vid, (vb, files) in builds.items():
        open_items = [i for i in vb.review if i.get("status") == "open"]
        print(f"{vid}: {len(vb.principles) - len(vb.held)} principle files, {sum(len(p.facets) for p in vb.principles.values())} facets, "
              f"{len(vb.held)} held, {len(files)} files, review items open: {len(open_items)}, anomalies: {len(vb.anomalies)}")
    absent = [vid for vid in project.volume_ids() if vid not in sqlite_volumes]
    print(f"{vs.SQLITE_NAME} and {vx.JSONL_NAME}: {len(sqlite_volumes)} volumes" + (f"; not held (run build --all): {', '.join(absent)}" if absent else ""))
    return 0


def publish_build(project: Project, builds: dict[str, tuple[VolumeBuild, dict[str, str]]], collection: dict[str, str], sqlite_staged: Path) -> None:
    """Publish a checked build. principles.sqlite and the JSON exports go first (manifest.json last of them): they are
    the files a reader is likely to hold open (an SQL tool, an editor), and on Windows a file held open cannot be
    replaced, so a refused replacement stops the build before any Markdown is replaced; then the volume folders by
    their swaps, the collection files, the stale-file pass and the publication ledger."""
    import vault_verify as vv  # late import: vault_verify imports this module

    project.vault.mkdir(parents=True, exist_ok=True)
    publish_root_data(project, sqlite_staged.parent)
    for vid, (vb, files) in builds.items():
        published = project.vault / vid
        restore_interrupted_swap(published)
        previous: dict[str, str] = {}
        if published.exists():
            previous = vv.published_files(published)
            recovery = project.work / "recovery" / vid
            if recovery.exists():
                shutil.rmtree(recovery)
            shutil.copytree(published, recovery)
        replace_published(project.work / "staging" / vid, published)
        run = update_ledger(project, vb, files, previous)
        write_yaml(project.work / "records" / f"{vid}.yaml", vb.records())
        write_yaml(project.work / "review" / f"{vid}.yaml", {"volume_id": vid, "items": vb.review})
        write_yaml(project.work / "anomalies" / f"{vid}.yaml", {"volume_id": vid, "items": vb.anomalies})
        write_text(project.work / "reports" / f"{vid}-build-r{run}.md", build_report(vb, files, run))
    for rel, content in collection.items():
        write_text(project.vault / rel, content)
    for stale in project.vault.glob("topics-*.md"):  # catalog parts of an earlier build that this build does not publish
        if stale.name not in collection:
            stale.unlink()
    for folder in (em.WORDS_DIR, em.TEXT_WORDS_DIR):  # word files of an earlier build that this build does not publish
        for stale in project.vault.glob(f"{folder}/*.md"):
            if f"{folder}/{stale.name}" not in collection and stale.is_file():
                stale.unlink()
    mpath = ledger_path(project)
    manifests = read_yaml(mpath) if mpath.exists() else {}
    for vid, (_vb, files) in builds.items():
        manifests[vid] = manifest(files)
    manifests[LEDGER_COLLECTION] = manifest(collection)
    for name in ROOT_DATA_FILES:
        manifests[name] = sha256_file(project.vault / name)
    write_yaml(mpath, manifests)
    # nothing but this publication is under the vault (revision 28/11/2026-b (6))
    problems = vv.clean_vault_problems(project.vault, published_lists(project), project.volume_ids())
    if problems:
        raise SystemExit(f"{project.vault.name}/ is not clean after publication: " + "; ".join(problems[:5]))


def _wording_of_file(text: str) -> list[str]:
    import vault_verify as vv

    body = vv.split_front(text)[1]
    return [em.md_unescape(l) for l in body.split("\n") if l.strip() and not vv.GENERATED_LINE.match(l)]


def update_ledger(project: Project, vb: VolumeBuild, files: dict[str, str], previous: dict[str, str]) -> int:
    path = project.work / "ledger" / f"{vb.vid}.yaml"
    ledger: dict[str, Any] = read_yaml(path) if path.exists() else {"volume_id": vb.vid, "run_counter": 0, "principles": {}}
    ledger["run_counter"] = int(ledger.get("run_counter", 0)) + 1
    run = ledger["run_counter"]
    old_sources = {s.get("file"): s.get("sha256") for s in ledger.get("sources") or []}
    new_sources = {(e.get("stored_name") or e["original_name"]): e.get("sha256") for e in vb.cfg.get("source_files", [])}
    inputs_changed = bool(old_sources) and old_sources != new_sources
    added, removed, reworded, relabelled, related = [], [], [], [], []
    seen: set[str] = set()
    for key, p in vb.principles.items():
        pid = vm.principle_id(vb.vid, key)
        seen.add(pid)
        digest = hashlib.sha256(p.wording_signature.encode("utf-8")).hexdigest()
        labels = list(p.page_labels)
        rel_sig = sorted(f"{r.relation}:{vm.principle_id(vb.vid, r.principle_key) if r.principle_key else r.target_citation_ar}" for r in p.relations)
        rec = ledger["principles"].get(pid)
        if rec is None:
            ledger["principles"][pid] = {"first_run": run, "wording_sha256": digest, "facets": len(p.facets), "held": key in vb.held,
                                         "page_labels": labels, "relations": rel_sig}
            if run > 1:
                added.append(pid)
        else:
            if rec.get("wording_sha256") != digest:
                rec.setdefault("history", []).append({"run": run, "previous_wording_sha256": rec.get("wording_sha256")})
                rec["wording_sha256"] = digest
                reworded.append(pid)
            if rec.get("page_labels") is not None and rec.get("page_labels") != labels:
                relabelled.append(f"{pid}: {rec.get('page_labels')} -> {labels}")
            if rec.get("relations") is not None and rec.get("relations") != rel_sig:
                related.append(f"{pid}: {sorted(set(rec.get('relations')) ^ set(rel_sig))}")
            rec.update({"facets": len(p.facets), "held": key in vb.held, "page_labels": labels, "relations": rel_sig})
    for pid, rec in ledger["principles"].items():
        if pid not in seen and not rec.get("absent_since"):
            rec["absent_since"] = run  # ledger IDs are never dropped
            removed.append(pid)
    ledger["sources"] = [{"file": f, "sha256": h} for f, h in new_sources.items()]
    write_yaml(path, ledger)
    if inputs_changed or added or removed or reworded or relabelled or related:
        lines = [f"# Changes — {vb.vid} (run {run})", "",
                 f"- input hashes changed: {'yes' if inputs_changed else 'no'}",
                 f"- added: {', '.join(added) or '0'}",
                 f"- removed from the sources (kept in the ledger): {', '.join(removed) or '0'}",
                 f"- reworded: {', '.join(reworded) or '0'}",
                 f"- page labels changed: {'; '.join(relabelled) or '0'}",
                 f"- relations changed: {'; '.join(related) or '0'}", ""]
        for pid in reworded:
            rel = f"Principles/{pid.split(':')[-1]}.md"
            old = _wording_of_file(previous[rel]) if rel in previous else []
            new = _wording_of_file(files[rel]) if rel in files else []
            lines += [f"## {pid}", "", "```diff"] + list(difflib.unified_diff(old, new, "previous", "current", lineterm="")) + ["```", ""]
        for pid in removed:
            lines += [f"- {pid}: wording published earlier is absent from the newer source; its last file is kept under work/recovery/ and the item is open for review", ""]
            vb.add_review("other", pid, "", "principle absent from the newer source", affected_ids=[pid])
        write_text(project.work / "reports" / f"{vb.vid}-changes-r{run}.md", "\n".join(lines))
    return run


def build_report(vb: VolumeBuild, files: dict[str, str], run: int) -> str:
    assert vb.parse is not None
    classes = collections.Counter(l.cls for l in vb.parse.lines)
    ocr = vb.project.work / "review" / f"ocr-{vb.vid}.yaml"
    ocr_line = f"recorded in {ocr.relative_to(vb.project.root)}" if ocr.exists() else (
        "not run in this environment (tesseract absent)" if shutil.which("tesseract") is None else "not run yet (pipeline.py ocr-confirm)")
    apparatus = {str(p): {"images": len(a["images"]), "drawings": a["drawings"]} for p, a in vb.parse.page_apparatus.items() if a["images"] or a["drawings"]}
    lines = [f"# Build report — {vb.vid} (run {run})", "",
             f"- source files: {', '.join(fe['file'] for fe in vb.file_entries)}",
             f"- principle files: {len(vb.principles) - len(vb.held)}; held: {len(vb.held)}; facets: {sum(len(p.facets) for p in vb.principles.values())}; vault files: {len(files)}",
             f"- page classes: {dict(sorted(collections.Counter(vb.parse.page_classes.values()).items()))}",
             f"- line classes: {dict(sorted(classes.items()))}",
             f"- apparatus excluded per page (images, non-ruling drawings): {apparatus}",
             f"- glyphs by status: {vb.extraction_details.get('glyphs_by_status')}",
             f"- wrap joins: {vb.extraction_details.get('wrap_joins')}; reference separations: {vb.extraction_details.get('reference_separations')}; "
             f"geometry-inserted spaces: {vb.extraction_details.get('geometry_spaces')}; tatweel runs removed: {vb.extraction_details.get('tatweel_runs_removed')}; "
             f"duplicate space glyphs dropped: {vb.extraction_details.get('duplicate_space_glyphs_dropped')}; "
             f"covered space glyphs dropped: {vb.extraction_details.get('covered_space_glyphs_dropped')}",
             f"- summary-index coverage: {vb.extraction_details.get('summary_coverage')}",
             "- configured files not read for wording: " + ("; ".join(
                 f"{e.get('stored_name') or e['original_name']} ({e.get('kind')}: {e.get('not_read_basis') or e.get('note') or 'no basis recorded'})"
                 for e in vb.cfg.get('source_files') or [] if e.get('kind') not in ('index', 'principle')) or "none"),
             "- entry components the index prints for no entry: " + ("; ".join(
                 f"{parse.file}: {', '.join(vm.components_not_printed(parse))}" for _e, parse in vb.parses if vm.components_not_printed(parse)) or "none"),
             "- fonts identified by identical outlines in other verified sources: " + ("; ".join(
                 f"{name}: {r['font']} = {', '.join(r['same_font_in'])} ({r['glyph_ids_with_text']} texts, {r['inherited_repairs']} repairs)"
                 for name, rows in sorted((vb.extraction_details.get('reference_fonts') or {}).items()) for r in rows) or "none"),
             f"- rulings index join (rows by join_basis): {vb.table_joins.counts.get('rulings')}",
             f"- instruments index page links (pages by basis): {vb.table_joins.counts.get('instruments')}",
             f"- review items: {len(vb.review)} (open: {sum(1 for i in vb.review if i.get('status') == 'open')})",
             "- notes (not review items; project rule 3, extract and convert only):",
             *[f"  - {n}" for n in vb.notes],
             *[f"  - {n}" for _e, parse in vb.parses for n in (parse.summary_coverage or {}).get("notes", [])],
             *[f"  - see-also target not among the supplied pages: {vm.principle_id(vb.vid, k)}: {r.target_citation_ar}"
               for k, p in sorted(vb.principles.items(), key=lambda kv: vm.key_sort(kv[0])) for r in p.relations if r.relation == "see_also" and not r.target_supplied],
             f"- anomalies: {len(vb.anomalies)}",
             f"- OCR confirmation: {ocr_line}",
             f"- active execution profile: {'windows-local' if sys.platform.startswith('win') else 'linux-repo'}", ""]
    if vb.review:
        lines += ["## Review items", ""]
        for i in vb.review:
            lines.append(f"- {i['item_id']} [{i['issue_type']}] {i['location']}: {i['observed']} — {i['note']} ({i.get('status')})")
        lines.append("")
    return "\n".join(lines)


def cmd_lock(project: Project, volume_ids: list[str], accept_wording: bool = False) -> int:
    """Record the wording lock of published volumes from their published files, without building or changing the
    vault (revision 07/12/2026 (1)). An existing lock is kept unless --accept-wording; run verify first, so the locked
    text is the text a fresh derivation gives."""
    import vault_verify as vv

    for vid in volume_ids:
        published = project.vault / vid
        if not published.exists():
            print(f"{vid}: not published; build records its lock")
            continue
        digests = quoted_text_digests(vid, vv.published_files(published))
        problems = wording_lock_problems(project, vid, digests)
        if problems is None or accept_wording:
            write_wording_lock(project, vid, digests)
            print(f"{vid}: wording lock recorded ({len(digests)} principles)")
        else:
            print(f"{vid}: lock kept ({'; '.join(problems) or 'equal to the published text'})")
        fixture = project.root / "tests" / "fixtures" / f"{vid}.expected.yaml"
        if not fixture.exists() or accept_wording:  # the structural regression values (section 14, FIXTURES; task 3)
            vb, _files = build_volume_files(project, vid)
            write_yaml(fixture, vv.fixture_values(vb))
            print(f"{vid}: fixture written ({fixture.relative_to(project.root).as_posix()})")
    return 0


def cmd_calibrate(project: Project, volume_id: str) -> int:
    cfg = project.load_config(volume_id)
    vb = VolumeBuild(project, cfg)
    entries = [e for e in cfg.get("source_files", []) if e.get("kind") in ("index", "principle")]
    out = project.work / "calibration" / volume_id
    crops = out / "crops"
    crops.mkdir(parents=True, exist_ok=True)
    inventory: dict[tuple[str, str, int], dict] = {}
    fonts_all = []
    pages_all = []
    for entry in entries:
        path = vb.source_path(entry)
        doc = pymupdf.open(str(path))
        fm, repairs = vb.font_maps(doc, path)
        for pno in range(1, len(doc) + 1):
            page = doc[pno - 1]
            pages_all.append({"file": path.name, "page": pno, "text_chars": len(page.get_text("text").strip()), "images": len(page.get_images()),
                              "drawings": len(page.get_drawings())})
            for g in ps.page_glyphs(doc, pno, fm, repairs, vb.settings):
                key = (path.name, g.font, g.gid)
                rec = inventory.setdefault(key, {"file": path.name, "font": g.font, "gid": g.gid, "text": g.text, "status": g.status, "count": 0, "first": None})
                rec["count"] += 1
                if rec["first"] is None:
                    rec["first"] = {"page": pno, "x0": round(g.x0, 1), "y0": round(g.y0, 1), "x1": round(g.x1, 1), "y1": round(g.y1, 1)}
                    if g.unresolved or g.status.startswith("repair") or len(g.text) > 1:
                        name = f"{g.font}_{g.gid}_p{pno}.png"
                        ps.render_crop(doc, pno, (g.x0 - 20, g.y0 - 3, g.x1 + 20, g.y1 + 3), crops / name, dpi=500)
                        rec["crop"] = f"crops/{name}"
        fonts_all += [{"file": path.name, "xref": f.xref, "name": f.full_name, "base": f.base, "encoding": f.encoding, "kind": f.kind,
                       "cmap_entries": len(f.cmap), "pages": f.pages} for f in fm.fonts.values()]
    write_yaml(out / "glyphs.yaml", {"volume_id": volume_id, "fonts": fonts_all, "pages": pages_all,
                                     "glyphs": sorted(inventory.values(), key=lambda r: (r["file"], r["font"], r["gid"]))})
    unresolved = [r for r in inventory.values() if r["status"].startswith("unresolved")]
    print(f"{volume_id}: {len(inventory)} glyph keys, {len(unresolved)} unresolved; inventory at {out / 'glyphs.yaml'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "verify", "crosscheck", "calibrate", "ocr-confirm", "lock", "all", "final-report"])
    ap.add_argument("--volume", help="volume_id")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--project", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--accept-wording", action="store_true",
                    help="build: publish reviewed changes to quoted text and rewrite the wording locks (config/wording/)")
    ap.add_argument("--quick", action="store_true", help="verify: check the published vault against the publication ledger, manifest.json and the wording locks in seconds (no re-derivation)")
    ap.add_argument("--skip-ocr", action="store_true", help="all: do not run ocr-confirm even when the OCR record is not current")
    args = ap.parse_args(argv)
    project = Project(Path(args.project).resolve())
    if args.command == "calibrate":
        if not args.volume:
            ap.error("calibrate needs --volume")
        return cmd_calibrate(project, args.volume)
    volume_ids = project.volume_ids() if args.all or not args.volume else [args.volume]
    if not volume_ids:
        ap.error("no volume configured")
    if args.command in ("all", "final-report"):
        import vault_produce as vp

        if args.command == "all":
            return vp.cmd_all(project, volume_ids, accept_wording=args.accept_wording, skip_ocr=args.skip_ocr)
        return vp.cmd_final_report(project, volume_ids)
    if args.command == "lock":
        return cmd_lock(project, volume_ids, accept_wording=args.accept_wording)
    if args.command == "build":
        return cmd_build(project, volume_ids, accept_wording=args.accept_wording)
    import vault_verify as vv

    if args.command == "verify" and args.quick:
        return vv.cmd_verify_quick(project, volume_ids)
    if args.command == "verify":
        return vv.cmd_verify(project, volume_ids, build_volume_files)
    if args.command == "crosscheck":
        return vv.cmd_crosscheck(project, volume_ids)
    if args.command == "ocr-confirm":
        return vv.cmd_ocr_confirm(project, volume_ids, build_volume_files)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
