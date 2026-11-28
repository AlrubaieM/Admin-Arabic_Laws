"""The optional SQL copy of the vault, Saudi-Principles/principles.sqlite (revision 28/11/2026-b (5)).

The rows are taken from the same in-memory records the Markdown is rendered from (the principle frontmatter of
vault_emit.principle_front, the facets, the table joins, the topics and the recorded anomalies), never parsed back
from the Markdown. The file is deterministic: one transaction, every table filled in sorted primary-key order,
page size 4096, rollback journal (journal_mode DELETE, no WAL), then VACUUM; equal records give equal bytes on one
SQLite version. The Markdown files are the authority; this is a copy for readers with an SQL tool.

listings_fts is a contentless FTS5 table whose rowid is listings.listing_id. It indexes the lookup form of title_ar
and body (tashkeel and tatweel removed, as the word index looks words up, revision 28/11/2026-b (1)): the unicode61
tokenizer splits a word at an Arabic mark, so an index of the printed text would not find «الدَّعْوَى» by «الدعوى».
The verbatim text stays in listings.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import vault_emit as em
import vault_model as vm

SQLITE_NAME = "principles.sqlite"
SCHEMA_VERSION = 2
# meta.notes: what a reader who has only this file must know (the same rules as the SQL notes of AGENTS.md)
NOTES = ("The Markdown files of the vault (Saudi-Principles/) are the authority; this file is a copy of their records for readers "
         "with an SQL tool. Text columns hold the printed text with the Markdown escapes removed (a leading backslash before "
         "- # > + | < and the like): compare them with a file after removing the backslash escapes. listings_fts indexes the "
         "lookup form of listings.title_ar and listings.body (tashkeel, every combining mark, and the tatweel removed; nothing "
         "else changed) under the rowid listings.listing_id: reduce a MATCH string to that lookup form first, or it finds "
         "nothing. JSON columns (json_each reads them): principles.index_letter, principles.page_id, principles.index_page_id, "
         "ruling_index.cells, instruments.cells, instruments.principle_ids and meta.volumes; listings.page_id and "
         "listings.index_page_id are plain ids, and listings.page_id is NULL where the printed index row has no page. "
         "volumes.markdown_sha256 is the digest of the volume's published Markdown files that the copy was built from "
         "(sha256 over the sorted relative paths, each followed by the sha256 of its UTF-8 text); a different digest means "
         "a stale copy. anomalies.principle_id may name a principle that has no file (held).")
PAGE_SIZE = 4096
FTS_TOKENIZE = "unicode61 remove_diacritics 2"

# table -> (column definitions in order, primary-key columns); the insert order is the order of this dict (parents
# first), and each table's rows are inserted sorted by its primary key
_TABLES: dict[str, tuple[list[tuple[str, str]], list[str]]] = {
    "meta": ([("schema_version", "INTEGER NOT NULL"), ("volumes", "TEXT NOT NULL"), ("notes", "TEXT NOT NULL")], ["schema_version"]),
    "volumes": ([("volume_id", "TEXT NOT NULL"), ("folder", "TEXT NOT NULL UNIQUE"), ("collection_name_ar", "TEXT NOT NULL"),
                 ("collection_name_en", "TEXT NOT NULL"), ("year_hijri", "TEXT NOT NULL"), ("volume_number", "TEXT"),
                 ("volume_ordinal_ar", "TEXT"), ("publisher_ar", "TEXT"), ("publisher_en", "TEXT"), ("file_count", "INTEGER NOT NULL"),
                 ("decision_count", "INTEGER NOT NULL"), ("held_count", "INTEGER NOT NULL"),
                 ("markdown_sha256", "TEXT")], ["volume_id"]),
    "topics": ([("topic_id", "TEXT NOT NULL"), ("volume_id", "TEXT NOT NULL REFERENCES volumes(volume_id)"), ("letter", "TEXT NOT NULL"),
                ("title_ar", "TEXT NOT NULL"), ("row_count", "INTEGER NOT NULL"), ("path", "TEXT NOT NULL")], ["topic_id"]),
    "principles": ([("principle_id", "TEXT NOT NULL"), ("volume_id", "TEXT NOT NULL REFERENCES volumes(volume_id)"),
                    ("kind", "TEXT NOT NULL CHECK (kind IN ('p', 'd'))"), ("number", "INTEGER NOT NULL"),
                    ("collection_name_ar", "TEXT NOT NULL"), ("collection_name_en", "TEXT NOT NULL"), ("volume_number", "TEXT"),
                    ("principle_number", "TEXT NOT NULL"), ("principle_title_ar", "TEXT NOT NULL"), ("principle_title_en", "TEXT NOT NULL"),
                    ("citation_ar", "TEXT NOT NULL"), ("citation_en", "TEXT NOT NULL"), ("index_letter", "TEXT NOT NULL"),
                    ("page_id", "TEXT NOT NULL"), ("index_page_id", "TEXT NOT NULL"), ("source_anomalies", "INTEGER NOT NULL"),
                    ("path", "TEXT NOT NULL UNIQUE")], ["principle_id"]),
    "listings": ([("listing_id", "INTEGER NOT NULL"), ("principle_id", "TEXT NOT NULL REFERENCES principles(principle_id)"),
                  ("facet", "INTEGER NOT NULL"), ("letter", "TEXT"), ("topic_id", "TEXT REFERENCES topics(topic_id)"), ("subtopic", "TEXT"),
                  ("title_ar", "TEXT NOT NULL"), ("page_label", "TEXT"), ("page_id", "TEXT"), ("index_page_id", "TEXT NOT NULL"),
                  ("reference_line", "TEXT"), ("body", "TEXT NOT NULL")], ["listing_id"]),
    "ruling_refs": ([("principle_id", "TEXT NOT NULL REFERENCES principles(principle_id)"), ("seq", "INTEGER NOT NULL"),
                     ("ref_ar", "TEXT NOT NULL"), ("ruling_ref_id", "TEXT")], ["principle_id", "seq"]),
    "ruling_index": ([("principle_id", "TEXT NOT NULL REFERENCES principles(principle_id)"), ("seq", "INTEGER NOT NULL"),
                      ("section_ar", "TEXT"), ("cells", "TEXT NOT NULL"), ("join_basis", "TEXT NOT NULL")], ["principle_id", "seq"]),
    "instruments": ([("volume_id", "TEXT NOT NULL REFERENCES volumes(volume_id)"), ("row_seq", "INTEGER NOT NULL"), ("section_ar", "TEXT"),
                     ("cells", "TEXT NOT NULL"), ("principle_ids", "TEXT NOT NULL")], ["volume_id", "row_seq"]),
    "instrument_links": ([("volume_id", "TEXT NOT NULL"), ("row_seq", "INTEGER NOT NULL"), ("page", "TEXT NOT NULL"),
                          ("principle_id", "TEXT NOT NULL REFERENCES principles(principle_id)"), ("basis", "TEXT NOT NULL")],
                         ["volume_id", "row_seq", "page", "principle_id"]),
    "shared_with": ([("principle_id", "TEXT NOT NULL REFERENCES principles(principle_id)"), ("shared_id", "TEXT NOT NULL REFERENCES principles(principle_id)")],
                    ["principle_id", "shared_id"]),
    "anomalies": ([("volume_id", "TEXT NOT NULL REFERENCES volumes(volume_id)"), ("seq", "INTEGER NOT NULL"), ("principle_id", "TEXT"),
                   ("note_ar", "TEXT NOT NULL")], ["volume_id", "seq"]),
}
COLUMNS: dict[str, list[str]] = {t: [c for c, _d in cols] for t, (cols, _pk) in _TABLES.items()}
# the tables a reader queries, as AGENTS.md names them (meta first, the search table last)
TABLES = [*_TABLES, "listings_fts"]
_FOREIGN = {"instrument_links": "FOREIGN KEY (volume_id, row_seq) REFERENCES instruments(volume_id, row_seq)"}
INDEXES = {
    "principles_volume_id": "principles(volume_id)", "listings_principle_id": "listings(principle_id, facet)",
    "listings_topic_id": "listings(topic_id)", "listings_page_id": "listings(page_id)", "listings_index_page_id": "listings(index_page_id)",
    "topics_volume_id": "topics(volume_id)", "instrument_links_principle_id": "instrument_links(principle_id)",
    "instrument_links_page": "instrument_links(page)", "shared_with_shared_id": "shared_with(shared_id)",
    "anomalies_principle_id": "anomalies(principle_id)", "ruling_refs_ruling_ref_id": "ruling_refs(ruling_ref_id)",
}


def schema() -> list[str]:
    """The DDL statements, in creation order."""
    out = []
    for table, (cols, pk) in _TABLES.items():
        parts = [f"{c} {d}" for c, d in cols] + [f"PRIMARY KEY ({', '.join(pk)})"]
        if table == "listings":
            parts.append("UNIQUE (principle_id, facet)")
        if table in _FOREIGN:
            parts.append(_FOREIGN[table])
        out.append(f"CREATE TABLE {table} ({', '.join(parts)})")
    out += [f"CREATE INDEX {name} ON {on}" for name, on in INDEXES.items()]
    out.append(f"CREATE VIRTUAL TABLE listings_fts USING fts5(title_ar, body, content='', tokenize='{FTS_TOKENIZE}')")
    return out


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _as_list(value) -> list:
    return [] if value is None else value if isinstance(value, list) else [value]


def lookup_text(text: str) -> str:
    """The text the search table indexes: the lookup form of the word index (tashkeel and tatweel removed)."""
    return em.word_lookup_form(text or "")


def markdown_digest(files: dict[str, str]) -> str:
    """The digest of a volume's published files (path relative to the volume folder -> text): sha256 over the sorted
    paths, each followed by the sha256 of its UTF-8 text. volumes.markdown_sha256 names the Markdown a copy was built
    from, so a stale copy can be told."""
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode("utf-8"))
        h.update(hashlib.sha256(files[k].encode("utf-8")).digest())
    return h.hexdigest()


def volume_rows(vb, files: dict[str, str] | None = None) -> dict[str, list[tuple]]:
    """The rows of one built volume (listings without listing_id: database_rows gives it). `vb` is a
    pipeline.VolumeBuild (cfg, principles, held, parse, table_joins, anomalies); `files` its published files, whose
    digest volumes.markdown_sha256 records (NULL without them)."""
    cfg, vid = vb.cfg, vb.cfg["volume_id"]
    folder = cfg.get("folder_name") or vid
    held = set(vb.held)
    rows: dict[str, list[tuple]] = {t: [] for t in _TABLES if t != "meta"}
    published = {k: p for k, p in vb.principles.items() if k not in held}
    decisions = sum(1 for k in published if vm.key_kind(k) == "d")
    rows["volumes"].append((vid, folder, cfg["collection_name_ar"], cfg["collection_name_en"], str(cfg["year_hijri"]),
                            str(cfg["volume_number"]) if cfg.get("volume_number") not in (None, "") else None,
                            cfg.get("volume_ordinal_ar") or None, cfg.get("publisher_ar"), cfg.get("publisher_en"),
                            len(published), decisions, len(held), markdown_digest(files) if files is not None else None))
    facet_rows = em._facet_rows(vb.principles)
    topic_of: dict[tuple, str] = {}
    for L, T, code in vm.topic_codes(vb.parse.letters):
        tid = f"{vid}:{code}"
        topic_of.setdefault((L.letter, T.title_ar), tid)
        rows["topics"].append((tid, vid, L.letter, T.title_ar, len(em._topic_facets(facet_rows, L, T)), f"{folder}/{em.TOPICS_DIR}/{code}.md"))
    ruling_index = vb.table_joins.ruling_index
    for key, p in published.items():
        pid = vm.principle_id(vid, key)
        front = em.principle_front(cfg, p, held, ruling_index.get(key))
        rows["principles"].append((pid, vid, vm.key_kind(key) or "p", vm.key_number(key), front["collection_name_ar"], front["collection_name_en"],
                                   front.get("volume_number"), front["principle_number"], front["principle_title_ar"], front["principle_title_en"],
                                   front["citation_ar"], front["citation_en"], _json(_as_list(front.get("index_letter"))),
                                   _json(_as_list(front.get("page_id"))), _json(_as_list(front.get("index_page_id"))),
                                   1 if front.get("source_anomalies") else 0, f"{folder}/Principles/{vm.principle_filename(key)}"))
        for i, f in enumerate(p.facets):
            letter, _topic = em._topic_of(f)
            title = p.display_title if i == 0 else (f.title_ar or vm.fallback_title(f.wording_paragraphs))
            rows["listings"].append((pid, i + 1, letter, topic_of.get(em._topic_of(f)), em._subtopic_heading(f), title, f.page_label,
                                     em.g_id(f.page_label) or None, em.gi_id(f.page), f.reference_line or None, "\n".join(f.wording_paragraphs)))
        for n, ref in enumerate(front.get("ruling_references") or [], start=1):
            r = p.references[n - 1]
            rows["ruling_refs"].append((pid, n, ref["ref"], vm.ruling_ref_id(vid, r)))
        for n, entry in enumerate(front.get("ruling_index") or [], start=1):
            rows["ruling_index"].append((pid, n, entry.get("section_ar"), _json(entry["cells"]), entry["join_basis"]))
        for other in front.get("shared_with") or []:
            rows["shared_with"].append((pid, other))
    seq = 0
    for table in (i for i in em.table_index_layout(vb.parse).get("instruments", []) if "rows" in i):
        header = table["header"] or []
        for row, loc in table["rows"]:
            seq += 1
            cells = [({"header_ar": header[i]} if i < len(header) and header[i] else {}) | {"value_ar": v} for i, v in enumerate(row)]
            linked = [vm.principle_id(vid, k) for k in vb.table_joins.links.get(loc, [])]
            rows["instruments"].append((vid, seq, table["section"], _json(cells), _json(linked)))
            seen = set()
            for page, keys, basis in vb.table_joins.page_links.get(loc, []):
                for k in keys:
                    if (page, k) not in seen:
                        seen.add((page, k))
                        rows["instrument_links"].append((vid, seq, page, vm.principle_id(vid, k), basis))
    for n, rec in enumerate(vb.anomalies or [], start=1):
        key = em._anomaly_key(rec)
        rows["anomalies"].append((vid, n, vm.principle_id(vid, key) if key is not None else None, em.anomaly_note_ar(rec)))
    return rows


def _record_columns(table: str) -> list[str]:
    """The columns of a volume's rows before writing: a listing gets its listing_id from its place in the whole copy."""
    return [c for c in COLUMNS[table] if c != "listing_id"]


def _volume_of(table: str, row: tuple) -> str:
    """The volume_id of a volume row of any table (the principle_id carries it before its colon)."""
    cols = _record_columns(table)
    if "volume_id" in cols:
        return row[cols.index("volume_id")]
    return row[cols.index("principle_id")].rsplit(":", 1)[0]


def read_volume_rows(path: Path, volume_ids: list[str]) -> dict[str, list[tuple]]:
    """The rows of `volume_ids` in an existing copy written by an earlier build (listings without listing_id), for the
    volumes a partial build does not build; nothing from a copy of another schema version or one that cannot be read."""
    out: dict[str, list[tuple]] = {t: [] for t in _TABLES if t != "meta"}
    if not path.is_file() or not volume_ids:
        return out
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return out
    try:
        meta = con.execute("SELECT schema_version, volumes FROM meta").fetchone()
        if not meta or meta[0] != SCHEMA_VERSION:
            return out
        held = set(json.loads(meta[1])) & set(volume_ids)
        for table, kept in out.items():
            for row in con.execute(f"SELECT {', '.join(_record_columns(table))} FROM {table}"):  # fixed table and column names
                if _volume_of(table, row) in held:
                    kept.append(tuple(row))
    except (sqlite3.Error, ValueError):
        return {t: [] for t in out}
    finally:
        con.close()
    return out


def database_rows(vbs: list, previous: Path | None = None, keep: list[str] | None = None,
                  files: dict[str, dict[str, str]] | None = None) -> dict[str, list[tuple]]:
    """Every table's rows: those of the built volumes `vbs` (with `files`, volume id -> its published files, for the
    Markdown digest), and, for the volume ids in `keep` (configured volumes not built in this run), the rows of the
    `previous` copy. meta lists the volumes the copy holds."""
    rows: dict[str, list[tuple]] = {t: [] for t in _TABLES if t != "meta"}
    for vb in vbs:
        for table, part in volume_rows(vb, (files or {}).get(vb.cfg["volume_id"])).items():
            rows[table] += part
    built = {vb.cfg["volume_id"] for vb in vbs}
    if previous is not None and keep:
        for table, part in read_volume_rows(previous, [v for v in keep if v not in built]).items():
            rows[table] += part
    volumes = sorted(r[0] for r in rows["volumes"])
    # listing_id is the listing's place in (principle_id, facet) order over the whole copy
    rows["listings"] = [(n, *r) for n, r in enumerate(sorted(rows["listings"], key=lambda r: (r[0], r[1])), start=1)]
    return {"meta": [(SCHEMA_VERSION, _json(volumes), NOTES)], **{t: _sorted(t, r) for t, r in rows.items()}}


def _sorted(table: str, rows: list[tuple]) -> list[tuple]:
    cols = COLUMNS[table]
    pk = [cols.index(c) for c in _TABLES[table][1]]
    return sorted(rows, key=lambda r: tuple(r[i] for i in pk))


def write_database(path: Path, rows: dict[str, list[tuple]]) -> None:
    """Write the copy (database_rows) to `path`, replacing a file there: one transaction, sorted primary-key order,
    then VACUUM."""
    path = Path(path)
    for suffix in ("", "-journal", "-wal", "-shm"):
        p = path.with_name(path.name + suffix)
        if p.exists():
            p.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, isolation_level=None)
    try:
        con.execute(f"PRAGMA page_size = {PAGE_SIZE}")
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("BEGIN")
        for ddl in schema():
            con.execute(ddl)
        for table in _TABLES:
            cols = COLUMNS[table]
            con.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                            _sorted(table, rows.get(table, [])))
        cols = COLUMNS["listings"]
        con.executemany("INSERT INTO listings_fts (rowid, title_ar, body) VALUES (?, ?, ?)",
                        [(r[0], lookup_text(r[cols.index("title_ar")]), lookup_text(r[cols.index("body")]))
                         for r in _sorted("listings", rows.get("listings", []))])
        broken = con.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise ValueError(f"principles.sqlite: {len(broken)} rows break a foreign key, e.g. {broken[0]}")
        con.execute("COMMIT")
        con.execute("VACUUM")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    left = [s for s in ("-journal", "-wal", "-shm") if path.with_name(path.name + s).exists()]
    if left:
        raise RuntimeError(f"{path.name}: SQLite left {', '.join(left)} behind")


def replace_file(staged: Path, published: Path) -> None:
    """Move the staged copy into place in one rename (os.replace): a reader sees the previous copy or the new one,
    never a part. The staged file lives in the staging area, outside the vault, so no temporary file is written under
    the vault (revision 28/11/2026-b (6)); a staging area on another drive is copied first to a temporary file beside
    the vault folder (outside it, on the vault's drive), which is removed in every case."""
    try:
        os.replace(staged, published)
    except OSError:
        if not staged.exists():
            raise
        incoming = published.parent.with_name(f".{published.parent.name}.{published.name}.incoming")
        try:
            with staged.open("rb") as src, incoming.open("wb") as dst:
                dst.write(src.read())
            os.replace(incoming, published)
        finally:
            if incoming.exists():
                incoming.unlink()
