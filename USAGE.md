# USAGE: building the principles memory vault with uv

This guide shows how to turn the Arabic index PDFs of the Supreme Administrative Court principle collections into the Markdown memory vault in `Saudi-Principles/`, using the uv Python scripts of this project. Every command below is run from the project root:

`C:\Users\rubaie\Projects\Admin-Law-Claude\Admin-Pr-project\Admin-Pr`

## 1. What you need

| Tool | Used for | Where it is found |
| --- | --- | --- |
| Python 3.12 | runs the scripts | `C:\Users\rubaie\AppData\Local\Programs\Python\Python312\python.exe` |
| uv | creates the environment and runs every command | `uv` on PATH (`C:\Users\rubaie\.local\bin\uv.exe`) |
| Tesseract OCR with Arabic data | `ocr-confirm` (checking the text against the page images) | `C:\Program Files\Tesseract-OCR\tesseract.exe` |
| Poppler pdftotext | `crosscheck` and the automatic OCR confirmation | `C:\Program Files\Poppler\Library\bin\pdftotext.exe` |

Python packages: `pymupdf`, `PyYAML` and `fontTools` come from the system Python; `hijridate` is installed into the project environment once (step 2).

`pyproject.toml` declares these packages pinned to the versions that built the published vault (`pymupdf 1.28.2`, `PyYAML 6.0.3`, `fontTools 4.67.0`, `hijridate 2.6.0`), the development tools `ruff` and `ty`, and the ruff settings; `uv.lock` records them. The commands below still run through the spec's template with `--no-project --no-sync`, so uv never changes `.venv`; the vault is byte-identical only for the pinned versions. The project is marked `managed = false`, so a plain `uv run` or `uv sync` refuses to touch it. After changing a pin, refresh the lock with `scripts\check.py --lock` (it runs `uv lock` on a scratch copy).

## 2. One-time setup

Create the project environment (it reuses the system packages):

```powershell
uv venv --system-site-packages --no-managed-python --no-python-downloads --python "C:\Users\rubaie\AppData\Local\Programs\Python\Python312\python.exe" .venv
```

Install the one missing package:

```powershell
uv pip install --no-deps --python .venv\Scripts\python.exe hijridate
```

Tell the scripts where OCR and the second reader live (once per PowerShell window):

```powershell
$env:PRINCIPLES_VAULT_TESSERACT = "C:\Program Files\Tesseract-OCR\tesseract.exe"
$env:PRINCIPLES_VAULT_PDFTOTEXT = "C:\Program Files\Poppler\Library\bin\pdftotext.exe"
```

Every command runs through this uv template (shown once; the examples below repeat it in full):

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe <script> <arguments>
```

## 3. Where the PDFs go

Put the supplied PDFs under `Input/`, one folder per kind of source and one sub-folder per year collection, with their original names. Never edit or re-save a file there.

| Collection folder (under `Input\`) | Year folder | File |
| --- | --- | --- |
| مجموعة مبادئ وقرارات المحكمة الادارية العليا | مجموعة أعوام 1439-1440-1441 | Indexes-مجموعة مبادئ و قرارات المحكمة الادارية العليا أعوام 1439-1440-1441.pdf |
| مجموعة مبادئ وقرارات المحكمة الادارية العليا | مجموعة أعوام 1442 | Indexes-مجموعة مبادئ و قرارات المحكمة الادارية العليا أعوام 1442.pdf |
| مجموعة مبادئ وقرارات المحكمة الادارية العليا | مجموعة أعوام 1443 | Indexes-مجموعة مبادئ و قرارات المحكمة الادارية العليا أعوام 1443.pdf |
| مجموعة مبادئ وقرارات المحكمة الادارية العليا | مجموعة أعوام 1444 | Indexes-مجموعة مبادئ و قرارات المحكمة الادارية العليا أعوام 1444.pdf |

Each year folder is its own volume. The configured volumes are:

| volume_id | Source folder |
| --- | --- |
| `Admin-principles-1439-1441` | مجموعة أعوام 1439-1440-1441 |
| `Admin-principles-1442` | مجموعة أعوام 1442 |
| `Admin-principles-1443-v6` | مجموعة أعوام 1443 |
| `Admin-principles-1444-v6` | مجموعة أعوام 1444 |

## 4. Build the vault (the usual run)

The whole vault in one command, from the input PDFs to a checked vault: a preflight (each input's SHA-256, the pinned package versions, Poppler `pdftotext` and Tesseract with Arabic), the build, the OCR confirmation of each volume whose OCR record is not current, a second build, verify, cross-check and the final report (`work\reports\final-report.md` and one per volume):

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\pipeline.py all --all
```

The steps one by one follow. Build every configured volume:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py build --all
```

Build one volume only:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py build --volume Admin-principles-1443-v6
```

A build prints one line per volume, for example:

```text
Admin-principles-1443-v6: 444 principle files, 1110 facets, 0 held, 448 files, review items open: 0, anomalies: 2
```

The build writes to `work/staging/` first, checks every file, and only then replaces the volume in `Saudi-Principles/`. If a check fails, nothing is replaced and the message names the file. A full `build --all` takes about 10 minutes.

The wording lock (`config\wording\<volume_id>.yaml`) holds the sha256 of each published principle's quoted text. A build that would change, add or remove a quoted text stops before replacing anything and names the principles. Review the change, then accept it; the changes report `work\reports\<volume_id>-changes-r<run>.md` shows the diff:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\pipeline.py build --all --accept-wording
```

`pipeline.py lock --all` records the locks and the regression fixtures (`tests\fixtures\<volume_id>.expected.yaml`) from the published vault without changing it.

## 5. Check the result

The fast gate, in seconds and without the PDFs: every vault file equals what the pipeline published (no hand edit), `manifest.json` matches the data files, every quoted text equals its lock, and nothing else is in the vault:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\pipeline.py verify --quick --all
```

To run it before every commit that touches the vault: `git config core.hooksPath scripts/hooks`.

Verify a volume (two builds must be identical, every source line must reach the vault, wording must equal the source, links must work, OCR must be settled):

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py verify --volume Admin-principles-1443-v6
```

The report is `work\reports\Admin-principles-1443-v6-verify.md` and starts with `RESULT: PASS` or `RESULT: FAIL`.

Cross-check a volume with the second reader (Poppler). It compares both directions: the vault's words missing from the second reader's page, and the second reader's words inside each published wording line (matched by their position on the page) missing from the vault. The report lists both and never changes the vault:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py crosscheck --volume Admin-principles-1443-v6
```

Confirm the text against the page images with OCR (Tesseract; about 30 minutes for all four volumes):

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py ocr-confirm --volume Admin-principles-1443-v6
```

OCR misreads (Arabic-Indic digits, the «في» ligature) are kept automatically when the second reader confirms the published line. Rebuild after `ocr-confirm`, then verify again.

## 6. Review the few lines nothing settles

Make the review page for a volume:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\ocr_sheet.py sheet Admin-principles-1442
```

Open `work\review\ocr-sheet-Admin-principles-1442.html` in a browser, mark each line `keep` (the vault text matches the crop) or `flag`, and click **Download decisions**. Then apply the downloaded file and rebuild:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\ocr_sheet.py apply Admin-principles-1442 "$HOME\Downloads\ocr-decisions-Admin-principles-1442.yaml"
```

All other open items are in `work\review\<volume_id>.yaml`. Fix them only through `decisions:` or `glyph_repairs` in `config\volumes\<volume_id>.yaml`, never by editing `Saudi-Principles/`.

## 7. Add a new volume

1. Copy the PDF into its own folder under `Input/`.
2. Copy an existing file in `config\volumes\` to `config\volumes\<new volume_id>.yaml` and set `volume_id`, `year_hijri`, the half-title or cover lines, `page_classes` for pages without a text layer, and the source file:

```yaml
volume_id: "Admin-principles-1445"
year_hijri: "1445"
source_files:
  - original_name: "<file name>.pdf"
    path: "<collection folder>/<year folder>/<file name>.pdf"
    sha256: "<sha256 of the file>"
    kind: "index"
    rank: 1
```

`path` is relative to `Input\` and uses `/`: the collection folder «مجموعة مبادئ وقرارات المحكمة الادارية العليا», the year folder «مجموعة أعوام 1445», then the file name.

Get the SHA-256 of every PDF under `Input\` with:

```powershell
Get-ChildItem Input -Recurse -Filter *.pdf | ForEach-Object { "{0}  {1}" -f (Get-FileHash $_.FullName).Hash.ToLower(), $_.Name }
```

3. Inventory the glyphs; glyphs that no font or other volume resolves get a crop under `work\calibration\<volume_id>\crops\`:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\pipeline.py calibrate --volume Admin-principles-1445
```

4. For each unresolved glyph, add a `glyph_repairs` entry under its font in the configuration, read from the crop. Render a closer crop of any line with:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\review_crop.py Admin-principles-1445 12 "<words of the line>" crop.png
```

5. Build, OCR-confirm, rebuild and verify (steps 4 and 5).

## 8. Run the tests and all checks

The tests alone:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe -m unittest discover -s tests -v
```

Every check in one command: the tests, ruff and ty (through `uvx`, in their own tool environment, so `.venv` is not changed; both must be clean), then with `--vault` the fast gate, verify and crosscheck of all volumes and the evaluation set, and with `--build` a `build --all` first. It stops at the first failure, and only a run with `--vault` or `--build` ends with «all checks passed»:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe scripts\check.py --build
```

The evaluation set: lookup questions derived from the vault's records (by number, decision, ruling reference, a number with no file, a page inside a ruling, keyword, any word of the text, a «راجع» pointer, a source anomaly, a law), checked against the file routes and the SQL copy, and a scorer for an AI's answers:

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\vault_eval.py build
```

```powershell
uv run --no-project --no-managed-python --no-python-downloads --no-sync --python .venv\Scripts\python.exe python -B scripts\vault_eval.py score --answers answers.jsonl
```

## 9. What the vault contains

```text
Saudi-Principles\
  AGENTS.md                        the rules for an AI reader, quick start first (CLAUDE.md, GEMINI.md and llms.txt point to it)
  ANALYSIS.md                      the rules for answering a legal question from the vault
  DATA.md                          the SQL and JSON copies: tables, search recipes, field glossary
  index.md                         registry of the volumes
  README.md                        short reader guide (Arabic)
  topics.md                        catalog of every topic file
  words.md, words\<letter>.md      keyword index: every word of the index entries -> its principle_ids
  text-words.md, text-words\       text word index: every word of the principle files' text -> its principle_ids
  principles.sqlite                SQL copy (FTS5 tables listings_fts and listings_fts_forms, views, guide and columns tables)
  principles.jsonl                 JSON copy: one line per principle file (schema principles.schema.json)
  principles-sections.jsonl        one line per section with its page and section citation (schema principles-sections.schema.json)
  topics.jsonl, instruments.jsonl, rulings.jsonl   the volume indexes as records
  llms-full.txt                    the whole text in one file, for upload platforms
  manifest.json                    volumes, Markdown digests, source PDF hashes, vault version; size and sha256 of each data file
  <volume_id>\
    index.md                       the volume's principles by letter and topic, with the IDs P / G / GI
    volume-details.md              cover or half-title lines, cataloging block, source file
    rulings-index.md               the rulings index as printed (verbatim table)
    instruments-index.md           the instruments index as printed (verbatim table)
    topics\<topic>.md              the index rows of one topic
    Principles\pNNN.md             one file per principle number (dNNN.md for a decision)
```

No Markdown file is over 30,000 bytes: a larger `index.md`, `rulings-index.md`, `instruments-index.md`, topic or word file is published as parts `<name>-NN.md`, which its base file lists. The Markdown is the authority; `principles.sqlite` is checked against it on every build and verify, and the JSON copies, `llms-full.txt` and `manifest.json` against `principles.sqlite`. Nothing else may sit in `Saudi-Principles/`: build and verify fail on an unknown file or folder.

`rulings-index.md` holds «فهرس الأحكام» (in 1443: «فهرس القضايا والأحكام») and `instruments-index.md` holds «فهرس مستند الحكم». A decision «قرار (N)» listed in the index has its own file `dNNN.md`.

Cite a principle by its `principle_id`, for example `Admin-principles-1443-v6:p383`. `P0383` is the printed principle number, `G1777` the printed page in the «ص» column, and `GI0008` the page of the index file.

## 10. If something goes wrong

| Message | What to do |
| --- | --- |
| `staged files fail the content checks; nothing replaced` | Read the named file in `work\staging\`; usually a glyph without text: run `calibrate` and add a `glyph_repairs` entry. |
| `SHA-256 of … is …, configuration says …` | The PDF changed or the configuration has a wrong hash: put back the original file or update `sha256`. |
| `held` above 0 in the build line | A principle has an unresolved glyph; its item is in `work\review\<volume_id>.yaml`. |
| verify fails only on `OCR confirmation` | Make the review sheet (step 6) and apply the decisions. |
| `OCR confirmation blocked: tesseract not found` | Set `PRINCIPLES_VAULT_TESSERACT` (step 2). |

The master task prompt that defines all rules is `principles-vault-spec.md` (identical copy in `prompts/`); its revision of 06/11/2026 records the behaviour described here.
