"""The JSON exports of the vault (revision 02/12/2026): Saudi-Principles/principles.jsonl, principles.schema.json and
manifest.json.

principles.jsonl holds one JSON object per line, one line per published principle or decision file, in principle_id
order. Each record is derived from the rows of principles.sqlite (vault_sqlite.database_rows), which come from the same
in-memory records as the Markdown and are checked against it; nothing is parsed back from the Markdown. Text values
are the printed text with the Markdown escapes removed, as in the SQL copy. principles.schema.json is the JSON Schema
(draft 2020-12) of one record. manifest.json names the volumes the exports were built from (with the digest of their
published Markdown) and the size and sha256 of each data file. The files carry no date and no machine detail: equal
records give equal bytes. The Markdown files are the authority; these are copies for programs and for AI tools that
take one file of records (an upload, a retrieval index).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import vault_sqlite as vs

JSONL_NAME = "principles.jsonl"
SCHEMA_NAME = "principles.schema.json"
MANIFEST_NAME = "manifest.json"
# the order of publication: the manifest, which names the other two, goes last
EXPORT_NAMES = (JSONL_NAME, SCHEMA_NAME, MANIFEST_NAME)
EXPORT_VERSION = 1
VAULT_NAME = "Saudi-Principles"
SCHEMA_ID = f"{VAULT_NAME}/{SCHEMA_NAME}"
NOTES = ("The Markdown files of the vault (Saudi-Principles/) are the authority; principles.jsonl and principles.sqlite are "
         "copies of the same records for programs and AI tools. principles.jsonl holds one JSON object per line, one per "
         "principle or decision file, in principle_id order, described by principles.schema.json. Text values are the "
         "printed text with the Markdown backslash escapes removed. Quote and cite from the Markdown file named by path, "
         "or copy citation_ar / citation_en exactly. volumes[].markdown_sha256 is the digest of the volume's published "
         "Markdown the exports were built from (as volumes.markdown_sha256 of principles.sqlite): sha256 over the "
         "volume's .md files in sorted order of their paths relative to the volume folder, feeding for each its UTF-8 "
         "path and then the 32-byte sha256 of its UTF-8 text; a different digest means a stale copy. files[] gives the "
         "bytes and sha256 of each data file, so a damaged file can be told.")

_NULL_STR = {"type": ["string", "null"]}
_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}
_CELLS = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["value_ar"],
                                     "properties": {"header_ar": _STR, "value_ar": _STR}}}


def _obj(props: dict, description: str | None = None) -> dict:
    out = {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    return ({"description": description} | out) if description else out


SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    "title": "One principle or decision file of the Saudi-Principles vault (one line of principles.jsonl)",
    **_obj({
        "principle_id": {"type": "string", "pattern": "^[A-Za-z0-9_.-]+:[pd][0-9]{3,}(-dup[0-9]+)?$",
                         "description": "<volume_id>:pNNN for a principle, <volume_id>:dNNN for a decision (-dupN after a decided split)"},
        "volume_id": _STR,
        "kind": {"enum": ["principle", "decision"]},
        "number": {"type": "integer", "minimum": 0, "description": "the printed number as an integer"},
        "principle_number": {"type": "string", "description": "the number as printed, such as 151 or قرار (1)"},
        "path": {"type": "string", "description": "the Markdown file, relative to the vault root: the authority to quote from"},
        "collection_name_ar": _STR,
        "collection_name_en": _STR,
        "year_hijri": _STR,
        "volume_number": _NULL_STR,
        "title_ar": _STR,
        "title_en": _STR,
        "citation_ar": {"type": "string", "description": "the citation to copy exactly; it ends with « — » and the principle_id"},
        "citation_en": _STR,
        "index_letters": _STR_LIST,
        "page_ids": {"type": "array", "items": {"type": "string", "pattern": "^G.+$",
                                                 "description": "G and the printed page, four digits when it is a number"}},
        "index_page_ids": {"type": "array", "items": {"type": "string", "pattern": "^GI[0-9]{4,}$"}},
        "source_anomalies": {"type": "boolean"},
        "ruling_references": {"type": "array", "items": _obj({"ref_ar": _STR, "ruling_ref_id": _NULL_STR})},
        "ruling_index": {"type": "array", "items": _obj({"section_ar": _NULL_STR, "cells": _CELLS, "join_basis": _STR})},
        "shared_with": _STR_LIST,
        "listings": {"type": "array", "minItems": 1, "items": _obj({
            "facet": {"type": "integer", "minimum": 1},
            "letter": _NULL_STR,
            "topic_id": _NULL_STR,
            "topic_title_ar": _NULL_STR,
            "subtopic": _NULL_STR,
            "title_ar": _STR,
            "page_label": _NULL_STR,
            "page_id": _NULL_STR,
            "index_page_id": _STR,
            "reference_line": _NULL_STR,
            "paragraphs": _STR_LIST,
        }, "one # or ## section of the file (the «صيغة أخرى» sections aside), in file order")},
        "instruments": {"type": "array", "items": _obj({
            "row_seq": {"type": "integer", "minimum": 1},
            "section_ar": _NULL_STR,
            "cells": _CELLS,
            "pages": {"type": "array", "items": _obj({"page": _STR, "basis": _STR})},
        }, "a row of the volume's instruments index that links this file, with the printed pages that do")},
        "anomalies": _STR_LIST,
    }),
}


def _json_line(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def record_rows(rows: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    """The rows of database_rows without the generated listing_id (the form read_volume_rows gives), every table but
    meta."""
    out = {t: list(r) for t, r in rows.items() if t != "meta"}
    if out.get("listings") and len(out["listings"][0]) == len(vs.COLUMNS["listings"]):
        out["listings"] = [r[1:] for r in out["listings"]]
    return out


def _dicts(rows: dict[str, list[tuple]], table: str) -> list[dict]:
    cols = [c for c in vs.COLUMNS[table] if c != "listing_id"]
    return [dict(zip(cols, r)) for r in rows.get(table, [])]


def _page_key(page: str) -> tuple:
    return (int(page), page) if page.isdigit() else (float("inf"), page)


def records(rows: dict[str, list[tuple]]) -> list[dict]:
    """One record per principles row, in principle_id order, from the SQL copy's rows (record_rows form)."""
    vols = {v["volume_id"]: v for v in _dicts(rows, "volumes")}
    topic_title = {t["topic_id"]: t["title_ar"] for t in _dicts(rows, "topics")}
    by: dict[str, dict[str, list]] = {k: {} for k in ("listings", "ruling_refs", "ruling_index", "shared_with", "anomalies")}
    for table in by:
        for d in _dicts(rows, table):
            if d.get("principle_id") is not None:
                by[table].setdefault(d["principle_id"], []).append(d)
    instruments = {(d["volume_id"], d["row_seq"]): d for d in _dicts(rows, "instruments")}
    links: dict[str, dict[int, list[dict]]] = {}
    for d in _dicts(rows, "instrument_links"):
        links.setdefault(d["principle_id"], {}).setdefault(d["row_seq"], []).append(d)
    out = []
    for p in sorted(_dicts(rows, "principles"), key=lambda d: d["principle_id"]):
        pid, vid = p["principle_id"], p["volume_id"]
        vol = vols.get(vid, {})
        rec = {
            "principle_id": pid,
            "volume_id": vid,
            "kind": "decision" if p["kind"] == "d" else "principle",
            "number": p["number"],
            "principle_number": p["principle_number"],
            "path": p["path"],
            "collection_name_ar": p["collection_name_ar"],
            "collection_name_en": p["collection_name_en"],
            "year_hijri": vol.get("year_hijri", ""),
            "volume_number": p["volume_number"],
            "title_ar": p["principle_title_ar"],
            "title_en": p["principle_title_en"],
            "citation_ar": p["citation_ar"],
            "citation_en": p["citation_en"],
            "index_letters": json.loads(p["index_letter"]),
            "page_ids": json.loads(p["page_id"]),
            "index_page_ids": json.loads(p["index_page_id"]),
            "source_anomalies": bool(p["source_anomalies"]),
            "ruling_references": [{"ref_ar": r["ref_ar"], "ruling_ref_id": r["ruling_ref_id"]}
                                  for r in sorted(by["ruling_refs"].get(pid, []), key=lambda r: r["seq"])],
            "ruling_index": [{"section_ar": r["section_ar"], "cells": json.loads(r["cells"]), "join_basis": r["join_basis"]}
                             for r in sorted(by["ruling_index"].get(pid, []), key=lambda r: r["seq"])],
            "shared_with": sorted(r["shared_id"] for r in by["shared_with"].get(pid, [])),
            "listings": [{"facet": l["facet"], "letter": l["letter"], "topic_id": l["topic_id"],
                          "topic_title_ar": topic_title.get(l["topic_id"]) if l["topic_id"] else None, "subtopic": l["subtopic"],
                          "title_ar": l["title_ar"], "page_label": l["page_label"], "page_id": l["page_id"],
                          "index_page_id": l["index_page_id"], "reference_line": l["reference_line"],
                          "paragraphs": l["body"].split("\n") if l["body"] else []}
                         for l in sorted(by["listings"].get(pid, []), key=lambda l: l["facet"])],
            "instruments": [{"row_seq": seq, "section_ar": instruments[(vid, seq)]["section_ar"],
                             "cells": json.loads(instruments[(vid, seq)]["cells"]),
                             "pages": [{"page": l["page"], "basis": l["basis"]} for l in sorted(found, key=lambda l: _page_key(l["page"]))]}
                            for seq, found in sorted(links.get(pid, {}).items()) if (vid, seq) in instruments],
            "anomalies": [a["note_ar"] for a in sorted(by["anomalies"].get(pid, []), key=lambda a: a["seq"])],
        }
        out.append(rec)
    return out


def jsonl_text(recs: list[dict]) -> str:
    return "".join(_json_line(r) + "\n" for r in recs)


def schema_text() -> str:
    return json.dumps(SCHEMA, ensure_ascii=False, indent=2) + "\n"


def manifest_text(rows: dict[str, list[tuple]], blobs: dict[str, bytes], record_count: int) -> str:
    """manifest.json: the volumes the exports hold and the bytes and sha256 of each data file in `blobs` (name ->
    bytes; principles.jsonl, principles.schema.json and principles.sqlite)."""
    volumes = [{"volume_id": v["volume_id"], "folder": v["folder"], "collection_name_ar": v["collection_name_ar"],
                "collection_name_en": v["collection_name_en"], "year_hijri": v["year_hijri"], "volume_number": v["volume_number"],
                "file_count": v["file_count"], "decision_count": v["decision_count"], "markdown_sha256": v["markdown_sha256"]}
               for v in sorted(_dicts(rows, "volumes"), key=lambda v: v["volume_id"])]
    files = []
    for name in sorted(blobs):
        entry = {"path": name, "bytes": len(blobs[name]), "sha256": hashlib.sha256(blobs[name]).hexdigest()}
        if name == JSONL_NAME:
            entry["records"] = record_count
            entry["schema"] = SCHEMA_NAME
        files.append(entry)
    doc = {"vault": VAULT_NAME, "export_version": EXPORT_VERSION, "sqlite_schema_version": vs.SCHEMA_VERSION,
           "notes": NOTES, "volumes": volumes, "files": files}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def read_rows(sqlite_path: Path) -> dict[str, list[tuple]] | None:
    """Every volume's rows of an existing principles.sqlite (record_rows form); None when it cannot be read or is of
    another schema version (a copy that holds no principle gives empty tables, not None)."""
    import sqlite3

    try:
        con = sqlite3.connect(Path(sqlite_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            meta = con.execute("SELECT schema_version, volumes FROM meta").fetchone()
        finally:
            con.close()
        if not meta or meta[0] != vs.SCHEMA_VERSION:
            return None
        volumes = json.loads(meta[1])
    except (sqlite3.Error, ValueError, TypeError):
        return None
    return vs.read_volume_rows(Path(sqlite_path), volumes)


def export_files(rows: dict[str, list[tuple]], sqlite_bytes: bytes) -> dict[str, bytes]:
    """The three export files (name -> bytes) for the SQL copy's `rows` (record_rows form) and the bytes of that copy."""
    recs = records(rows)
    jsonl = jsonl_text(recs).encode("utf-8")
    schema = schema_text().encode("utf-8")
    manifest = manifest_text(rows, {JSONL_NAME: jsonl, SCHEMA_NAME: schema, vs.SQLITE_NAME: sqlite_bytes}, len(recs)).encode("utf-8")
    return {JSONL_NAME: jsonl, SCHEMA_NAME: schema, MANIFEST_NAME: manifest}


def write_exports(folder: Path, rows: dict[str, list[tuple]], sqlite_path: Path) -> dict[str, Path]:
    """Write the exports into `folder` (the staging area) beside the SQL copy at `sqlite_path`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, data in export_files(record_rows(rows), Path(sqlite_path).read_bytes()).items():
        (folder / name).write_bytes(data)
        out[name] = folder / name
    return out
