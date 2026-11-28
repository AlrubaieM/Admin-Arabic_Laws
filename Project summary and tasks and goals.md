# Project summary and tasks and goals

Project **Admin-Arabic_Laws** (local folder `Admin-Pr`). GitHub: https://github.com/AlrubaieM/Admin-Arabic_Laws (branch `main`). State on 11/11/2026.

## 1. Old task

Using uv Python scripts, convert the official Arabic PDFs of the Board of Grievances collection «مجموعة المبادئ التي قررتها المحكمة الإدارية العليا» verbatim into a Markdown memory vault (`Saudi-Principles/`).

- **Goal:** an AI can **apply, cite and seek** principles by a stable ID.
- **Unit:** one file per principle number.
- **Fidelity:** no summary, translation or correction.
- **Out of scope for now:** RAG, search, analysis and web links.

The specification is `principles-vault-master-task-v1-rev03.md`, with revisions of 02/11, 03/11, 04/11 and 06/11/2026.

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

## 3. Steps or scripts still to add

1. **Consolidate the master prompt.** Merge the 05/11 consolidated prompt (local backup, commit `3255a39`) with the 06/11 revision into one file, and fix its "rev03" name.
2. **Add `pipeline.py final-report`,** which writes `work/reports/<volume_id>-final-report.md` per volume. Only an old 1443 sample report exists.
3. **Add a fixture generator** that writes regression expectations for the four real volumes. Only the samples have fixtures today.
4. **Fix the code leftovers:**
   - verify renders crop images;
   - the cross-check's reverse direction is empty;
   - `volume-details.md` doesn't show the source anomalies;
   - `principle_title_en` padding;
   - remove the empty `samples/` folder.
5. **Fix the inputs:** rename the folder «نظام التنفيذ أمام ديوان المظالم ولائحته التنفيذية.pdf», which wrongly ends in ".pdf", and add the law PDFs to both law folders.
6. **Build the laws pipeline:** a law parser for articles, chapters and amendments, from the archived prompt v14, reusing `pdf_source.py`, with `config/laws/` and output in `Saudi-Laws/`.
7. **Build the AI-use layer (separate task):** an export script, for example JSONL with one principle per line holding ID, text, references and pages. Serve it through a Claude Project, an MCP server or a retrieval index, with citation by `principle_id`.
8. **Check the rendering** in GitHub's preview. Obsidian ignores the right-to-left wrapper.
9. **Commit and push** this file.

## 4. Final summary

| Volume | Files | Listings | Rulings rows | Instruments rows | Verify |
| --- | --- | --- | --- | --- | --- |
| Admin-principles-1439-1441 | 160 | 602 | 160 | 68 | PASS |
| Admin-principles-1442 | 240 | 851 | 241 | 99 | PASS |
| Admin-principles-1443-v6 | 444 | 1,110 | 444 | 120 | PASS |
| Admin-principles-1444-v6 | 395 | 812 | 395 | 71 | PASS |
| **Total** | **1,239** | **3,375** | **1,240** | **358** | **4 of 4** |

- **Held principles and open review items:** 0.
- **Source anomalies:** 2 in 1443, kept as printed.
- **OCR:** 18,678 lines read. Tesseract agreed with 6,224, the second reader confirmed 12,451, and 3 were kept after a crop check.
- **Tests:** 60 pass.
- **Cite:** `Admin-principles-1443-v6:p383`. P is the printed number, G the printed page, GI the index-PDF page, and D a decision.

## 5. Next task (ready to paste)

```text
Project Admin-Arabic_Laws: C:\Users\rubaie\Projects\Admin-Law-Claude\Admin-Pr-project\Admin-Pr
(GitHub AlrubaieM/Admin-Arabic_Laws, main). Read CLAUDE.md (rules 1-5), the master prompt
principles-vault-master-task-v1-rev03.md, USAGE.md and "Project summary and tasks and goals.md".
State: 4 principle volumes verified (1,239 files, 0 open items, 60 tests).
Rules: extract and convert only, verbatim; best evidenced reading chosen automatically;
generic handling of any PDF; run through uv; never hand-edit Saudi-Principles/; commit/push only when asked.
Task: <pick from section 3, e.g. "consolidate the master prompt" or "start the laws vault for
«نظام المرافعات أمام ديوان المظالم ولائحته التنفيذية»">.
Report: build line, verify RESULT and test count per volume, and what is left.
```
