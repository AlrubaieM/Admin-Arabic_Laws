# Admin-Arabic_Laws

A memory vault of the judicial principles decided by the Saudi Supreme Administrative Court, as published by the Board of Grievances («مجموعة المبادئ التي قررتها المحكمة الإدارية العليا»), built from the published PDF files by a reproducible pipeline.

**AI readers: start at [Saudi-Principles/AGENTS.md](Saudi-Principles/AGENTS.md)** (or `Saudi-Principles/llms.txt`). It holds the rules for finding, quoting and citing; `ANALYSIS.md` the rules for answering a legal question, and `DATA.md` the SQL and JSON copies. Coding agents working on this repository follow `CLAUDE.md` (project rules 1-5).

## Layout

- `Saudi-Principles/` — the vault, read-only and generated (project rule 5):
  - `AGENTS.md`, `ANALYSIS.md`, `DATA.md` (reader rules), `llms.txt`, `CLAUDE.md`, `GEMINI.md` (pointers), `README.md` (Arabic guide);
  - `index.md` (volume registry), `topics.md` (topic catalog), `words.md` and `words/` (index keyword index), `text-words.md` and `text-words/` (word index of the principle text);
  - one folder per volume (`Admin-principles-1443-v6/`): `index.md` and its parts, `topics/`, `Principles/pNNN.md` and `dNNN.md`, `rulings-index.md`, `instruments-index.md`, `volume-details.md`;
  - data copies: `principles.sqlite` (FTS5 search, views, guide and columns tables), `principles.jsonl` and `principles-sections.jsonl` with their schemas, `topics.jsonl`, `instruments.jsonl`, `rulings.jsonl`, `llms-full.txt` (upload text), `manifest.json` (sizes, sha256, source PDF hashes, vault version).
- `Input/` — the untouched source PDFs, in the user's own folders. A volume configuration names each file by `path` (relative to `Input/`).
- `config/volumes/<volume_id>.yaml` — the volume's identity, source files with SHA-256, page classes, cataloging block, reader calibration (glyph repairs), recorded source anomalies and decisions. `config/wording/<volume_id>.yaml` — the wording lock: the sha256 of each published principle's quoted text. `config/vault_guide/` — the templates of the reader rules.
- `scripts/` — the pipeline: `pipeline.py` (build, verify, verify --quick, crosscheck, calibrate, ocr-confirm, lock, all, final-report), `vault_produce.py` (the producer: preflight to final report), `pdf_source.py` (glyph-geometry reader), `vault_index.py` (index parser), `vault_model.py` (facets, relations, identifiers), `vault_emit.py` (files), `vault_verify.py` (checks), `vault_sqlite.py` and `vault_exports.py` (data copies), `vault_fields.py` (the field dictionary), `vault_eval.py` (evaluation set of lookups), `check.py` (tests, ruff, ty and the vault checks), `ocr_sheet.py`, `review_crop.py`, `render_usage_pdf.py`, `hooks/pre-commit` (optional fast gate).
- `tests/` — unit tests (`test_units.py`), the sample build tests (`test_pipeline.py`), the producer tests (`test_produce.py`); `tests/fixtures/<volume_id>.expected.yaml` (regression values of the real volumes) and the frozen sample copies under `tests/fixtures/samples/`.
- `work/` — ledger (`ledger/`), review queue and OCR records (`review/`), anomalies, calibration inventory, and reports (`reports/<volume_id>-final-report.md`, `final-report.md`, `-verify.md`, `-changes-r<run>.md`). The records and the run-numbered build and cross-check reports are re-derivable and not tracked.
- `principles-vault-spec.md` — the one specification the pipeline implements (base design plus dated revisions); `prompts/archive/law-vault-master-task-v14.md` — the earlier prompt for compiled laws, kept for reference (law texts belong to a separate project).
- `CITATION.cff` — how to cite the vault; `LICENSE` covers the code, not the printed text.

## Running the pipeline

Step-by-step instructions with command examples: `USAGE.md` (also `USAGE.pdf`, regenerated with `scripts/render_usage_pdf.py`). Every command runs through uv with the project `.venv` (spec section 3); set `PRINCIPLES_VAULT_TESSERACT` and `PRINCIPLES_VAULT_PDFTOTEXT` first.

The whole vault from the input PDFs, checked (preflight, build, OCR confirmation where needed, verify, cross-check, final report):

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\pipeline.py all --all
```

A build stops before replacing anything when it would change a published quoted text; after reviewing the change, accept it with `build --all --accept-wording`. The fast gate, in seconds and without the PDFs:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\pipeline.py verify --quick --all
```

Tests, ruff, ty and the vault checks:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\check.py --vault
```

`ocr-confirm` needs Tesseract with Arabic data; `crosscheck` needs Poppler's `pdftotext` (xpdf is refused). The pinned packages are in `pyproject.toml` (`pymupdf`, `pyyaml`, `fonttools`, `hijridate`, `jsonschema`); the producer's preflight stops on a different version.

## What the reader handles

The reader (`scripts/pdf_source.py`) makes no assumption about the producer, the page size or the font names. Each technique below was met in a supplied file and is handled generally:

- **Defective ToUnicode maps** (hamza letters split into two glyphs, seen/sheen/sad/dad drawn as head plus tail, ligatures with two characters, reversed visual order). These are repaired by configured glyph rules and by geometry.
- **Re-printed or re-subset PDFs** (for example "Microsoft: Print To PDF" extracts). Fonts may be renamed (`CIDFont+F4`) and have almost no ToUnicode entries. Each font is identified by byte-identical glyph outlines in the verified sources of every configured volume (`discover_references`). It then takes their text and glyph repairs, and the build report lists the match. A subset tag is only six capital letters and `+`, so `CIDFont+` is kept as part of the name.
- **Bullets drawn as small filled vector circles** instead of glyphs. These are read as «•».
- **Text placed outside the visible page box**, such as editor leftovers. This is not read, and its count is recorded in the work records.
- **A ruled frame with no text** is a drawing, not a table.
- **A derived copy** of a source (`kind: derived_copy`, with `derived_from` and `not_read_basis`) stays recorded in the configuration but is not read for wording. The build report lists it.
- **An index that prints a component for no entry**, for example no ruling references. This is reported once per file, not as one review item per principle.

## Adding a volume

1. Put the PDFs under `Input/` (any folder) with their original names.
2. Add `config/volumes/<volume_id>.yaml` (copy the existing one). The volume_id is `Admin-principles-<year>[-<last year>][-v<N>]`: a year range for a collection of several years, and `-v<N>` only when the source prints a volume ordinal. Set `source_files[].path`, then fill in identity, `source_files` with SHA-256 and kind, `page_classes` for the pages without a text layer, and run `pipeline.py calibrate --volume <volume_id>` to inventory the glyphs; add `glyph_repairs` for every unresolved glyph from the crops under `work/calibration/<volume_id>/crops/`.
3. Build, verify, cross-check, and run `ocr-confirm` where Tesseract is installed; resolve review items through `decisions` in the configuration, never by editing the vault. A principle whose text still carries an unresolved glyph is held: it gets no file until the repair or decision exists.
4. OCR disagreements are settled automatically where the evidence settles them (project rule 1 in `CLAUDE.md`). When Tesseract misreads a line but the second reader, Poppler `pdftotext`, finds every number and word of the published line on the same page, the line is kept with `resolution: auto_keep` and its basis in `work/review/ocr-<volume_id>.yaml`. The second reader's known splits are allowed: one word in up to three adjacent tokens, letters in another order, or an undecodable glyph. A line that no evidence settles stays open.
5. Review the OCR disagreements that remain open: `scripts/ocr_sheet.py sheet <volume_id>` writes `work/review/ocr-sheet-<volume_id>.html`. Open it in a browser, mark each line `keep` (the published text matches the crop) or `flag` (it does not), and download `ocr-decisions-<volume_id>.yaml`. Then `scripts/ocr_sheet.py apply <volume_id> <that file>` adds the `keep` choices to `decisions:` (existing decisions are never changed) and lists the flagged lines, which need a glyph repair or a source check. Rebuild and verify.
