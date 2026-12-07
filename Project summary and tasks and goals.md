# Project summary and tasks and goals

Project **Admin-Arabic_Laws** (local folder `Admin-Pr`). GitHub: https://github.com/AlrubaieM/Admin-Arabic_Laws (branch `main`). State on 07/12/2026.

## 1. Old task

Using uv Python scripts, convert the official Arabic PDFs of the Board of Grievances collection «مجموعة المبادئ التي قررتها المحكمة الإدارية العليا» verbatim into a Markdown memory vault (`Saudi-Principles/`).

- **Goal:** an AI can **apply, cite and seek** principles by a stable ID.
- **Unit:** one file per principle number.
- **Fidelity:** no summary, translation or correction.
- **Out of scope for now:** RAG, search, analysis and web links.

The specification is `principles-vault-spec.md`, with revisions of 02/11, 03/11, 04/11 and 06/11/2026.

## 2. What was done, and why

1. **Wrote the master prompt** from the law-vault prompt v14 (02/11), so the proven fidelity rules carry over to principle collections.
2. **Built the pipeline in the cloud** on a 17-page sample of 1443 (03/11): a glyph-geometry reader, parser, model, emitter and verifier. The PDF text layer is defective, so letters are read glyph by glyph, with crop-justified repairs.
3. **Set the vault shape** by your decisions (04/11):
   - P / G / GI IDs;
   - two indexes;
   - short frontmatter;
   - no notes.

   This makes the vault clean and citable.
4. **Moved to Windows** (05/11): uv `.venv`, your Tesseract and Poppler. The build was byte-identical to the cloud build, which proves it is deterministic.
5. **Fixed the OCR checker and all 10 code-review findings**, each with a test (05/11), to remove false disagreements and latent bugs.
6. **Made the reader generic**, after the Print-To-PDF sample (06/11):
   - fonts matched by glyph outline;
   - vector bullets;
   - off-page text ignored;
   - letters dropped by a print driver detected.

   This follows rule 2: any PDF, handled generically.
7. **Added three standing rules** in `CLAUDE.md` and memory (06/11):
   - best result automatically, so OCR disagreements are kept when Poppler confirms the line;
   - generic handling;
   - extract and convert only, with everything else as notes.
8. **Built the four real volumes** (06/11). Each new format became a general mechanism:
   - year-range IDs;
   - `dNNN` decision files;
   - compound ordinals;
   - bullet and dash titles;
   - two-letter references;
   - outline matching across glyph numbering;
   - held rows.

   The rulings and instruments indexes were added as verbatim tables, so nothing in the sources is lost.
9. **Delivered:** `USAGE.md` / `USAGE.pdf`, a prompt revision, git commits, a force-push to GitHub (old history kept in local backup refs), and the project renamed Admin-Arabic_Laws.

## 3. Tasks: done and open (state on 07/12/2026)

| # | Task | State |
| --- | --- | --- |
| 1 | Consolidate the master prompt and drop the "rev03" name | Done: one file `principles-vault-spec.md` with a revision index; the identical copy under `prompts/` removed |
| 2 | `pipeline.py final-report` | Done: `work/reports/<volume_id>-final-report.md` and `work/reports/final-report.md` |
| 3 | Regression fixtures for the 4 real volumes | Done: `tests/fixtures/<volume_id>.expected.yaml` and the wording lock `config/wording/` (1,239 quoted texts) |
| 4 | Code leftovers | Done: cross-check reverse direction, source anomalies in `volume-details.md`, `principle_title_en` («Principle n»), empty `samples/` removed |
| 5 | Inputs: misnamed law folder, law PDFs | Moot: the folder is gone and was never in git; law PDFs are not part of this project (task 6) |
| 6 | Laws pipeline (`Saudi-Laws/`) | Decided 07/12/2026: not built here; law texts belong to the separate laws-vault project, whose own pipeline the archived prompt v14 describes |
| 7 | AI-use layer | Done, never plugged in: `AGENTS.md`, `ANALYSIS.md`, `DATA.md`, `llms.txt`, SQL copy with search tables, JSON copies, section export, `llms-full.txt`, keyword and text word indexes, evaluation set |
| 8 | GitHub preview check | Closed 07/12/2026: checked a principle file, an index part and a topic file; GitHub display is not a goal of the vault (AI reads the files), so its left-to-right display of the source-note lines is left as is |
| 9 | Commit and push | Done 07/12/2026: commit `82c4046` on branch `feat/ai-ready-1207`, fast-forward merged into `main` and pushed |

One command builds and checks the whole vault from the input PDFs: `scripts/pipeline.py all --all` (USAGE.md section 4). The fast gate is `scripts/pipeline.py verify --quick --all`; every check is `scripts/check.py --vault`.

## 4. Final summary

| Volume | Files | Listings | Rulings rows | Instruments rows | Source anomalies | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| Admin-principles-1439-1441 | 160 | 602 | 160 | 68 | 2 | see `work/reports/final-report.md` |
| Admin-principles-1442 | 240 | 851 | 241 | 99 | 2 | see `work/reports/final-report.md` |
| Admin-principles-1443-v6 | 444 | 1,110 | 444 | 120 | 3 | see `work/reports/final-report.md` |
| Admin-principles-1444-v6 | 395 | 812 | 395 | 71 | 2 | see `work/reports/final-report.md` |
| **Total** | **1,239** | **3,375** | **1,240** | **358** | **9** | |

- **Held principles and open review items:** 0.
- **OCR:** 18,678 lines: 6,224 confirmed by Tesseract, 12,451 kept because the second reader (Poppler) confirms them, 3 by decision; every OCR record is tied to the published text.
- **Tests:** 253 pass; ruff and ty clean.
- **Cite:** `Admin-principles-1443-v6:p383`. P is the printed number, G the printed page, GI the index-PDF page, and D a decision.

## 5. Next task (ready to paste)

```text
Project Admin-Arabic_Laws: C:\Users\rubaie\Projects\Admin-Law-Claude\Admin-Pr-project\Admin-Pr
(GitHub AlrubaieM/Admin-Arabic_Laws). Read CLAUDE.md (rules 1-5), principles-vault-spec.md (revision 07/12/2026 last),
USAGE.md and "Project summary and tasks and goals.md".
State: 4 principle volumes verified (1,239 files), vault ready for AI ingestion, never plugged in.
Rules: extract and convert only, verbatim; best evidenced reading chosen automatically; generic handling of any PDF;
run through uv; never hand-edit Saudi-Principles/; commit/push only when asked.
Task: <pick an open row of section 3, or add a new volume>.
Report: the final report (work/reports/final-report.md) and what is left.
```
